"""Post-publication release verification (mailroom_eda.release_verify).

Offline: every invariant is proven to catch its failure on a synthetic
snapshot; the frozen specs are checked for shape and for agreement with the
pin. Against the pinned local snapshot (``run_all.py --phases P0``): the
parquet facts equal the frozen spec. Live Hub runs are opt-in
(``MAILROOM_LIVE_HUB=1``): every frozen release is re-verified on the Hub.
"""
from __future__ import annotations

import json
import os

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mailroom_eda import release_verify as rv
from mailroom_eda.config import DATA_DIR, REPO_REVISION, REPO_TAG
from mailroom_eda.eval_contract import SPECIALIST_BY_CLASS
from mailroom_eda.identity import content_sha256

CARD = """---
configs:
""" + "".join(
    f"- config_name: {c}\n  data_files:\n  - split: train\n    path: parquet/{c}/train/*\n"
    f"  - split: test\n    path: parquet/{c}/test/*\n" for c in rv.CONFIGS
) + "---\n# card\n"


def _names():
    train = [f"doc{i}.txt" for i in range(40) if not rv.is_test(f"doc{i}.txt")][:4]
    test = [f"doc{i}.txt" for i in range(40) if rv.is_test(f"doc{i}.txt")][:2]
    return {"train": train, "test": test}


def _write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), path)


def _gt_row(name, split, cls="contract"):
    text = f"text of {name}"
    return {"filename": name, "expected": cls, "expected_subclass": "nda", "split": split,
            "gt_fields": json.dumps({"keywords": ["a"]}), "document_id": f"id-{name}",
            "content_sha256": content_sha256(text), "expected_specialist": SPECIALIST_BY_CLASS[cls],
            "annotation_method": "source_native"}


def make_snapshot(root, mutate=None):
    """A minimal, fully valid release snapshot. ``mutate(rows)`` edits rows
    per (config, split) before writing."""
    rows = {}
    for split, names in _names().items():
        rows["default", split] = [{"filename": n, "doc_text": f"text of {n}", "prompt": "",
                                   "metadata": {"source": "x"}} for n in names]
        rows["ground_truth", split] = [_gt_row(n, split) for n in names]
        for cfg in ("bundles", "streams", "fixtures"):
            rows[cfg, split] = [_gt_row(f"{cfg}-{n}", split) for n in names[:1]]
    if mutate:
        mutate(rows)
    for (cfg, split), rs in rows.items():
        _write(root / "parquet" / cfg / split / f"{split}-00000-of-00001.parquet", rs)
    gt = rows["ground_truth", "train"] + rows["ground_truth", "test"]
    sidecars = {"ground_truth_hardened.jsonl": gt}
    for cfg in ("bundles", "streams", "fixtures"):
        sidecars[f"{cfg}.jsonl"] = rows[cfg, "train"] + rows[cfg, "test"]
    for name, rs in sidecars.items():
        (root / name).write_text("".join(json.dumps(r) + "\n" for r in rs), encoding="utf-8")
    (root / "README.md").write_text(CARD, encoding="utf-8")
    write_manifest(root)
    return root


def write_manifest(root):
    lines = [f"  {f}  {rv.sha256_path(root / f)}\n" for f in rv.served_files(root)
             if f not in rv.UNHASHED]
    (root / "manifest.txt").write_text("rows : n\nsha256     :\n" + "".join(lines), encoding="utf-8")


def checks(root):
    return [f.check for f in rv.check_invariants(root)]


def test_a_valid_snapshot_passes_every_invariant(tmp_path):
    assert rv.check_invariants(make_snapshot(tmp_path)) == []


def test_manifest_catches_changed_unlisted_and_missing_files(tmp_path):
    snap = make_snapshot(tmp_path)
    (snap / "README.md").write_text(CARD + "edited\n", encoding="utf-8")
    assert [str(f) for f in rv.check_manifest(snap)] == ["[manifest] sha256 mismatch: README.md"]
    write_manifest(snap)
    (snap / "extra.json").write_text("{}", encoding="utf-8")
    assert "[manifest_coverage] served file not in the manifest: extra.json" in [str(f) for f in rv.check_manifest(snap)]
    write_manifest(snap)
    (snap / "extra.json").unlink()
    assert "does not serve: extra.json" in str(rv.check_manifest(snap))


def test_card_must_declare_every_parquet_dir(tmp_path):
    snap = make_snapshot(tmp_path)
    _write(snap / "parquet" / "secret" / "train" / "x.parquet", [{"a": 1}])
    assert "parquet file in no card config: parquet/secret/train/x.parquet" in str(rv.check_card_configs(snap))


@pytest.mark.parametrize("split", ["train", "test"])
def test_blind_config_rejects_a_label_column(tmp_path, split):
    def add_label(rows):
        for r in rows["default", split]:
            r["expected"] = "contract"
    assert "blind" in checks(make_snapshot(tmp_path, add_label))


