"""mailroom_eda.labeling.staged: the sandbox's staged overlay becomes review candidates, never labels.

Network-free; rows come from the v9.4-shaped fixtures of test_v10_build."""
from __future__ import annotations

import csv
import hashlib
import json

import pytest
from test_v10_build import contract_row, insurance_row

from mailroom_eda.labeling import staged
from mailroom_eda.labeling.operate import GOLD_CORRECTION_COLUMNS


def _record(row, cls, **labels):
    return {"doc_id": row["document_id"], "doc_class": cls, "content_sha256": row["content_sha256"],
            "labels": labels}


def _lab(value, presence="populated", **kw):
    return {"value": value, "presence": presence, "source": "cuad_span", "agreement": "unanimous",
            "override": False, "evidence": [{"text": "governed by the laws of Delaware"}], **kw}


def test_pending_cells_become_fill_candidates_and_gold_wins_or_is_a_correction():
    contract, claim = contract_row(), insurance_row()
    records = [
        _record(contract, "contract", governing_law=_lab("Delaware"), parties=_lab(["Acme", "Beta"]),
                subclass=_lab("license"), cuad_clauses=_lab(["Governing Law"])),
        _record(claim, "insurance_claim", claim_number=_lab("123"),
                claimed_amount=_lab("45.0", override=True), date_of_loss=_lab(None, "documented_absence")),
    ]
    fills, corrections, counts = staged.candidates(records, [contract, claim], "9.3.1-rc.3")
    assert sorted((f["field"], f["value"]) for f in fills) == [("governing_law", "Delaware"),
                                                               ("parties", '["Acme", "Beta"]')]
    assert [(c["field"], c["gold_was"], c["gold_now"], c["decided_by"]) for c in corrections] == [
        ("claimed_amount", "30.0", "45.0", "")]
    assert set(corrections[0]) == set(GOLD_CORRECTION_COLUMNS)
    assert counts["agrees_with_v10"] == 2  # claim_number and the documented absence equal the gold
    assert counts["dropped_field"] == 2  # subclass and cuad_clauses are never taken from here


def test_records_for_other_text_or_class_are_dropped():
    contract = contract_row()
    rec = _record(contract, "contract", governing_law=_lab("Delaware"))
    other = dict(rec, content_sha256="0" * 64)
    wrong = dict(rec, doc_class="correspondence")
    _fills, _corr, counts = staged.candidates([other, wrong, dict(rec, doc_id="DOC-x")], [contract], "v")
    assert (counts["hash_mismatch"], counts["class_mismatch"], counts["no_document"]) == (1, 1, 1)


def test_derived_fields_and_absence_on_never_absent_fields_are_refused():
    contract, claim = contract_row(), insurance_row()
    records = [
        _record(contract, "contract", cuad_family=_lab("something_else")),  # derived from the subclass
        _record(claim, "insurance_claim", intent=_lab(None, "documented_absence"),  # never_absent
                date_of_loss=_lab(None, "documented_absence")),  # absent_ok: still compared
    ]
    fills, corrections, counts = staged.candidates(records, [contract, claim], "v")
    assert (counts["dropped_field"], counts["absence_not_allowed"]) == (1, 1)
    assert not any(c["field"] in ("cuad_family", "intent") for c in fills + corrections)
    assert counts["agrees_with_v10"] == 1


def _cut(tmp_path, records):
    d = tmp_path / "cut"
    (d / "overlay").mkdir(parents=True)
    body = "".join(json.dumps(r) + "\n" for r in records).encode()
    (d / "overlay" / "contract.jsonl").write_bytes(body)
    raw = json.dumps({"kind": staged.KIND, "version": "9.3.1-rc.3",
                      "files": {"overlay/contract.jsonl": {"sha256": hashlib.sha256(body).hexdigest()}}}).encode()
    (d / "MANIFEST.json").write_bytes(raw)
    return d, hashlib.sha256(raw).hexdigest()


def test_load_requires_the_pinned_bytes(tmp_path):
    d, sha = _cut(tmp_path, [_record(contract_row(), "contract", governing_law=_lab("Delaware"))])
    manifest, records = staged.load(d, manifest_sha256=sha)
    assert manifest["version"] == "9.3.1-rc.3" and len(records) == 1
    with pytest.raises(SystemExit, match="not the pinned"):
        staged.load(d, manifest_sha256="0" * 64)
    (d / "overlay" / "contract.jsonl").write_text("{}\n")
    with pytest.raises(SystemExit, match="not the sha256"):
        staged.load(d, manifest_sha256=sha)


def test_write_keeps_corrections_unsigned(tmp_path):
    contract, claim = contract_row(), insurance_row()
    records = [_record(claim, "insurance_claim", claimed_amount=_lab("45.0", override=True))]
    fills, corrections, _ = staged.candidates(records, [contract, claim], "9.3.1-rc.3")
    staged.write(tmp_path, fills, corrections)
    with (tmp_path / staged.CORRECTION_FILE).open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["decided_by"] for r in rows] == [""]
    assert (tmp_path / staged.FILL_FILE).read_text().startswith('"document_id",')


