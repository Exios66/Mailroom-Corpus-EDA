"""A claim checklist holds only facts a fixed form prints; anything else stays pending."""
from __future__ import annotations

import json
import re

import pytest

from mailroom_eda.config import DATA_DIR
from mailroom_eda.labeling.registry import vocabulary
from mailroom_eda.labeling.scoring import score_checklist
from mailroom_eda.labeling.verify import DocIndex
from mailroom_eda.v9_4.checklist import RULE, label_checklists
from mailroom_eda.v9_4.core import PENDING, POPULATED, Edits, gt, presence

STAGE = DATA_DIR / "v9_4" / "stage" / "ground_truth_hardened.jsonl"
BAR = "=" * 74
PAID = "COVERAGE DETERMINATION: APPROVED - this claim has been adjudicated and paid."
CARRIER = f"""{BAR}
MEDICARE SUMMARY NOTICE -- PHYSICIAN/SUPPLIER CLAIM (Part B)
Notice ID: 1
{BAR}

ITEMIZED SERVICE LINES (2)
   1. HCPCS 90816   allowed $60.00   paid $30.00   (coins $10.00, ded $0.00)
   2. HCPCS ----   allowed $70.00   paid $0.00   (coins $0.00, ded $0.00)

ADJUDICATION SUMMARY
  Claim total paid by Medicare: $30.00

{PAID}
  Stated outcome (verbatim): approved
"""
INPATIENT = f"""{BAR}
MEDICARE SUMMARY NOTICE -- INPATIENT STAY (Part A)
{BAR}
  Covered days:             2
ADJUDICATION SUMMARY
  Claim total paid by Medicare: $3,000.00
  Beneficiary deductible:       $1,024.00
  Beneficiary coinsurance:      $0.00
  Blood deductible:             $0.00
  Primary payer paid:           $0.00
{PAID}
"""
OUTPATIENT = f"""{BAR}
MEDICARE SUMMARY NOTICE -- OUTPATIENT SERVICES (Part B)
{BAR}
  Claim total paid by Medicare: $200.00
  Part B deductible:            $0.00
  Part B coinsurance:           $70.00
  Primary payer paid:           $0.00
{PAID}
"""
PDE = f"""{BAR}
MEDICARE PRESCRIPTION DRUG BENEFIT -- PHARMACY STATEMENT (Part D)
{BAR}
  Total drug cost:          $10.00
  Patient pay amount:       $0.00
COVERAGE DETERMINATION: APPROVED - this fill was covered under the plan.
"""
LETTER = f"""{BAR}
AUTOMOBILE CLAIMS DECISION LETTER
{BAR}
CLAIM DETAILS
  Date of loss:             2024-06-24
  Date filed:               2024-07-01
  Claimed amount:           $291,322.21
  Repair estimate:          $213,494.61
  Police report filed:      yes
  Prior claims:             5

COVERAGE DETERMINATION: DENIED
  Stated denial reasons:
    - prior claim frequency of 5 exceeds policy terms
    - the loss is not covered under the policy terms
"""


def label(text: str, expected: str = "insurance_claim"):
    row = {"document_id": "DOC-1", "filename": "a.txt", "split": "train", "expected": expected,
           "doc_text": text, "gt_fields": {"gt_presence": "{}"}}
    edits = Edits([row])
    return edits, row, label_checklists(edits)


def items(text: str) -> list[str]:
    return json.loads(gt(label(text)[1])["claim_checklist"])


def test_a_service_line_states_its_deductible_and_its_amounts():
    one = "1. HCPCS 90816 allowed $60.00 paid $30.00 (coins $10.00, ded $0.00)"
    two = "2. HCPCS ---- allowed $70.00 paid $0.00 (coins $0.00, ded $0.00)"
    assert items(CARRIER) == [f"Deductible: {one}", f"Amount Consistency: {one}", f"Deductible: {two}",
                              f"Amount Consistency: {two}", f"Coverage Determination: {PAID}"]


def test_payments_and_coinsurance_are_neither_limits_nor_deductibles_nor_comparable():
    assert items(INPATIENT) == ["Deductible: Beneficiary deductible: $1,024.00",
                                "Deductible: Blood deductible: $0.00", f"Coverage Determination: {PAID}"]
    assert items(OUTPATIENT) == ["Deductible: Part B deductible: $0.00", f"Coverage Determination: {PAID}"]


def test_a_deductible_printed_as_not_available_is_left_out():
    assert items(INPATIENT.replace("$1,024.00", "N/A")) == ["Deductible: Blood deductible: $0.00",
                                                            f"Coverage Determination: {PAID}"]