@pytest.mark.parametrize("key", ["intent", "expected_specialist", "cuad_clause_labels", "cuad_clauses", "entity_name"])
def test_blind_metadata_rejects_a_label_key(tmp_path, key):
    def leak(rows):
        for split in ("train", "test"):
            for r in rows["default", split]:
                r["metadata"] = {"source": "x", key: "v"}
    assert f"label keys ['{key}']" in str(rv.check_blind(make_snapshot(tmp_path, leak)))


@pytest.mark.parametrize("name,test", [('doc2.txt', True), ('doc7.txt', True), ('doc20.txt', True),
                                       ('GAINSCOINC_01_21_2010-EX-10.41-SPONSORSHIP AGREEMENT.PDF', False), ('property:269222192.txt', False), ('ünïcode.txt', False)])
def test_split_rule_matches_the_build_rule(name, test):
    """Expected values were computed once from md5(name) % 10 == 0, independently of
    both implementations, so a change to either rule shows up here."""
    from mailroom_eda.config import split_rule

    assert rv.is_test(name) is test
    assert split_rule(name) == ("test" if test else "train")


def test_split_rule_is_enforced(tmp_path):
    def swap(rows):
        moved = rows["default", "train"].pop()
        rows["default", "test"].append(moved)
    found = rv.check_splits_and_identity(make_snapshot(tmp_path, swap))
    assert any(f.check == "split" for f in found) and any(f.check == "identity" for f in found)


def test_content_hash_must_match_the_blind_text(tmp_path):
    def drift(rows):
        rows["default", "train"][0]["doc_text"] = "changed"
    assert "content_sha256 != default doc_text on 1 rows" in str(
        rv.check_splits_and_identity(make_snapshot(tmp_path, drift)))


def test_document_ids_must_be_unique(tmp_path):
    def dup(rows):
        rows["ground_truth", "train"][1]["document_id"] = rows["ground_truth", "train"][0]["document_id"]
    assert "not unique" in str(rv.check_splits_and_identity(make_snapshot(tmp_path, dup)))


def test_a_class_must_route_to_one_specialist(tmp_path):
    def misroute(rows):
        rows["fixtures", "train"][0]["expected_specialist"] = "other_specialist"
    assert [f.check for f in rv.check_routing(make_snapshot(tmp_path, misroute))] == ["routing"]


def test_sidecars_must_be_line_safe_and_complete(tmp_path):
    snap = make_snapshot(tmp_path)
    path = snap / "bundles.jsonl"
    path.write_text(path.read_text(encoding="utf-8").replace("bundles-", "bun\u2028dles-"), encoding="utf-8")
    assert "raw line separators ['0x2028']" in str(rv.check_sidecars(snap))
    lines = (snap / "streams.jsonl").read_text(encoding="utf-8").splitlines(keepends=True)
    (snap / "streams.jsonl").write_text("".join(lines[:-1]), encoding="utf-8")
    assert "streams.jsonl has 1 rows, streams parquet has 2" in str(rv.check_sidecars(snap))


def test_facts_are_compared_exactly(tmp_path):
    snap = make_snapshot(tmp_path)
    spec = rv.make_spec("v0.1", "abc", rv.collect_facts(snap))
    assert rv.compare_facts(rv.collect_facts(snap), spec) == []
    spec["rows"]["default"]["test"] += 1
    spec["routing"]["contract"] = {"contracts_specialist": 1}
    found = [str(f) for f in rv.compare_facts(rv.collect_facts(snap), spec)]
    assert found == ["[spec] rows.default: expected {'train': 4, 'test': 3}, got {'train': 4, 'test': 2}",
                     ("[spec] routing.contract: expected {'contracts_specialist': 1}, "
                      "got {'contracts_specialist': 12}")]


def test_accepted_findings_need_a_reason_and_must_keep_occurring():
    f = rv.Finding("manifest_coverage", "x")
    with pytest.raises(ValueError, match="reason"):
        rv.make_spec("v0.1", "abc", {}, accepted=[f])
    spec = rv.make_spec("v0.1", "abc", {}, accepted=[f], reason="immutable")
    assert rv.apply_accepted([f, rv.Finding("blind", "y")], spec) == [rv.Finding("blind", "y")]
    assert rv.apply_accepted([], spec) == [
        rv.Finding("spec", "accepted finding no longer occurs: [manifest_coverage] x")]


def test_resolve_tag_returns_the_commit_not_the_tag_object():
    from types import SimpleNamespace as NS

    class Api:
        def list_repo_refs(self, repo, repo_type):
            return NS(tags=[NS(name="v9.3", target_commit="tagobject")])

        def dataset_info(self, repo, revision):
            assert revision == "v9.3"
            return NS(sha="commit")

    assert rv.resolve_tag(Api(), "v9.3") == "commit"
    with pytest.raises(LookupError):
        rv.resolve_tag(Api(), "v9.9")


def test_versions_sort_numerically():
    assert sorted(["v9.10", "v9.2", "v10.0", "v9.9"], key=rv.version_key) == ["v9.2", "v9.9", "v9.10", "v10.0"]


# --- the frozen specs ------------------------------------------------------

