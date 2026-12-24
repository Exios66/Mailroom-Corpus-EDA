"""Proposed gold corrections (``labeling.gold_fixes``) and corrections to absence."""

from __future__ import annotations

import json
import sys

import pytest
from test_v10_build import insurance_row, make_row
from test_v10_pipeline import (
    A,
    H,
    _calibration,
    _gates,
    _relabel_approval,
    _relabel_root,
    _rows,
    _stage,
)

from mailroom_eda import v10_build as v10
from mailroom_eda import v10_conformance as conf
from mailroom_eda.labeling import export, gold_fixes, ingest, operate
from mailroom_eda.labeling.registry import fields_registry

CARRIER = """MEDICARE SUMMARY NOTICE -- PHYSICIAN/SUPPLIER CLAIM (Part B)
Insurer:                  CMS Medicare

SERVICE DETAILS
  Service start date:       2009-07-18
  Service end date:         2009-07-20

ITEMIZED SERVICE LINES (1)
   1. HCPCS 90816   allowed $60.00   paid $30.00   (coins $10.00, ded $0.00)

ADJUDICATION SUMMARY
  Claim total paid by Medicare: $30.00
"""

PDE = """MEDICARE PRESCRIPTION DRUG BENEFIT -- PHARMACY STATEMENT (Part D)
PRESCRIPTION DETAILS
  Date of service:          2009-07-11
COST SHARE
  Total drug cost:          $12.50
"""


def _ins(filename, sub, text, **gt):
    return {"document_id": f"DOC-{filename}", "filename": filename, "expected": "insurance_claim",
            "expected_subclass": sub, "doc_text": text, "gt_fields": gt}


def _corp(text, gold, filename="k.htm"):
    return {"document_id": f"DOC-{filename}", "filename": filename, "expected": "corporate_record",
            "expected_subclass": "bylaws", "doc_text": text,
            "gt_fields": {"entity_name": gold, "record_type": "bylaws"}}


# ------------------------------------------------------------------ insurance


def test_cms_date_filed_becomes_absent_and_records_the_date_it_copied():
    p = gold_fixes.date_filed_fix(_ins("c1", "carrier", CARRIER, date_filed="2009-07-20"))
    assert (p.gold_was, p.gold_now, p.presence_now) == ("2009-07-20", "", "schema_documented_absence")
    assert "'Service end date: 2009-07-20'" in p.reason and "no filing" in p.reason
    p = gold_fixes.date_filed_fix(_ins("p1", "pde", PDE, date_filed="2009-07-11"))
    assert "'Date of service: 2009-07-11'" in p.reason


def test_date_filed_outside_cms_or_already_empty_is_left_alone():
    auto = _ins("a1", "auto", "  Date filed:               2024-10-20\n", date_filed="2024-10-20")
    assert gold_fixes.date_filed_fix(auto) is None
    assert gold_fixes.date_filed_fix(_ins("c1", "carrier", CARRIER, date_filed="")) is None


def test_paid_total_is_not_a_claimed_amount_but_a_drug_cost_is():
    p = gold_fixes.claimed_amount_fix(_ins("c1", "carrier", CARRIER, claimed_amount="30.0"))
    assert (p.gold_now, p.presence_now) == ("", "schema_documented_absence")
    assert "is the printed 'Claim total paid by Medicare: $30.00'" in p.reason
    assert gold_fixes.claimed_amount_fix(_ins("p1", "pde", PDE, claimed_amount="12.5")) is None
    na = _ins("c2", "inpatient", "  Claim total paid by Medicare: N/A\n", claimed_amount="0.0")
    assert "is not the printed paid total ('N/A')" in gold_fixes.claimed_amount_fix(na).reason


def test_insurance_claimed_amount_may_be_absent():
    spec = fields_registry()["classes"]["insurance_claim"]["fields"]["claimed_amount"]
    assert spec["absence"] == "absent_ok"


PART_D = """MEDICARE PRESCRIPTION DRUG BENEFIT -- PHARMACY STATEMENT (Part D)
Insurer:                  CMS Medicare Part D
  Date of service:          2009-07-11
"""

PROPERTY = """FIRST NOTICE OF LOSS

Claim Reference: 261873769

Product: SynthCountryA01 Property Building Insurance

Intake Channel: Online (www.synth-ic-insurance.vlt)
"""


