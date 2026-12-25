"""Bundles, streams and fixtures follow the revised ground truth and name documents by id."""
from __future__ import annotations

import copy
import json
import re
from collections import Counter

import pyarrow.parquet as pq
import pytest

from mailroom_eda.config import DATA_DIR
from mailroom_eda.release_sections import CONTRACT_FIELDS
from mailroom_eda.v9_4 import stage_configs as sc

STAGE = DATA_DIR / "v9_4" / "stage"
needs_stage = pytest.mark.skipif(not (STAGE / "ground_truth_hardened.jsonl").is_file(),
                                 reason="data/v9_4/stage not built")


def doc(name, **over):
    row = {"document_id": f"DOC-{name}", "filename": f"{name}.txt", "doc_text": name, "content_sha256": name,
           "expected": "contract", "expected_subclass": "", "split": "train",
           **dict.fromkeys(CONTRACT_FIELDS, ""), "relationships": [], "related_document_ids": [],
           **dict.fromkeys(sc.MATTER_COLUMNS, "")}
    return {**row, **over}


def small():
    """One bundle (anchor and two siblings), its stream with one distractor, a fixture, the gold rows."""
    m = {"matter_id": "M", "bundle_anchor_filename": "a.txt"}
    # a copied claim says "synthetic" itself, so provenance cannot tell copies from siblings
    a = doc("a", **m, group_role="primary", gt_fields={"intent": "old"}, annotation_method="synthetic")
    kids = [doc(n, **m, synthetic="true", group_role="exhibit", relationships=["exhibit_of"],
                related_document_ids=["a.txt"], annotation_method="synthetic") for n in "bc"]
    d = doc("d", gt_fields={"intent": "old"}, stream_role="distractor", thread_size="3")
    del d["related_document_ids"]  # as published
    bundles = [a, *kids]
    streams = [{**kids[1], "stream_role": "member"}, d, *({**r, "stream_role": "member"} for r in (a, kids[0]))]
    fixtures = [{k: v for k, v in doc("fixture:x", synthetic="true", annotation_method="source_native",
                                      annotation_source="maud").items() if k not in sc.FIXTURE_IDENTITY}]
    new = {"expected_subclass": "IP", "expected_specialist": "s", "annotation_method": "expert",
           "annotation_model": "m", "gt_fields": {"intent": "new"}}
    gold = [doc("a", **new), doc("d", **new, matter_id="REAL", related_document_ids=["DOC-z"])]
    return bundles, streams, fixtures, gold


def by_name(rows):
    return {r["filename"]: r for r in rows}


def test_copies_take_the_ground_truth_labels_and_siblings_keep_their_own():
    b, s, f, gold = small()
    nb, ns, _ = sc.revise(b, s, f, gold)
    for r in (by_name(nb)["a.txt"], by_name(ns)["a.txt"], by_name(ns)["d.txt"]):
        assert (r["expected_subclass"], r["expected_specialist"], r["annotation_method"],
                r["annotation_model"], r["gt_fields"]) == ("IP", "s", "expert", "m", {"intent": "new"})
    for r in (*nb[1:], by_name(ns)["b.txt"]):
        assert (r["expected_subclass"], r["annotation_method"], r["annotation_model"]) == ("", "synthetic", "")
        assert "gt_fields" not in r


def test_relations_are_document_ids_both_ways_and_a_distractor_has_none():
    b, s, f, gold = small()
    nb, ns, _ = sc.revise(b, s, f, gold)
    for rows in (by_name(nb), by_name(ns)):
        assert rows["a.txt"]["related_document_ids"] == ["DOC-b", "DOC-c"]
        assert rows["b.txt"]["related_document_ids"] == rows["c.txt"]["related_document_ids"] == ["DOC-a"]
        assert rows["b.txt"]["relationships"] == ["exhibit_of"]
    d = by_name(ns)["d.txt"]
    assert not any(d[c] for c in (*sc.MATTER_COLUMNS, "relationships", "related_document_ids"))


def test_revise_leaves_its_inputs_alone_and_shares_nothing_with_them():
    args = small()
    kept = copy.deepcopy(args)
    nb, ns, nf = sc.revise(*args)
    nb[0]["gt_fields"]["intent"] = ns[1]["gt_fields"]["intent"] = "changed"
    nb[1]["relationships"].append("x")
    assert by_name(ns)["b.txt"]["relationships"] == ["exhibit_of"]  # nor do the configs with each other
    nf[0]["filename"] = "x"
    assert args == kept
    assert sc.revise(*args)[0][0]["gt_fields"] == {"intent": "new"}


def test_revising_twice_changes_nothing_more():
    b, s, f, gold = small()
    once = sc.revise(b, s, f, gold)
    assert sc.revise(*once, gold) == once


def test_a_fixture_gets_an_identity_and_stops_claiming_a_corpus():
    b, s, f, gold = small()
    (new,) = sc.revise(b, s, f, gold)[2]
    assert new["document_id"].startswith("DOC-") and len(new["content_sha256"]) == 64
    assert (new["annotation_method"], new["annotation_source"]) == ("synthetic", "")
    assert set(new) - set(f[0]) == set(sc.FIXTURE_IDENTITY)