def test_the_pinned_release_has_a_frozen_spec():
    """Re-pinning config.py to a new release without freezing its spec fails here."""
    spec = rv.load_spec(REPO_TAG)
    assert spec["tag"] == REPO_TAG and spec["revision"] == REPO_REVISION


def test_the_pinned_release_routes_every_class_to_its_own_specialist():
    routing = rv.load_spec(REPO_TAG)["routing"]
    assert {c: list(by) for c, by in routing.items()} == {c: [s] for c, s in SPECIALIST_BY_CLASS.items()}


@pytest.mark.parametrize("tag", rv.frozen_tags())
def test_frozen_specs_are_well_formed_and_label_free(tag):
    spec = rv.load_spec(tag)
    assert spec["format"] == rv.SPEC_FORMAT and spec["tag"] == tag and len(spec["revision"]) == 40
    allowed = set(rv.SPEC_META) | {"rows", "columns", "classes", "subclasses", "annotation_method",
                                   "gt_fields_keys", "routing", "blind_metadata_keys", "files"}
    assert set(spec) <= allowed  # aggregates only: no per-row values can ride in a spec
    assert spec["columns"]["default"] == list(rv.BLIND_COLUMNS)
    assert not rv.LABEL_KEYS & set(spec["blind_metadata_keys"])
    assert all(a["reason"].strip() for a in spec.get("accepted_findings", []))


def test_the_local_pinned_snapshot_matches_the_frozen_spec():
    marker = DATA_DIR / ".hub_revision"
    if not marker.is_file() or marker.read_text(encoding="utf-8").strip() != REPO_REVISION:
        pytest.skip("pinned Hub snapshot not fetched (run_all.py --phases P0)")
    spec = rv.load_spec(REPO_TAG)
    facts = rv.collect_facts(DATA_DIR)
    parquet_facts = ("rows", "columns", "classes", "subclasses", "annotation_method",
                     "gt_fields_keys", "routing", "blind_metadata_keys")
    assert rv.compare_facts({k: facts[k] for k in parquet_facts}, {k: spec[k] for k in parquet_facts}) == []
    assert (rv.check_presence(DATA_DIR) + rv.check_blind(DATA_DIR) + rv.check_splits_and_identity(DATA_DIR)
            + rv.check_routing(DATA_DIR) + rv.check_routing_matches_registry(DATA_DIR)) == []
    local = {f: rv.sha256_path(DATA_DIR / f) for f in spec["files"] if f.startswith("parquet/")}
    assert local == {f: s for f, s in spec["files"].items() if f.startswith("parquet/")}


@pytest.mark.skipif(os.environ.get("MAILROOM_LIVE_HUB") != "1", reason="live Hub check (MAILROOM_LIVE_HUB=1)")
@pytest.mark.parametrize("tag", rv.frozen_tags())
def test_live_release_on_the_hub(tag, tmp_path):
    from huggingface_hub import HfApi

    assert rv.verify_release(HfApi(), tag, cache_dir=tmp_path) == []


# --- review findings (stand-in review of 9363de2) ---------------------------

def test_card_must_map_each_config_to_its_own_dirs(tmp_path):
    snap = make_snapshot(tmp_path)
    card = CARD.replace("path: parquet/default/train/*", "path: parquet/ground_truth/train/*")
    (snap / "README.md").write_text(card, encoding="utf-8")
    assert "config default maps to" in str(rv.check_card_configs(snap))
    swapped = CARD.replace("parquet/bundles/train/*", "TMP").replace(
        "parquet/bundles/test/*", "parquet/bundles/train/*").replace("TMP", "parquet/bundles/test/*")
    (snap / "README.md").write_text(swapped, encoding="utf-8")
    assert "config bundles maps to" in str(rv.check_card_configs(snap))


def test_blind_metadata_must_be_a_struct(tmp_path):
    def stringify(rows):
        for r in rows["default", "test"]:
            r["metadata"] = json.dumps({"intent": "notice"})
    assert "metadata is not a struct on 2 rows" in str(rv.check_blind(make_snapshot(tmp_path, stringify)))


@pytest.mark.parametrize("key,label", [("gt_intent", True), ("expected_class", True), ("doc_label", True),
                                       ("routing_specialist", True), ("source", False), ("subject", False)])
def test_label_shaped_keys_are_caught(key, label):
    assert rv.is_label_key(key) is label


def test_every_config_must_be_present_with_rows(tmp_path):
    import shutil

    snap = make_snapshot(tmp_path)
    shutil.rmtree(snap / "parquet" / "streams" / "test")
    _write(snap / "parquet" / "fixtures" / "test" / "test-00000-of-00001.parquet", [{"filename": "x"}])
    found = [str(f) for f in rv.check_presence(snap)]
    assert "[presence] streams/test: no parquet files" in found
    assert any(f.startswith("[schema] fixtures: shards disagree") for f in found)