def test_drug_cost_needs_a_second_amount():
    covered = "Coverage Determination: COVERAGE DETERMINATION: APPROVED - this fill was covered under the plan."
    assert items(PDE) == ["Amount Consistency: Total drug cost: $10.00",
                          "Amount Consistency: Patient pay amount: $0.00", covered]
    assert items(PDE.replace("$0.00", "N/A")) == [covered]


def test_a_decision_letter():
    head = ["Timely Notice: Date filed: 2024-07-01", "Amount Consistency: Claimed amount: $291,322.21",
            "Amount Consistency: Repair estimate: $213,494.61"]
    tail = ["Coverage Determination: COVERAGE DETERMINATION: DENIED",
            "Exclusions Cited: - the loss is not covered under the policy terms"]
    assert items(LETTER) == [*head, "Proof Of Loss: Police report filed: yes", *tail]
    assert items(LETTER.replace("yes", "no")) == [*head, *tail]


def test_every_item_has_the_span_of_its_line():
    edits, row, counts = label(CARRIER)
    spans = edits.evidence["DOC-1", "claim_checklist"]
    assert [re.sub(r"\s+", " ", s["text"]) for s in spans] == [i.split(": ", 1)[1] for i in items(CARRIER)]
    assert all(CARRIER[s["start"]:s["end"]] == s["text"] for s in spans)
    assert presence(row)["claim_checklist"] == POPULATED
    assert edits.provenance["DOC-1", "claim_checklist"] == f"rule:{RULE}"
    assert counts == {"populated": 1, "Deductible": 2, "Amount Consistency": 2, "Coverage Determination": 1}


@pytest.mark.parametrize("text,why", [
    ("FIRST NOTICE OF LOSS\n\nDate of Report: 2026-03-09\nEstimated Damage: $1,250.00\n", "reader"),
    (f"CLAIM RECORD EXTRACT (system)\n{LETTER}", "reader"),
    (INPATIENT + "Lifetime maximum: 90 days\n", "does not have"),
    (INPATIENT.replace("$1,024.00", "see notes"), "does not have"),
    (LETTER.replace("DENIED", "DENIED subject to appeal"), "explicit_claim_outcome_required"),
    (PDE + "  Patient pay amount:       $0.00\n", "duplicate_item"),
    (INPATIENT.replace("1,024", "1" * 300), "earliest_item_evidence_required"),
    (f"{BAR}\nAUTOMOBILE CLAIMS DECISION LETTER\n{BAR}\n  Prior claims:   5\n", "no checklist fact"),
    ("", "reader"),
])
def test_a_claim_off_the_form_stays_pending(text, why):
    edits, row, counts = label(text)
    assert (gt(row)["claim_checklist"], presence(row)["claim_checklist"]) == ("[]", PENDING)
    assert counts == {"pending": 1} and why in edits.changes[0].reason
    assert not edits.evidence


def test_other_classes_are_not_touched():
    edits, row, counts = label(LETTER, expected="correspondence")
    assert not counts and not edits.changes and "claim_checklist" not in gt(row)


@pytest.fixture(scope="module")
def stage():
    if not STAGE.is_file():
        pytest.skip("needs data/v9_4/stage")
    with STAGE.open(encoding="utf-8") as fh:
        edits = Edits(r for line in fh if '"insurance_claim"' in line
                      and (r := json.loads(line))["expected"] == "insurance_claim")
    return edits, label_checklists(edits)


def test_real_stage_counts(stage):
    assert stage[1] == {
        "populated": 750, "pending": 350, "Coverage Determination": 750, "Amount Consistency": 847,
        "Deductible": 686, "Timely Notice": 150, "Proof Of Loss": 81, "Exclusions Cited": 1}


def test_real_stage_labels_pass_the_scorer_and_miss_no_deductible(stage):
    """The deductible and police report lines are counted again from the text, not by the module's rules."""
    edits, _ = stage
    vocab = set(vocabulary("claim_checklist_category"))
    for row in edits.rows:
        fixed = row["source_corpus"] in ("cms_desynpuf", "bdr-ai-org/insurance-motor-claims-decision-v1")
        assert presence(row)["claim_checklist"] == (POPULATED if fixed else PENDING), row["document_id"]
        if not fixed:
            continue
        got, text = json.loads(gt(row)["claim_checklist"]), row["doc_text"]
        assert score_checklist(got, DocIndex.build(text)).passed, row["document_id"]
        cats = [i.split(": ")[0] for i in got]
        assert set(cats) <= vocab
        printed = len(re.findall(r"deductible:[ \t]+\$|, ded \$", text))
        assert cats.count("Deductible") == printed, row["document_id"]
        assert ("Proof Of Loss" in cats) == bool(re.search(r"report filed:\s+yes", text)), row["document_id"]
        assert f"COVERAGE DETERMINATION: {gt(row)['coverage_determination'].upper()}" in "\n".join(got)