def test_insurer_is_copied_as_printed():
    p = gold_fixes.insurer_fix(_ins("p1", "pde", PART_D, insurer="CMS Medicare"))
    assert (p.field, p.gold_was, p.gold_now, p.presence_now) == (
        "insurer", "CMS Medicare", "CMS Medicare Part D", "populated")
    assert gold_fixes.insurer_fix(_ins("c1", "carrier", CARRIER, insurer="CMS Medicare")) is None
    auto = _ins("a1", "auto", "Insurance company: B\n", insurer="B")
    assert gold_fixes.insurer_fix(auto) is None


def test_a_product_name_is_not_an_insurer():
    gold = "SynthCountryA01 Property Building Insurance"
    p = gold_fixes.insurer_fix(_ins("h1", "property", PROPERTY, insurer=gold))
    assert (p.gold_was, p.gold_now, p.presence_now) == (gold, "", "schema_documented_absence")
    assert f"'Product: {gold}'" in p.reason
    # a gold that is not the printed product is not this fault
    assert gold_fixes.insurer_fix(_ins("h2", "property", PROPERTY, insurer="Synth Mutual")) is None


def test_insurance_insurer_may_be_absent():
    spec = fields_registry()["classes"]["insurance_claim"]["fields"]["insurer"]
    assert spec["absence"] == "absent_ok"


def test_a_ruling_applies_only_while_the_gold_holds_the_ruled_value():
    doc, field, was, now, _ = gold_fixes.RULINGS[0]
    row = {"document_id": doc, "filename": "gay-r/all_documents/17.", "expected": "correspondence",
           "gt_fields": {field: was}}
    (p,) = gold_fixes.ruling_fix(row)
    assert (p.field, p.gold_was, p.gold_now, p.presence_now) == (field, was, now, "populated")
    assert gold_fixes.ruling_fix({**row, "gt_fields": {field: now}}) == []
    assert gold_fixes.ruling_fix({**row, "document_id": "DOC-other"}) == []


# ------------------------------------------------------------------ corporate entity_name


@pytest.mark.parametrize("text, gold, now", [
    ("Verint Systems Inc., a Delaware corporation (the \u201cCompany\u201d), hereby", "VERINT SYSTEMS INC",
     "Verint Systems Inc."),
    ("BROOQLY INC.\n\nBrooQly Inc. (the \u201cCorporation\u201d) certifies", "BrooQLy Inc.", "BrooQly Inc."),
    ("**INVEA THERAPEUTICS, Inc.**\n\nInvea Therapeutics, Inc. (the \u201c**Corporation**\u201d),",
     "Invea Therapeutics, Inc", "Invea Therapeutics, Inc."),
    ("The name of the corporation is MetLife Insurance Company of Connecticut.",
     "MetLife Insurance CO of Connecticut", "MetLife Insurance Company of Connecticut"),
])
def test_entity_name_is_corrected_to_the_printed_form(text, gold, now):
    p, item = gold_fixes.entity_name_check(_corp(text, gold))
    assert item is None and (p.gold_was, p.gold_now, p.presence_now) == (gold, now, "populated")


@pytest.mark.parametrize("text, gold", [
    ("BYLAWS OF Acme, Inc.\nAcme, Inc. adopts these bylaws.", "Acme, Inc."),
    ("Walker& Dunlop,Inc. hereby certifies", "Walker & Dunlop, Inc."),  # spacing only
])
def test_entity_name_printed_as_the_gold_has_it_is_kept(text, gold):
    assert gold_fixes.entity_name_check(_corp(text, gold)) == (None, None)


def test_a_successor_is_not_the_defined_party():
    text = ("is by and among Great Western Bancorporation, Inc., an Iowa corporation (the\u201cCompany\u201d), "
            "Great Western Bancorp, Inc., a Delaware corporation (the \u201cSuccessor Company\u201d)")
    p, item = gold_fixes.entity_name_check(_corp(text, "Great Western Bancorp, Inc."))
    assert p is None and item["why"].startswith("the document defines a different party")
    assert item["defined_parties"] == "Great Western Bancorporation, Inc." and item["decided_by"] == ""