def test_an_empty_split_is_reported(tmp_path):
    snap = make_snapshot(tmp_path)
    path = snap / "parquet" / "bundles" / "test" / "test-00000-of-00001.parquet"
    pq.write_table(pq.read_table(path).slice(0, 0), path)
    assert "[presence] bundles/test: no rows" in [str(f) for f in rv.check_presence(snap)]


def test_ground_truth_needs_its_split_column(tmp_path):
    def drop(rows):
        for s in ("train", "test"):
            for r in rows["ground_truth", s]:
                del r["split"]
    found = [str(f) for f in rv.check_invariants(make_snapshot(tmp_path, drop))]
    assert "[schema] ground_truth/train has no split column" in found
    assert any("split column disagrees" in f for f in found)


def test_routed_rows_need_a_specialist(tmp_path):
    def blank(rows):
        rows["streams", "test"][0]["expected_specialist"] = ""
    assert "[routing] streams/test: 1 rows without a class or specialist" in [
        str(f) for f in rv.check_routing(make_snapshot(tmp_path, blank))]


def test_a_new_release_must_route_per_the_registry(tmp_path):
    def old(rows):
        for rs in rows.values():
            for r in rs:
                if "expected_specialist" in r:
                    r["expected_specialist"] = "legacy_specialist"
    snap = make_snapshot(tmp_path, old)
    assert rv.check_routing(snap) == []  # consistent, so the invariant passes
    assert "the registry says 'contracts_specialist'" in str(rv.check_routing_matches_registry(snap))


def test_an_observed_fact_the_spec_does_not_pin_fails(tmp_path):
    snap = make_snapshot(tmp_path)
    spec = rv.make_spec("v0.1", "abc", rv.collect_facts(snap))
    del spec["routing"]
    assert [str(f) for f in rv.compare_facts(rv.collect_facts(snap), spec)] == [
        "[spec] observed fact 'routing' is not pinned by the spec"]


def test_unparseable_gt_fields_is_reported_not_raised(tmp_path):
    def corrupt(rows):
        rows["ground_truth", "train"][0]["gt_fields"] = "{not json"
    snap = make_snapshot(tmp_path, corrupt)
    assert "gt_fields does not parse" in str(rv.check_invariants(snap))
    assert rv.collect_facts(snap)["gt_fields_keys"] == ["keywords"]


def test_only_manifest_findings_can_be_accepted():
    with pytest.raises(ValueError, match=r"\['blind'\] can never be accepted"):
        rv.make_spec("v0.1", "abc", {}, accepted=[rv.Finding("blind", "x")], reason="r")


def test_fetch_takes_only_a_commit_and_uses_a_fresh_dir_per_call(tmp_path, monkeypatch):
    import huggingface_hub

    with pytest.raises(ValueError, match="not a commit sha"):
        rv.fetch("", cache_dir=tmp_path)
    sha = "a" * 40
    (tmp_path / sha).mkdir()
    (tmp_path / sha / "stale.txt").write_text("x", encoding="utf-8")
    seen = []
    monkeypatch.setattr(huggingface_hub, "snapshot_download", lambda **k: seen.append(k["local_dir"]))
    first, second = rv.fetch(sha, cache_dir=tmp_path), rv.fetch(sha, cache_dir=tmp_path)
    assert first != second and seen == [first, second]  # concurrent runs never share a dir
    assert not (first / "stale.txt").exists() and first.parent == tmp_path


def test_ground_truth_filenames_must_be_unique(tmp_path):
    def dup(rows):
        rows["ground_truth", "train"].append(dict(rows["ground_truth", "train"][0], document_id="id-other"))
    assert "[identity] ground_truth/train: duplicate filenames" in [
        str(f) for f in rv.check_splits_and_identity(make_snapshot(tmp_path, dup))]


SHA = "c" * 40


class _Api:
    def __init__(self, sha=SHA):
        self.sha = sha

    def list_repo_refs(self, repo, repo_type):
        from types import SimpleNamespace as NS
        return NS(tags=[NS(name="v1.0", target_commit="tagobject"), NS(name="v1.1", target_commit="t2")])

    def dataset_info(self, repo, revision):
        from types import SimpleNamespace as NS
        return NS(sha=self.sha)


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """Specs in tmp; fetch copies a synthetic snapshot; no network card check."""
    import shutil

    monkeypatch.setattr(rv, "SPEC_DIR", tmp_path / "specs")
    monkeypatch.setattr(rv, "check_card_on_hub", lambda snap: [])
    source = {"snap": make_snapshot(tmp_path / "source")}

    def fake_fetch(revision, repo_id=rv.REPO_ID, cache_dir=rv.CACHE_DIR):
        dest = tmp_path / "cache" / revision
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(source["snap"], dest)
        return dest

    monkeypatch.setattr(rv, "fetch", fake_fetch)
    return source


def test_freeze_then_verify_round_trip_and_cleanup(tmp_path, hub):
    spec, _ = rv.freeze_release(_Api(), "v1.0")
    assert spec["revision"] == SHA and spec["tag"] == "v1.0"
    rv.write_spec(spec)
    assert rv.verify_release(_Api(), "v1.0", cache_dir=tmp_path / "cache") == []
    assert not (tmp_path / "cache" / SHA).exists()