@pytest.mark.parametrize("breaks, message", [
    (lambda b, s, g: g.pop(0), "not in ground_truth"),
    (lambda b, s, g: g[0].update(content_sha256="other"), "different text"),
    (lambda b, s, g: b[1].update(bundle_anchor_filename="z.txt"), "one primary"),
    (lambda b, s, g: b[1].update(group_role="primary"), "one primary"),
    (lambda b, s, g: [r.update(matter_id="") for r in b], "one primary"),
    (lambda b, s, g: b.pop(2), "in no bundle"),
])
def test_an_inconsistent_input_is_refused(breaks, message):
    b, s, f, gold = small()
    breaks(b, s, gold)
    with pytest.raises(ValueError, match=message):
        sc.revise(b, s, f, gold)


@pytest.mark.parametrize("breaks, message", [
    (lambda b, s, f: b[1].update(doc_text="x"), r"b.txt: changed \['doc_text'\]"),
    (lambda b, s, f: b[1].update(expected_subclass="IP"), r"b.txt: changed \['expected_subclass'\]"),
    (lambda b, s, f: b[0].update(new_column="x"), r"a.txt: changed \['new_column'\]"),
    (lambda b, s, f: b.reverse(), "bundles: rows or row order"),
    (lambda b, s, f: b[1].update(related_document_ids=["a.txt"]), "bundles/b.txt: relations"),
    (lambda b, s, f: b[0].update(related_document_ids=["DOC-b"]), "bundles/a.txt: relations"),
    (lambda b, s, f: s[0].update(related_document_ids=[]), "streams/c.txt: relations"),
    (lambda b, s, f: s[1].update(related_document_ids=["DOC-a"]), "d.txt: distractor"),
    (lambda b, s, f: s[1].update(group_id="G"), "d.txt: distractor"),
    (lambda b, s, f: s[1].update(document_id="DOC-a"), "streams: DOC-a is not unique"),
    (lambda b, s, f: s[2].update(annotation_model="other"), "a.txt: differs from its bundle"),
    (lambda b, s, f: s[2].update(gt_fields={}), "a.txt: differs from its bundle"),
    (lambda b, s, f: s[1].update(expected_subclass="other"), r"d.txt: \['expected_subclass'\] differ"),
    (lambda b, s, f: b[0].update(gt_fields={}), r"a.txt: \['gt_fields'\] differ"),
    (lambda b, s, f: f[0].update(document_id="DOC-a"), "bundles \\+ fixtures: DOC-a is not unique"),
    (lambda b, s, f: f[0].update(content_sha256=""), "identity does not match"),
    (lambda b, s, f: f[0].update(annotation_source="maud"), "provenance is not synthetic"),
    (lambda b, s, f: f[0].update(annotation_method="heuristic"), "provenance is not synthetic"),
])
def test_verify_names_each_fault(breaks, message):
    b, s, f, gold = small()
    s[1]["thread_size"] = ""  # the published distractors are already clean
    after = sc.revise(b, s, f, gold)
    assert sc.verify((b, s, f), after, gold) == []
    breaks(*after)
    found = sc.verify((b, s, f), after, gold)
    assert any(re.search(message, p) for p in found), found


@pytest.fixture(scope="module")
def stage():
    def read(name):
        return [json.loads(ln) for ln in (STAGE / name).read_text(encoding="utf-8").split("\n") if ln]

    before = tuple(read(f"{n}.jsonl") for n in sc.COLUMNS)
    copied = {r["document_id"] for r in (*before[0], *before[1]) if r.get("synthetic") != "true"}
    gold = [r for r in read("ground_truth_hardened.jsonl") if r["document_id"] in copied]
    return before, gold, sc.revise(*before, gold)


@needs_stage
def test_real_stage_relations(stage):
    before, gold, after = stage
    assert sc.verify(before, after, gold) == []
    bundles, streams, _ = after
    assert [len(x) for x in after] == [50, 62, 32]
    siblings = [r for r in (*bundles, *streams) if r.get("synthetic") == "true"]
    assert len(siblings) == 80
    ids = {r["document_id"] for r in bundles}
    assert all(len(r["related_document_ids"]) == 1 and set(r["related_document_ids"]) <= ids for r in siblings)
    # 3 to 5 siblings per anchor, by family
    assert Counter(len(r["related_document_ids"]) for r in bundles if r["group_role"] == "primary") == {
        5: 4, 4: 2, 3: 4}
    # a sibling carries no label that its anchor's subclass or entity could make stale
    assert all(not r["expected_subclass"] and "gt_fields" not in r for r in siblings)


@needs_stage
def test_real_stage_changes_only_the_named_columns(stage):
    before, gold, after = stage
    assert len(gold) == 22
    changed = [Counter(c for x, y in zip(old, new) for c in sc._differing(x, y)) for old, new in zip(before, after)]
    assert changed[0] == {"related_document_ids": 50, "gt_fields": 10, "annotation_method": 4,
                          "annotation_model": 2, "annotation_confidence": 6, "annotation_reviewer": 2}
    assert changed[1] == {"related_document_ids": 50, "gt_fields": 22, "annotation_method": 10,
                          "annotation_model": 6, "annotation_confidence": 15, "annotation_reviewer": 6}
    # 7 claim fixtures already said "synthetic"
    assert changed[2] == {"document_id": 32, "content_sha256": 32, "annotation_source": 32,
                          "annotation_method": 25}


@needs_stage
def test_columns_keep_the_published_order(stage):
    for name, columns in sc.COLUMNS.items():
        published = pq.read_schema(next((STAGE / "parquet" / name / "train").glob("*.parquet"))).names
        assert columns == (*published, *(sc.FIXTURE_IDENTITY if name == "fixtures" else ()))