def test_a_name_picked_from_a_long_list_needs_a_person():
    names = [f"Alpha{n} Holdings Inc." for n in range(20)]
    p, item = gold_fixes.entity_name_check(_corp("Registrants: " + "; ".join(names), "Alpha7 Holdings Inc."))
    assert p is None and "nothing singles this one out" in item["why"]


def test_unprinted_or_other_legal_form_needs_a_person():
    _, item = gold_fixes.entity_name_check(_corp("BYLAWS OF Beta Corp.", "GAMMA INC"))
    assert "not printed" in item["why"]
    _, item = gold_fixes.entity_name_check(_corp("Corsair Components Limited hereby", "Corsair Components, Inc."))
    assert "different or no legal suffix" in item["why"]


def test_defined_party_stops_at_a_comma_before_a_new_name():
    text = "under Sections 78.195 of the Nevada Revised Statutes, BrooQly Inc. (the \u201cCorporation\u201d)"
    assert gold_fixes.defined_parties(text) == ["BrooQly Inc."]


@pytest.mark.parametrize("text, printed", [
    ("Acme Bancorp, Inc., a Delaware corporation", "Acme Bancorp, Inc."),  # not the article
    ("Acme Bancorp, Inc. A meeting was held", "Acme Bancorp, Inc."),  # not the next sentence
    ("Acme Bancorp, L.L.C. hereby", "Acme Bancorp, L.L.C."),
])
def test_suffix_extension_takes_only_the_legal_suffix(text, printed):
    assert gold_fixes.occurrences(text, ("acme", "bancorp")) == [(0, printed)]


# ------------------------------------------------------------------ files: propose, adopt


def test_propose_writes_unsigned_proposals_and_adopt_signs_them(tmp_path):
    rows = [_ins("c1", "carrier", CARRIER, date_filed="2009-07-20", claimed_amount="30.0"),
            _corp("Verint Systems Inc. (the \u201cCompany\u201d)", "VERINT SYSTEMS INC")]
    fixes, review = gold_fixes.propose(rows)
    s = gold_fixes.write(tmp_path, fixes, review, "stage")
    assert s["by_field"] == {"claimed_amount": 1, "date_filed": 1, "entity_name": 1} and s["absences"] == 2
    proposed = export.read_csv(tmp_path / "v10_gold_corrections.csv")
    assert all(r["decided_by"] == "" for r in proposed)
    root = tmp_path / "labels"
    root.mkdir()
    with pytest.raises(SystemExit, match="initials"):
        gold_fixes.adopt(tmp_path / "v10_gold_corrections.csv", root, "", new_file=True)
    with pytest.raises(SystemExit, match="Restore the labels root"):
        gold_fixes.adopt(tmp_path / "v10_gold_corrections.csv", root, "JJB")
    old = {"document_id": "D0", "filename": "e0", "field": "intent", "gold_was": "notice", "gold_now": "request",
           "reason": "accepted earlier", "decided_by": "JJB", "decided_utc": "t"}  # a file without presence_now
    export.write_csv(root / operate.GOLD_CORRECTIONS, [c for c in operate.GOLD_CORRECTION_COLUMNS
                                                       if c != "presence_now"], [old])
    assert gold_fixes.adopt(tmp_path / "v10_gold_corrections.csv", root, "JJB", ["date_filed"]) == 1
    assert gold_fixes.adopt(tmp_path / "v10_gold_corrections.csv", root, "JJB") == 2  # the rest only
    got = operate.gold_corrections(root)
    assert {k[1] for k in got} == {"intent", "date_filed", "claimed_amount", "entity_name"}
    assert got[("e0", "intent")]["reason"] == "accepted earlier"  # earlier corrections are kept
    assert {c["decided_by"] for c in got.values()} == {"JJB"}


# ------------------------------------------------------------------ corrections to absence


def _root_with(tmp_path, corrections):
    """A labels root whose ``gold-corrections.csv`` has the current columns."""
    root = _relabel_root(tmp_path, [])
    export.write_csv(root / operate.GOLD_CORRECTIONS, operate.GOLD_CORRECTION_COLUMNS, corrections)
    return root


def _fix(**kw):
    return {"document_id": "D", "filename": "a/1.", "field": "claimed_amount", "gold_was": "30.0",
            "gold_now": "", "presence_now": "schema_documented_absence", "reason": "r",
            "decided_by": "JJB", "decided_utc": "t"} | kw