def test_verify_reports_a_moved_tag_and_a_foreign_spec(tmp_path, hub):
    rv.write_spec(rv.freeze_release(_Api(), "v1.0")[0])
    found = [str(f) for f in rv.verify_release(_Api("d" * 40), "v1.0", repo_id="someone/else")]
    assert found[0] == f"[spec] spec is for {rv.REPO_ID}, not someone/else"
    assert found[1] == f"[tag] v1.0 resolves to {'d' * 40}, spec pins {SHA}"


def test_freeze_refuses_an_existing_spec_without_refreeze(hub):
    rv.write_spec(rv.freeze_release(_Api(), "v1.0")[0])
    spec, lines = rv.freeze_release(_Api(), "v1.0")
    assert spec is None and "already exists" in lines[0]
    spec, lines = rv.freeze_release(_Api(), "v1.0", refreeze=True)
    assert spec is not None and "changes since the existing spec:" in lines


def test_freeze_refuses_a_failing_release(tmp_path, hub):
    def leak(rows):
        for r in rows["default", "test"]:
            r["metadata"] = {"source": "x", "intent": "notice"}
    hub["snap"] = make_snapshot(tmp_path / "leaky", leak)
    spec, lines = rv.freeze_release(_Api(), "v1.0", accept_reason="please")
    assert spec is None and any("label keys ['intent']" in ln for ln in lines)


def test_freeze_records_reviewed_manifest_findings(tmp_path, hub):
    snap = hub["snap"]
    (snap / "notes.txt").write_text("x", encoding="utf-8")  # served but unhashed
    spec, lines = rv.freeze_release(_Api(), "v1.0")
    assert spec is None and "--accept-findings" in lines[-1]
    spec, lines = rv.freeze_release(_Api(), "v1.0", accept_reason="immutable")
    assert spec["accepted_findings"] == [{"finding": "[manifest_coverage] served file not in the manifest: notes.txt",
                                          "reason": "immutable"}]


def test_freeze_refuses_new_blind_metadata_keys(tmp_path, hub):
    rv.write_spec(rv.freeze_release(_Api(), "v1.0")[0])

    def add_key(rows):
        for s in ("train", "test"):
            for r in rows["default", s]:
                r["metadata"] = {"source": "x", "category": "Distributor"}
    hub["snap"] = make_snapshot(tmp_path / "next", add_key)
    spec, lines = rv.freeze_release(_Api("e" * 40), "v1.1")
    assert spec is None and "adds blind metadata keys ['category']" in lines[0]
    spec, _ = rv.freeze_release(_Api("e" * 40), "v1.1", allow_new_blind_keys=True)
    assert spec["blind_metadata_keys"] == ["category", "source"]


def test_verify_all_keeps_going_past_a_broken_release(monkeypatch, capsys):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "verify_release_cli", rv.Path(__file__).resolve().parents[1] / "scripts" / "publish" / "verify_release.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    calls = []

    def fake_verify(api, tag, **k):
        calls.append(tag)
        if tag == "v1.0":
            raise LookupError("no tag 'v1.0'")
        return []

    monkeypatch.setattr(rv, "verify_release", fake_verify)
    monkeypatch.setattr(rv, "load_spec", lambda tag: {"revision": "f" * 40})
    assert [cli.verify(None, t) for t in ("v1.0", "v1.1")] == [1, 0]
    assert calls == ["v1.0", "v1.1"]
    assert "FAIL v1.0: LookupError" in capsys.readouterr().out


# --- stand-in review of 9363de2..7677183 ------------------------------------

def test_a_sha_mismatch_can_never_be_accepted(hub):
    snap = hub["snap"]
    (snap / "README.md").write_text(CARD + "corrupted\n", encoding="utf-8")
    spec, lines = rv.freeze_release(_Api(), "v1.0", accept_reason="immutable")
    assert spec is None and "  [manifest] sha256 mismatch: README.md" in lines
    with pytest.raises(ValueError, match=r"\['manifest'\] can never be accepted"):
        rv.make_spec("v1.0", SHA, {}, accepted=[rv.Finding("manifest", "sha256 mismatch: x")], reason="r")


def test_freeze_refuses_legacy_routing(tmp_path, hub):
    def old(rows):
        for rs in rows.values():
            for r in rs:
                if "expected_specialist" in r:
                    r["expected_specialist"] = "legacy_specialist"
    hub["snap"] = make_snapshot(tmp_path / "legacy", old)
    spec, lines = rv.freeze_release(_Api(), "v1.0")
    assert spec is None and any("the registry says 'contracts_specialist'" in ln for ln in lines)