def test_overlay_lines_split_only_on_newline(tmp_path):
    rec = _record(contract_row(), "contract", governing_law=_lab("Dela\u2028ware"))
    d = tmp_path / "cut"
    (d / "overlay").mkdir(parents=True)
    body = (json.dumps(rec, ensure_ascii=False) + "\n").encode()
    assert "\u2028".encode() in body  # the raw separator, not its escape
    (d / "overlay" / "contract.jsonl").write_bytes(body)
    raw = json.dumps({"kind": staged.KIND, "version": "v",
                      "files": {"overlay/contract.jsonl": {"sha256": hashlib.sha256(body).hexdigest()}}}).encode()
    (d / "MANIFEST.json").write_bytes(raw)
    _, records = staged.load(d, manifest_sha256=hashlib.sha256(raw).hexdigest())
    assert records[0]["labels"]["governing_law"]["value"] == "Dela\u2028ware"


def test_a_record_without_a_full_content_hash_is_refused():
    contract = dict(contract_row(), source_content_sha256=None)
    rec = _record(contract, "contract", governing_law=_lab("Delaware"))
    both_missing = dict(rec, content_sha256=None)
    _f, _c, counts = staged.candidates([both_missing], [dict(contract, content_sha256=None)], "v")
    assert counts["hash_mismatch"] == 1
    _f, _c, counts = staged.candidates([dict(rec, content_sha256="abc")], [contract], "v")
    assert counts["hash_mismatch"] == 1


def test_an_absence_correction_is_accepted_once_initialled(tmp_path):
    from mailroom_eda.labeling import export, operate

    claim = insurance_row()
    rec = _record(claim, "insurance_claim", claimed_amount=_lab(None, "documented_absence"))
    _fills, corrections, _ = staged.candidates([rec], [claim], "v")
    assert [(c["gold_was"], c["gold_now"], c["presence_now"]) for c in corrections] == [
        ("30.0", "", "schema_documented_absence")]
    staged.write(tmp_path, [], corrections)
    rows = export.read_csv(tmp_path / staged.CORRECTION_FILE)
    export.write_csv(tmp_path / operate.GOLD_CORRECTIONS, GOLD_CORRECTION_COLUMNS,
                     [dict(r, decided_by="QA", decided_utc="2026-11-20T00:00:00Z") for r in rows])
    found = operate.gold_corrections(tmp_path)
    (c,) = found.values()
    assert operate.correction_is_absence(c, tmp_path / operate.GOLD_CORRECTIONS)
    fixed, n = operate.corrected_gold([claim], found)
    assert n == 1 and fixed[0]["gt_fields"]["claimed_amount"] == ""
    assert json.loads(fixed[0]["gt_fields"]["gt_presence"])["claimed_amount"] == "schema_documented_absence"


def test_a_list_valued_gold_is_targeted_as_the_build_compares_it():
    from types import SimpleNamespace

    from mailroom_eda import v10_build

    stored_as_text = insurance_row()
    stored_as_list = dict(stored_as_text, gt_fields={**v10_build._gt(stored_as_text),
                                                     "denial_reasons": ["late filing"]})
    for claim in (stored_as_text, stored_as_list):
        rec = _record(claim, "insurance_claim", denial_reasons=_lab(["late filing", "missing form"]))
        _fills, corrections, _ = staged.candidates([rec], [claim], "v")
        (c,) = corrections
        assert c["gold_was"] == str(v10_build._gt(claim)["denial_reasons"]) and c["presence_now"] == "populated"
        v10_build.check_target(claim, "denial_reasons", SimpleNamespace(target=(c["filename"], c["gold_was"])))


def test_a_record_cut_from_an_earlier_release_binds_through_its_prior_hash(tmp_path):
    contract = contract_row()
    old = "a" * 64
    rec = dict(_record(contract, "contract", governing_law=_lab("Delaware")), content_sha256=old)
    _f, _c, counts = staged.candidates([rec], [contract], "v")
    assert counts["hash_mismatch"] == 1
    snap = tmp_path / "ground_truth_hardened.jsonl"
    snap.write_text(json.dumps({"document_id": contract["document_id"], "content_sha256": old}) + "\n")
    fills, _c, counts = staged.candidates([rec], [contract], "v", staged.prior_hashes([snap]))
    assert counts["prior_release_match"] == 1 and [f["field"] for f in fills] == ["governing_law"]
    # a prior hash binds only its own document
    other = dict(rec, doc_id="DOC-elsewhere")
    _f, _c, counts = staged.candidates([other], [contract], "v", staged.prior_hashes([snap]))
    assert counts["no_document"] == 1


def test_formula_leading_values_are_escaped_and_read_back(tmp_path):
    from mailroom_eda.labeling import export

    contract = contract_row()
    rec = _record(contract, "contract", governing_law=_lab("=1+1"))
    fills, corrections, _ = staged.candidates([rec], [contract], "v")
    staged.write(tmp_path, fills, corrections)
    text = (tmp_path / staged.FILL_FILE).read_text()
    assert "\"'=1+1\"" in text
    assert [r["value"] for r in export.read_csv(tmp_path / staged.FILL_FILE)] == ["=1+1"]