def test_corrected_gold_clears_an_absent_field_and_its_presence(tmp_path):
    row = {"filename": "a/1.", "gt_fields": {"claimed_amount": "30.0",
                                             "gt_presence": json.dumps({"claimed_amount": "populated"})}}
    export.write_csv(tmp_path / operate.GOLD_CORRECTIONS, operate.GOLD_CORRECTION_COLUMNS, [_fix()])
    fixed, n = operate.corrected_gold([row], operate.gold_corrections(tmp_path))
    gt = fixed[0]["gt_fields"]
    assert n == 1 and gt["claimed_amount"] == ""
    assert json.loads(gt["gt_presence"]) == {"claimed_amount": "schema_documented_absence"}


@pytest.mark.parametrize("bad, why", [
    ({"gold_now": "5.0"}, "gold_now stays empty"),
    ({"presence_now": ""}, "gold_now"),
    ({"presence_now": "pending_annotation"}, "presence_now"),
    ({"decided_by": ""}, "decided_by"),
])
def test_malformed_absence_corrections_are_refused(tmp_path, bad, why):
    export.write_csv(tmp_path / operate.GOLD_CORRECTIONS, operate.GOLD_CORRECTION_COLUMNS, [_fix(**bad)])
    with pytest.raises(SystemExit, match=why):
        operate.gold_corrections(tmp_path)


def test_ingest_reads_an_absence_correction(tmp_path, monkeypatch):
    monkeypatch.setattr(operate, "load_second_opinions", lambda name: [_calibration([H], 5)])
    root = _root_with(tmp_path, [{"document_id": "I1", "filename": "i", "field": "claimed_amount",
                                         "gold_was": "30.0", "gold_now": "",
                                         "presence_now": "schema_documented_absence", "decided_by": "JJB"}])
    got = ingest.ingest("v10", root, [_calibration([A], 3), _relabel_approval()])
    lab = got.labels["I1"]["claimed_amount"]
    assert (lab.value, lab.presence, lab.override) == (None, "schema_documented_absence", True)
    assert lab.provenance == "override:gold_correction:JJB" and lab.target == ("i", "30.0")


def test_build_writes_an_absence_correction_to_both_gt_configs(tmp_path, monkeypatch):
    rows = _rows()
    target = next(r for r in rows if r["filename"] == "i1.txt")
    monkeypatch.setattr(sys.modules["test_v10_pipeline"], "_rows", lambda: rows)
    src = tmp_path / "v9_4"
    _stage(src)
    root = _root_with(tmp_path, [{"document_id": target["document_id"], "filename": "i1.txt",
                                         "field": "claimed_amount", "gold_was": "30.0", "gold_now": "",
                                         "presence_now": "schema_documented_absence", "decided_by": "JJB"}])
    approvals = [_calibration([A], 3), _relabel_approval()]
    monkeypatch.setattr(operate, "load_approvals", lambda name: approvals)
    monkeypatch.setattr(operate, "load_second_opinions", lambda name: [_calibration([H], 5)])
    out = tmp_path / "out"
    v10.build(src, out, labels_root=root)
    st = conf.Stage(out, src)
    ins = {r["document_id"]: r for r in st.rows("gt_insurance_claim")}[target["document_id"]]
    assert ins["claimed_amount"] is None and ins["presence"]["claimed_amount"] == "schema_documented_absence"
    assert ins["provenance"]["claimed_amount"] == "override:gold_correction:JJB"
    legacy = {r["document_id"]: r for r in st.rows("ground_truth")}[target["document_id"]]
    gt = legacy["gt_fields"] if isinstance(legacy["gt_fields"], dict) else json.loads(legacy["gt_fields"])
    assert gt["claimed_amount"] == ""
    assert json.loads(gt["gt_presence"])["claimed_amount"] == "schema_documented_absence"
    g6 = _gates(out, src, [6])[6]
    assert g6["passed"], g6["detail"]


def test_fixture_rows_still_build_without_corrections():
    """The helpers this module borrows are the pipeline's own fixtures."""
    assert insurance_row()["filename"] == "i1.txt" and make_row is not None