def test_fetch_removes_a_failed_download(tmp_path, monkeypatch):
    import huggingface_hub

    def boom(**k):
        (k["local_dir"] / "partial.parquet").write_text("x", encoding="utf-8")
        raise OSError("connection reset")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", boom)
    with pytest.raises(OSError):
        rv.fetch("b" * 40, cache_dir=tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("key", ["Intent", "EXPECTED_SPECIALIST", "Keywords"])
def test_label_keys_match_case_insensitively(key):
    assert rv.is_label_key(key)


def test_card_mapping_form_is_read(tmp_path):
    snap = make_snapshot(tmp_path)
    card = "---\nconfigs:\n" + "".join(
        f"- config_name: {c}\n  data_files:\n    train: parquet/{c}/train/*\n    test: parquet/{c}/test/*\n"
        for c in rv.CONFIGS) + "---\n# card\n"
    (snap / "README.md").write_text(card, encoding="utf-8")
    assert rv.check_card_configs(snap) == []


# --- extra configs (v9.4 on) -------------------------------------------------

def _with_extras(root, mutate=None, before=None):
    """A valid snapshot plus the four shapes of extra config: the blind one, one row per
    document, one typed table per class, and one row per expert answer. ``mutate(rows)``
    edits the extra rows per (config, split); ``before`` edits the five configs."""
    snap = make_snapshot(root, before)
    rows = {}
    for s in rv.SPLITS:
        gt = rv.read_rows(snap, "ground_truth", s)
        rows["blind", s] = [{"document_id": r["document_id"], "doc_text": f"text of {r['filename']}"} for r in gt]
        rows["documents", s] = [{"document_id": r["document_id"], "filename": r["filename"], "split": s} for r in gt]
        rows["gt_contract", s] = [{"document_id": r["document_id"], "governing_law": "New York"} for r in gt
                                  if r["expected"] == "contract"]
        rows["cuad_clauses", s] = [{"document_id": gt[0]["document_id"], "start": n} for n in (1, 2)]
    if mutate:
        mutate(rows)
    for (cfg, s), rs in rows.items():
        _write(snap / "parquet" / cfg / s / f"{s}-00000-of-00001.parquet", rs)
    _declare(snap, sorted({cfg for cfg, _ in rows}))
    return snap


def _declare(snap, configs):
    """Add ``configs`` to the card and re-hash the files, as a normal release build does."""
    extra = "".join(f"- config_name: {c}\n  data_files:\n  - split: train\n    path: parquet/{c}/train/*\n"
                    f"  - split: test\n    path: parquet/{c}/test/*\n" for c in configs)
    (snap / "README.md").write_text(CARD.replace("---\n# card", extra + "---\n# card"), encoding="utf-8")
    write_manifest(snap)


def _found(snap):
    return [str(f) for f in rv.check_invariants(snap)]


def test_declared_extra_configs_pass_and_their_shape_is_frozen(tmp_path):
    snap = _with_extras(tmp_path)
    assert _found(snap) == []
    facts = rv.collect_facts(snap)
    assert facts["rows"]["blind"] == {"train": 4, "test": 2}
    assert facts["rows"]["cuad_clauses"] == {"train": 2, "test": 2}
    assert facts["columns"]["gt_contract"] == ["document_id", "governing_law"]
    spec = rv.make_spec("v0.1", "abc", rv.collect_facts(snap))
    del spec["rows"]["blind"]
    assert "rows.blind: expected None" in str(rv.compare_facts(facts, spec))


def test_every_extra_config_has_a_known_kind():
    assert set(rv.EXTRA_CONFIGS.values()) == {"blind", "labels"}
    assert [c for c, kind in rv.EXTRA_CONFIGS.items() if kind == "blind"] == ["blind"]
    assert not set(rv.EXTRA_CONFIGS) & set(rv.CONFIGS)
    assert {c.removeprefix("gt_") for c in rv.EXTRA_CONFIGS if c.startswith("gt_")} == set(SPECIALIST_BY_CLASS)
    assert set(rv.ANSWER_CONFIGS) <= set(rv.EXTRA_CONFIGS)
    assert set(rv.ANSWER_CONFIGS.values()) <= set(SPECIALIST_BY_CLASS)


def test_an_undeclared_config_is_refused_even_with_a_clean_card_and_manifest(tmp_path):
    """Finding R09: a sixth config with labels passed every content check."""
    def smuggle(rows):
        for s in rv.SPLITS:
            rows["renders", s] = [{"document_id": r["document_id"], "expected": "contract"}
                                  for r in rows["blind", s]]
    assert _found(_with_extras(tmp_path, smuggle)) == [
        "[extra_config] config renders is not declared in EXTRA_CONFIGS as blind or labels"]


def test_a_config_named_only_on_the_card_is_checked(tmp_path):
    snap = make_snapshot(tmp_path)
    _declare(snap, ["blind", "renders"])
    found = _found(snap)
    assert "[presence] blind/test: no parquet files" in found
    assert any("config renders is not declared" in f for f in found)
    assert not any(f.startswith(("[blind]", "[identity]")) for f in found)  # a missing split is reported once


def test_a_config_served_but_not_on_the_card_is_checked(tmp_path):
    snap = _with_extras(tmp_path, lambda rows: rows["blind", "test"][0].update(expected="contract"))
    (snap / "README.md").write_text(CARD, encoding="utf-8")
    assert any(f.startswith("[blind] blind/test columns") for f in _found(snap))
    _write(snap / "parquet" / "renders" / "train" / "x.parquet", [{"document_id": "a"}])
    assert "[extra_config] config renders is not declared in EXTRA_CONFIGS as blind or labels" in _found(snap)


def test_an_extra_config_must_map_to_its_own_dirs(tmp_path):
    snap = _with_extras(tmp_path)
    card = (snap / "README.md").read_text(encoding="utf-8")
    (snap / "README.md").write_text(card.replace("parquet/blind/test/*", "parquet/documents/test/*"), encoding="utf-8")
    write_manifest(snap)
    assert any(f.startswith("[card] config blind maps to") for f in _found(snap))


@pytest.mark.parametrize("split", rv.SPLITS)
@pytest.mark.parametrize("column", ["expected", "filename", "metadata"])
def test_blind_holds_only_the_id_and_the_text(tmp_path, split, column):
    """Not even the filename: it names the class on most rows."""
    def add(rows):
        for r in rows["blind", split]:
            r[column] = "x"
    assert any(f.startswith(f"[blind] blind/{split} columns") for f in _found(_with_extras(tmp_path, add)))


def test_blind_text_must_be_the_published_text(tmp_path):
    def edit(rows):
        rows["blind", "train"][0]["doc_text"] += " (label: nda)"
    assert _found(_with_extras(tmp_path, edit)) == ["[blind] blind/train: doc_text is not the published text on 1 rows"]


@pytest.mark.parametrize("cfg", ["blind", "documents", "gt_contract", "cuad_clauses"])
def test_an_extra_row_must_name_a_ground_truth_document(tmp_path, cfg):
    def orphan(rows):
        rows[cfg, "test"].append({**rows[cfg, "test"][0], "document_id": "id-nowhere"})
    assert f"[identity] {cfg}/test: 1 document_id values are not in ground_truth, e.g. id-nowhere" in _found(
        _with_extras(tmp_path, orphan))


@pytest.mark.parametrize("cfg", ["blind", "documents", "gt_contract", "cuad_clauses"])
def test_an_extra_row_must_sit_in_its_documents_split(tmp_path, cfg):
    def move(rows):
        rows[cfg, "train"].append(rows[cfg, "test"][-1])
    found = _found(_with_extras(tmp_path, move))
    assert any(f.startswith(f"[split] {cfg}/train: 1 documents are in ground_truth/test") for f in found)


def test_an_extra_config_needs_document_ids(tmp_path):
    def rename(rows):
        for s in rv.SPLITS:
            rows["cuad_clauses", s] = [{"doc": r["document_id"]} for r in rows["cuad_clauses", s]]

    def blank(rows):
        rows["cuad_clauses", "test"][0]["document_id"] = None
    assert "[identity] cuad_clauses/test has no document_id column" in _found(_with_extras(tmp_path / "a", rename))
    assert ("[identity] cuad_clauses/test: 1 document_id values are not in ground_truth, e.g. None"
            in _found(_with_extras(tmp_path / "b", blank)))


@pytest.mark.parametrize("cfg", ["blind", "documents", "gt_contract"])
def test_a_per_document_config_covers_each_document_once(tmp_path, cfg):
    def lose(rows):
        rows[cfg, "train"].pop()

    def repeat(rows):
        rows[cfg, "train"].append(rows[cfg, "train"][0])
    missing = [f for f in _found(_with_extras(tmp_path / "a", lose)) if f.startswith("[identity]")]
    assert len(missing) == 1 and "(1 missing, 0 extra)" in missing[0]
    assert f"[identity] {cfg}/train: duplicate document_id values" in _found(_with_extras(tmp_path / "b", repeat))


@pytest.mark.parametrize("cfg", ["gt_contract", "cuad_clauses"])
def test_a_class_config_holds_only_its_class(tmp_path, cfg):
    def one_merger(rows):
        rows["ground_truth", "train"][1].update(
            expected="merger_agreement", expected_specialist=SPECIALIST_BY_CLASS["merger_agreement"])
    assert _found(_with_extras(tmp_path / "ok", before=one_merger)) == []

    def add_merger(rows):
        rows[cfg, "train"].append({**rows[cfg, "train"][0],
                                   "document_id": rows["blind", "train"][1]["document_id"]})
    assert _found(_with_extras(tmp_path / "bad", add_merger, one_merger)) == [
        f"[identity] {cfg}/train: covers other documents than ground_truth class contract (0 missing, 1 extra)"]


def test_repeated_columns_must_agree_with_ground_truth(tmp_path):
    def swap(rows):
        rows["gt_contract", "train"] = [{**r, "expected_subclass": "nda"} for r in rows["gt_contract", "train"]]
        rows["gt_contract", "test"] = [{**r, "expected_subclass": "lease"} for r in rows["gt_contract", "test"]]
        rows["documents", "test"][0]["split"] = "train"
        rows["documents", "test"][1]["filename"] = "other.txt"
    assert _found(_with_extras(tmp_path, swap)) == [
        "[identity] documents/test: filename differs from ground_truth on 1 rows",
        "[identity] documents/test: split differs from ground_truth on 1 rows",
        "[identity] gt_contract/test: expected_subclass differs from ground_truth on 2 rows"]


def test_typed_columns_must_have_one_type_across_splits(tmp_path):
    def all_null(rows):
        for r in rows["gt_contract", "test"]:
            r["governing_law"] = None  # written as arrow type null, not string
    assert any(f.startswith("[schema] gt_contract: shards disagree")
               for f in _found(_with_extras(tmp_path / "a", all_null)))

    def all_null_bundle(rows):  # the five older configs are compared by column name, as they always were
        rows["bundles", "test"][0]["expected_subclass"] = None
    assert _found(make_snapshot(tmp_path / "b", all_null_bundle)) == []


def _changes(snap, records, rehash=True):
    (snap / rv.LABEL_CHANGES).write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    if rehash:
        write_manifest(snap)


def test_label_changes_name_documents_of_the_release(tmp_path):
    snap = make_snapshot(tmp_path)
    good = {s: {"document_id": rv.read_rows(snap, "ground_truth", s)[0]["document_id"], "split": s,
                "field": "intent"} for s in rv.SPLITS}
    _changes(snap, good.values())
    assert _found(snap) == []
    for bad in ({**good["test"], "document_id": "id-nowhere"}, {**good["test"], "split": "train"},
                {**good["test"], "field": ""}):
        _changes(snap, [good["train"], bad])
        assert _found(snap) == [("[sidecar] label_changes.jsonl: 1 records name no field, or no ground_truth "
                                 "document in their split, e.g. line 2")]
    _changes(snap, [])
    assert _found(snap) == ["[sidecar] label_changes.jsonl is empty"]


def test_label_changes_are_line_safe_and_hashed(tmp_path):
    snap = make_snapshot(tmp_path)
    _changes(snap, [], rehash=False)
    assert "[manifest_coverage] served file not in the manifest: label_changes.jsonl" in _found(snap)
    (snap / rv.LABEL_CHANGES).write_text('{"old": "a\u2028b"}\n{broken\n', encoding="utf-8")
    write_manifest(snap)
    assert _found(snap) == ["[sidecar] label_changes.jsonl carries raw line separators ['0x2028']",
                            "[sidecar] label_changes.jsonl line 2 is not JSON"]


@pytest.mark.parametrize("key", [
    "sender", "recipient", "additional_recipients", "communication_date", "document_name", "governing_law",
    "agreement_date", "renewal_terms", "outside_date", "merger_sub", "target", "acquirer",
    "parent_termination_fee", "merger_consideration", "claim_checklist", "entity_name"])
def test_the_leak_guard_knows_the_v9_4_labels_and_older_builders_do_not_stage_them(key):
    from mailroom_eda.release_sections import GT_SCALAR_KEYS

    assert rv.is_label_key(key) and rv.is_label_key(key.upper())
    assert key not in GT_SCALAR_KEYS  # stage_parquet and run_all make a column of every name there


@pytest.mark.parametrize("tag", [t for t in rv.frozen_tags() if rv.version_key(t) < (9, 4)])
def test_releases_before_v9_4_froze_five_configs_only(tag):
    spec = rv.load_spec(tag)
    assert set(spec["rows"]) == set(spec["columns"]) == set(rv.CONFIGS)
    assert not any(rv.is_label_key(k) for k in spec["blind_metadata_keys"])


def test_extra_configs_built_from_the_real_stage_pass(tmp_path):
    import shutil

    stage = DATA_DIR / "v9_4" / "stage"
    if not stage.is_dir():
        pytest.skip("data/v9_4/stage not built")
    shutil.copytree(stage / "parquet" / "ground_truth", tmp_path / "parquet" / "ground_truth")
    for s in rv.SPLITS:
        text = {r["filename"]: r["doc_text"] for r in rv.read_rows(stage, "default", s)}
        gt = rv.read_rows(stage, "ground_truth", s)
        tables = {"blind": [{"document_id": r["document_id"], "doc_text": text[r["filename"]]} for r in gt],
                  "documents": [{k: r[k] for k in ("document_id", "filename", "split", "content_sha256")} for r in gt]}
        for r in gt:
            tables.setdefault(f"gt_{r['expected']}", []).append({"document_id": r["document_id"]})
        for cfg, rs in tables.items():
            _write(tmp_path / "parquet" / cfg / s / f"{s}-00000-of-00001.parquet", rs)
    assert rv.check_extra_configs(tmp_path) == []
    rows = rv.collect_facts(tmp_path)["rows"]
    assert {c: sum(by.values()) for c, by in rows.items()} == {
        "blind": 3292, "documents": 3292, "ground_truth": 3292, "gt_contract": 597, "gt_merger_agreement": 151,
        "gt_correspondence": 1000, "gt_insurance_claim": 1100, "gt_corporate_record": 444}
