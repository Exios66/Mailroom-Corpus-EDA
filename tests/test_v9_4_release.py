"""The gates of the v9.4 release candidate fail when the thing they guard is broken.

The broken-stage cases copy a real build, damage one file and expect the named gate. They need
``data/v9_4/release`` (``scripts/build/build_v9_4_release.py``) and skip without it.
"""
from __future__ import annotations

import copy
import json
import shutil

import pytest

from mailroom_eda.v9_4 import build, signed, tables, verify
from mailroom_eda.v9_4.core import Edits, gt, presence

BUILT = (build.RELEASE_DIR / "manifest.txt").is_file() and (build.STAGE_DIR / "manifest.txt").is_file()
needs_build = pytest.mark.skipif(not BUILT, reason="data/v9_4/release is not built")


def make_row(**over):
    return {"document_id": "DOC-1", "filename": "a", "split": "train", "expected": "corporate_record",
            "expected_subclass": "bylaws", "doc_text": "BYLAWS", "matter_id": "",
            "gt_fields": {"intent": "x", "gt_presence": '{"intent": "populated"}'}, **over}


def test_cell_diff_sees_values_codes_and_types():
    a, b = make_row(thread_size=2), make_row(thread_size="2")
    assert verify.cell_diff(a, b) == {("DOC-1", "thread_size", True): ("2", "2", "", "")}
    b = make_row(thread_size=2)
    gt(b)["gt_presence"] = '{"intent": "pending_annotation"}'
    assert verify.cell_diff(a, b) == {("DOC-1", "intent", False): ("x", "x", "populated", "pending_annotation")}


def test_an_unlogged_change_and_a_false_entry_both_fail():
    base, edits = [make_row()], Edits([make_row()])
    edits.set(edits.rows[0], "intent", "y", rule="r", reason="because")
    log = [vars(c) for c in edits.net_changes()]
    verify._check_changes(edits.rows, base, log)
    with pytest.raises(AssertionError, match="1 cells differ"):
        verify._check_changes(edits.rows, base, [])
    with pytest.raises(AssertionError, match="1 cells differ"):
        verify._check_changes(base, base, log)


def test_an_unsigned_value_cannot_enter_a_release():
    change = {"document_id": "DOC-1", "field": "intent", "top": False, "old": "x", "new": "y",
              "old_presence": "populated", "new_presence": "populated", "basis": "preview", "signer": ""}
    with pytest.raises(AssertionError, match="unsigned value"):
        verify._check_signatures([make_row()], [change], [], preview=False)
    with pytest.raises(AssertionError, match="no sheet holds"):
        verify._check_signatures([make_row()], [{**change, "basis": "signed", "signer": "AB"}], [], preview=False)


def test_an_undecided_subclass_must_keep_its_value():
    p = {"document_id": "DOC-1", "field": "expected_subclass", "gold_was": "bylaws", "gold_now": "indenture",
         "decision": "", "decided_by": ""}
    verify._check_signatures([make_row()], [], [p], preview=False)
    with pytest.raises(AssertionError, match="undecided or rejected"):
        verify._check_signatures([make_row(expected_subclass="indenture")], [], [p], preview=False)
    with pytest.raises(AssertionError, match="accepted value not applied"):
        verify._check_signatures([make_row()], [], [{**p, "decision": "accept", "decided_by": "AB"}], preview=False)


def test_a_one_way_relation_fails():
    rows = [make_row(document_id=i, matter_id="M", related_document_ids=t, relationships=[],
                     gt_fields={"related_document_ids": json.dumps(t), "relationships": "[]", "gt_presence": "{}"})
            for i, t in (("A", ["B"]), ("B", ["A"]))]
    verify._check_relations(rows)
    broken = copy.deepcopy(rows)
    broken[1]["matter_id"], broken[1]["related_document_ids"] = "", []
    broken[1]["gt_fields"]["related_document_ids"] = "[]"
    with pytest.raises(AssertionError, match="not mutual"):
        verify._check_relations(broken)


def test_build_refuses_a_folder_that_is_not_a_build(tmp_path):
    (tmp_path / "keep.txt").write_text("mine")
    with pytest.raises(ValueError, match="not a build"):
        build.build(out=tmp_path)
    assert (tmp_path / "keep.txt").read_text() == "mine"


def test_the_stage_must_be_the_pinned_one(tmp_path):
    (tmp_path / "ground_truth_hardened.jsonl").write_text("{}\n")
    with pytest.raises(ValueError, match="campaign.yaml pins"):
        build.read_stage(tmp_path)


@needs_build
def test_the_release_candidate_passes_every_gate():
    result = verify.verify_release_stage(build.RELEASE_DIR)
    assert len(result["gates"]) == 11
    assert result["publish_ready"] == (signed.open_proposals(signed.load_proposals()) == 0)


@pytest.fixture
def broken_copy(tmp_path):
    out = tmp_path / "release"
    shutil.copytree(build.RELEASE_DIR, out)
    shutil.copyfile(build.report_path(build.RELEASE_DIR), build.report_path(out))
    return out


@needs_build
def test_a_typed_label_that_differs_from_ground_truth_fails(broken_copy):
    rows, schema = tables.read_config(broken_copy, "gt_contract")
    hit = next(r for r in rows if r["governing_law"])
    hit["governing_law"] = "The laws of nowhere."
    tables.write_config(broken_copy, "gt_contract", rows, schema)
    with pytest.raises(AssertionError, match="differs from ground_truth"):
        verify._check_typed(build.read_jsonl(broken_copy / "ground_truth_hardened.jsonl"), broken_copy)


@needs_build
def test_shifted_evidence_fails(broken_copy):
    rows, schema = tables.read_config(broken_copy, "gt_correspondence")
    next(r for r in rows if r["evidence"]["sender"])["evidence"]["sender"][0]["start"] += 1
    tables.write_config(broken_copy, "gt_correspondence", rows, schema)
    with pytest.raises(AssertionError, match="evidence is not the text"):
        verify._check_typed(build.read_jsonl(broken_copy / "ground_truth_hardened.jsonl"), broken_copy)


@needs_build
def test_a_changed_file_fails_the_manifest_and_the_digest(broken_copy):
    with (broken_copy / "README.md").open("a") as fh:
        fh.write("\nedited by hand\n")
    with pytest.raises(AssertionError, match="sha256 mismatch: README.md"):
        verify.verify_release_stage(broken_copy)
    assert tables.content_digest(broken_copy) != json.loads(
        build.report_path(broken_copy).read_text())["content_digest"]


@needs_build
def test_every_class_carries_its_new_labels_and_no_other_class_does():
    from mailroom_eda.gt_presence import BASE_GT_FIELDS, V9_4_FIELDS_BY_CLASS

    for r in build.read_jsonl(build.RELEASE_DIR / "ground_truth_hardened.jsonl"):
        if r["expected"] != "corporate_record":
            assert set(presence(r)) == {*BASE_GT_FIELDS, *V9_4_FIELDS_BY_CLASS[r["expected"]]}, r["document_id"]
