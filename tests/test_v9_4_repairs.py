"""The v9.4 rule repairs: one real-shaped row per rule, then the counts on the real stage."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from mailroom_eda.v9_4 import repairs, signed
from mailroom_eda.v9_4.core import ABSENT, NOT_APPLICABLE, PENDING, POPULATED, Edits, gt, presence
from mailroom_eda.v9_4_revision import STAGE_DIR_DEFAULT, load_jsonl

STAGE = STAGE_DIR_DEFAULT / "ground_truth_hardened.jsonl"
DOJO = next((p for p in (Path(__file__).resolve().parents[2] / "llm-dojo-scoring",
                         Path("/home/user/exios66/llm-dojo-scoring")) if p.is_dir()), None)


def make_row(cls="insurance_claim", subclass="carrier", text="", *, codes=None, source="cms_desynpuf", top=None, **g):
    """A row whose filled fields are ``populated`` unless ``codes`` says otherwise."""
    codes = {**{k: POPULATED for k, v in g.items() if v not in ("", "[]") and not k.startswith("intent_")},
             **(codes or {})}
    return {"document_id": "DOC-1", "filename": "a.txt", "split": "train", "expected": cls,
            "expected_subclass": subclass, "doc_text": text, "source_corpus": source,
            "annotation_method": "synthetic", "annotation_reviewer": "", "annotation_model": "",
            "gt_fields": {**g, "gt_presence": json.dumps(codes)}, **(top or {})}


def repaired(row):
    e = Edits([row])
    return e, repairs.repair_insurance(e)


# --- insurance --------------------------------------------------------------------------------

CARRIER = """ITEMIZED SERVICE LINES (1)
   1. HCPCS 90816   allowed $60.00   paid $30.00   (coins $10.00, ded $0.00)
  Claim total paid by Medicare: {paid}
"""


@pytest.mark.parametrize(("paid", "subject", "keywords"), [
    ("$1,030.00", "Notice for X showing approved claim for service on 2009-07-20 with payment of $1,030.00.",
     ["approved", "$1,030.00 paid"]),
    ("N/A", "Notice for X showing approved claim for service on 2009-07-20.", ["approved"]),
])
def test_carrier_states_the_total_paid_not_the_allowed_amount(paid, subject, keywords):
    row = make_row(text=CARRIER.format(paid=paid), keywords='["approved", "$60.00 paid"]', subject_matter=(
        "Notice for X showing approved claim for service on 2009-07-20 with payment of $60.00."))
    repaired(row)
    assert gt(row)["subject_matter"] == subject
    assert json.loads(gt(row)["keywords"]) == keywords


def test_a_correct_carrier_payment_is_untouched():
    row = make_row(text=CARRIER.format(paid="$30.00"), subject_matter="Notice with payment of $30.00.",
                   keywords='["$30.00 paid"]')
    e, done = repaired(row)
    assert not done and not e.changes


NARRATIVE = "CLAIM RECORD EXTRACT (system)\n  police report image\n\nCLAIM NARRATIVE (source text)\n"


@pytest.mark.parametrize(("told", "listed", "kept", "code"), [
    ("I immediately contacted the authorities.", ["police report", "repair estimate"], [], ABSENT),
    ("The front was damaged, as shown in the image.", ["damage photos", "repair estimate"], ["damage photos"], POPULATED),
    ("I called the fire department.", ["fire report"], [], ABSENT),
    ("I have a police report and an estimate.", ["police report", "repair estimate"],
     ["police report", "repair estimate"], POPULATED),
])
def test_insurbias_lists_only_documents_the_narrative_mentions(told, listed, kept, code):
    row = make_row(subclass="auto", text=NARRATIVE + told, source=repairs.INSURBIAS,
                   supporting_documents=json.dumps(listed))
    e, _ = repaired(row)
    assert json.loads(gt(row)["supporting_documents"]) == kept
    assert presence(row)["supporting_documents"] == code
    if kept == ["damage photos"]:
        assert e.evidence[("DOC-1", "supporting_documents")][0]["text"] == "the image"


PDE = """MEDICARE PRESCRIPTION DRUG BENEFIT -- PHARMACY STATEMENT (Part D)
  Flagged chronic cond.:    Alzheimer's/dementia, diabetes, ischemic heart disease
  Drug product (NDC):       00703051002
  Total drug cost:          $10.00
"""


def test_pde_is_a_pharmacy_statement_with_a_drug_cost():
    row = make_row(subclass="pde", text=PDE, subject_matter=(
        "Medicare Summary Notice for LEE, ANN showing approved claim for service on 2008-10-22 with payment of $10.00."),
        keywords='["Medicare Summary Notice", "Medicare claim", "approved", "LEE, ANN", "$10.00 paid", "2008-10-22"]')
    repaired(row)
    assert gt(row)["subject_matter"] == ("Medicare Part D pharmacy statement for LEE, ANN showing an approved "
                                         "prescription fill on 2008-10-22 with total drug cost of $10.00.")
    assert json.loads(gt(row)["keywords"]) == [
        "PHARMACY STATEMENT", "Part D", "approved", "LEE, ANN", "00703051002", "2008-10-22"]


@pytest.mark.parametrize(("old", "new"), [
    ("A fill for diabetes, ischemic heart disease, and diabetes.", "A fill."),
    ("A fill for Alzheimer's/dementia with a total drug cost of $10.00.", "A fill with a total drug cost of $10.00."),
    ("Approved coverage for ischemic heart disease drug fill on 2009-05-05.", "Approved coverage for a drug fill on 2009-05-05."),
    ("Paid $70, covering diabetes, ischemic heart disease.", "Paid $70."),
    # A stated condition is a fact of the statement; only "for"/"covering" claims a purpose.
    ("Statement for Ann Lee, with diabetes, showing a fill.", "Statement for Ann Lee, with diabetes, showing a fill."),
])
def test_pde_fill_is_not_tied_to_the_flagged_conditions(old, new):
    row = make_row(subclass="pde", text=PDE, subject_matter=old)
    repaired(row)
    assert gt(row)["subject_matter"] == new


def test_property_without_an_estimate_cites_the_invoice_total_and_keeps_the_amount():
    row = make_row(subclass="property", text="Unit Price excl. VAT: $1250.00\n\nTotal incl. VAT: $1500.00\n",
                   subject_matter="Notice of a flood claim with estimated damage of $1,500.00.", claimed_amount="1500.0")
    e, _ = repaired(row)
    assert gt(row)["subject_matter"] == "Notice of a flood claim with an invoice total of $1,500.00."
    assert gt(row)["claimed_amount"] == "1500.00"
    assert e.evidence[("DOC-1", "claimed_amount")][0]["text"] == "1500.00"


def test_property_keeps_a_printed_estimate_and_drops_unprinted_keywords():
    row = make_row(subclass="property", text="Estimated Damage: $850.00\nHousehold fire in the\n outbuilding.",
                   subject_matter="Fire claim with estimated damage of $850.00.",
                   keywords='["Fire in the outbuilding", "Debris removal expenses", "House"]')
    _, done = repaired(row)
    assert "estimated damage of $850.00" in gt(row)["subject_matter"]
    assert json.loads(gt(row)["keywords"]) == ["Fire in the outbuilding"]
    assert done["property_keywords_removed"] == 2 and done["property_keywords"] == 1


def test_outpatient_without_a_service_date_has_an_absent_date():
    row = make_row(subclass="outpatient", text="  Service start date:       N/A\n  Service end date:  N/A\n",
                   date_of_loss="N/A", damages_description=(
        "Outpatient facility services on None; diagnoses (ICD-9): unspecified; services (HCPCS): A4657."))
    repaired(row)
    assert (gt(row)["date_of_loss"], presence(row)["date_of_loss"]) == ("", ABSENT)
    assert gt(row)["damages_description"] == (
        "Outpatient facility services (HCPCS): A4657; service date and diagnoses not reported.")


@pytest.mark.parametrize("stored", ["10431.96677572476", 10431.97, "10431.97"])
def test_an_amount_is_the_printed_two_decimal_string(stored):
    text = "  Repair estimate:  $10,431.97\n  Claimed amount:           $10,431.97\n"
    row = make_row(subclass="auto", source="bdr", text=text, claimed_amount=stored)
    e, done = repaired(row)
    assert gt(row)["claimed_amount"] == "10431.97"
    if done:
        assert e.evidence[("DOC-1", "claimed_amount")][0]["start"] == text.rindex("10,431.97")


def test_an_amount_the_text_does_not_print_is_reported_not_changed():
    row = make_row(subclass="auto", source="bdr", text="Claimed amount: $99.00", claimed_amount="98.98")
    e, done = repaired(row)
    assert done == {"claimed_amount_not_printed": 1} and not e.changes


def test_a_subject_cut_at_the_cap_ends_at_its_last_whole_clause():
    whole = "Statement, paid $12,000, " + "x" * 200
    cut = (whole + ", and coverage determination approved")[:repairs.SUBJECT_CAP] + "."
    assert len(cut) == 241
    row, short = make_row(text=CARRIER, subject_matter=cut), make_row(text=CARRIER, subject_matter="Short, whole.")
    repaired(row)
    assert gt(row)["subject_matter"] == whole + "."
    assert not repaired(short)[1]


def test_a_signed_or_proposed_cell_is_never_repaired():
    for basis in ("signed", "preview"):
        row = make_row(text=CARRIER.format(paid="$30.00"), subject_matter="x")
        e = Edits([row])
        e.set(row, "subject_matter", "Notice with payment of $60.00.", rule="r", reason="", basis=basis, signer="JJB")
        assert not repairs.repair_insurance(e)
        assert gt(row)["subject_matter"] == "Notice with payment of $60.00."


# --- corporate --------------------------------------------------------------------------------

def corporate(subclass="board_resolution", entity="Acme Corp", **g):
    fields = {"entity_name": entity, "record_type": "other", "intent": "corporate_action_approval",
              "intent_source": "heuristic", "subject_matter": f"Board resolution of {entity}.",
              "keywords": json.dumps(["Board resolution", "8-K/A", entity]), **g}
    return make_row("corporate_record", subclass, f"{entity} resolves.", codes={"filing_number": NOT_APPLICABLE}, **fields)


def rederive(row, basis="rule"):
    e = Edits([row])
    repairs.rederive_corporate(e, row, basis=basis, signer="", reason="t")
    return e


def test_derived_cells_follow_a_new_subclass():
    row = corporate("charter_amendment")
    e = rederive(row, "preview")
    g = gt(row)
    assert (g["record_type"], g["intent"], g["intent_source"]) == (
        "articles_of_incorporation", "entity_formation", "heuristic")
    assert g["subject_matter"] == "Charter amendment of Acme Corp."
    assert json.loads(g["keywords"]) == ["Charter amendment", "Acme Corp"]
    assert presence(row)["filing_number"] == PENDING, "a charter is filed, so the field is now unlabelled"
    assert {c.basis for c in e.changes} == {"preview"}
    row["expected_subclass"] = "subsidiary_list"
    rederive(row)
    assert {presence(row)[f] for f in ("filing_number", "signatories", "jurisdiction")} == {NOT_APPLICABLE}


def test_an_absent_entity_name_leaves_the_generated_text():
    row = corporate()
    gt(row)["entity_name"] = ""
    rederive(row)
    assert gt(row)["subject_matter"] == "Board resolution."
    assert json.loads(gt(row)["keywords"]) == ["Board resolution"]
    gt(row)["entity_name"] = "Beta Inc."
    rederive(row)
    assert gt(row)["subject_matter"] == "Board resolution of Beta Inc."


def test_a_signed_intent_and_prose_are_kept():
    prose = "Organizational minutes of the initial board of directors of Incumaker, Inc."
    row = corporate("bylaws", intent_source="manual", subject_matter=prose, keywords='["minutes", "bylaws"]')
    rederive(row)
    assert gt(row)["intent"] == "corporate_action_approval"
    assert gt(row)["subject_matter"] == prose and gt(row)["keywords"] == '["minutes", "bylaws"]'
    assert gt(row)["record_type"] == "bylaws"
    with pytest.raises(ValueError, match="unknown corporate subclass"):
        rederive(corporate("minutes"))


# --- refused labels and provenance ------------------------------------------------------------

def email(**g):
    return make_row("correspondence", "email", "hi", intent="update", **g)


REFUSAL_CASES = [
    (email(intent_source="heuristic"), ["intent"]),
    (email(intent_source="manual"), []),
    (email(subject_matter="Correspondence concerning general_business: Lunch"), ["subject_matter"]),
    (email(subject_matter="Email re scheduling."), ["subject_matter"]),
    (email(subject_matter="Notes on hr_personnel files"), ["subject_matter"]),
    (email(subject_matter="Correspondence concerning the swap."), []),
    (email(subject_matter="N/A"), []),
    *[(email(keywords=json.dumps(["Stone Energy", k])), ["keywords"]) for k in (
        "energy_market", "Legal Contracts", "2001-12-19T18:47:23+00:00", "05/14/2001 09:32", "20010514093200",
        "allen-p/_sent_mail/3.", "_americas", "x\\Inbox\\y")],
    *[(email(keywords=json.dumps([k])), []) for k in (
        "email", "inbox", "allen-p", "2001-05-14", "9:32 am", "FERC/ISO", "a@b.com", "press release")],
    (make_row("corporate_record", "bylaws", subject_matter="bylaws of X (CIK 1) (SEC EDGAR exhibit)."), ["subject_matter"]),
    (make_row("corporate_record", "bylaws", keywords='["Bylaws", "EX-3.2"]'), ["keywords"]),
    (make_row("corporate_record", "bylaws", keywords='["X (CIK 0001)"]'), ["keywords"]),
    (make_row("corporate_record", "bylaws", keywords='["general_business"]'), []),
    (make_row(subject_matter="Correspondence concerning general_business."), []),
]


@pytest.mark.parametrize(("row", "refused"), REFUSAL_CASES)
def test_refused_fields(row, refused):
    assert repairs.refused_fields(row) == refused


@pytest.fixture(scope="module")
def upstream():
    """The scorer's own ``stale_hub_labels``, from the clone."""
    if DOJO is None:
        pytest.skip("llm-dojo-scoring checkout not present")
    sys.path.insert(0, str(DOJO))
    try:
        from llm_dojo_scoring.schemas.label_policy import stale_hub_labels
    except ImportError as exc:
        pytest.skip(f"llm-dojo-scoring not importable: {exc}")
    finally:
        sys.path.remove(str(DOJO))
    return lambda row: sorted(stale_hub_labels(row["expected"], gt(row)))


def test_refusal_rule_equals_the_scorers(upstream):
    for row, _ in REFUSAL_CASES:
        assert sorted(repairs.refused_fields(row)) == upstream(row), gt(row)


def test_refused_cells_become_pending_and_templates_are_cleared():
    row = email(intent_source="heuristic", subject_matter="Correspondence concerning scheduling.",
                keywords='["scheduling", "email"]')
    assert repairs.recode_refused(Edits([row])) == {
        "correspondence:intent": 1, "correspondence:subject_matter": 1, "correspondence:keywords": 1}
    g = gt(row)
    assert (g["intent"], g["subject_matter"], g["keywords"]) == ("update", "", "[]")
    assert {presence(row)[f] for f in ("intent", "subject_matter", "keywords")} == {PENDING}
    assert not repairs.recode_refused(Edits([row])), "a second run changes nothing"


def test_contract_fields_that_do_not_exist_are_cleared():
    fields = {"intent": "material_agreement", "subject_matter": "ip agreement", "keywords": '["EX-10.1"]'}
    row = make_row("contract", "IP", codes=dict.fromkeys(fields, NOT_APPLICABLE), intent_source="heuristic",
                   intent_status="auto_labeled", intent_confidence="0.9", **fields)
    assert sum(repairs.recode_refused(Edits([row])).values()) == 3
    assert not any(gt(row)[k] for k in (*fields, "intent_source", "intent_status", "intent_confidence"))
    assert {presence(row)[f] for f in fields} == {NOT_APPLICABLE}


def test_provenance_names_what_made_the_label():
    template = make_row(top={"annotation_reviewer": "human"})
    joined = {**email(intent_source="aeslc_join"), "document_id": "DOC-2", "annotation_method": "verified_join"}
    human = {**email(intent_source="manual"), "document_id": "DOC-3", "annotation_method": "human_annotated",
             "annotation_reviewer": "human"}
    assert repairs.fix_provenance(Edits([template, joined, human])) == {"reviewer_cleared": 1, "aeslc_model_named": 1}
    assert (template["annotation_reviewer"], human["annotation_reviewer"]) == ("", "human")
    assert joined["annotation_model"] == repairs.AESLC_INTENT_MODEL


# --- the real stage ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def stage():
    if not STAGE.is_file():
        pytest.skip("data/v9_4/stage not built")
    return load_jsonl(STAGE)


def test_refused_cells_before_any_fix(stage, upstream):
    """2,507 populated cells on 1,498 rows, and the port agrees with the scorer on every row."""
    cells, rows = 0, 0
    for row in stage:
        fields, codes = repairs.refused_fields(row), presence(row)
        assert sorted(fields) == upstream(row), row["document_id"]
        n = sum(codes[f] == POPULATED for f in fields)
        cells, rows = cells + n, rows + bool(n)
    assert (cells, rows) == (2507, 1498)


def test_counts_on_the_real_stage(stage):
    e = Edits(copy.deepcopy(stage))
    signed.apply_corrections(e)
    assert repairs.repair_insurance(e) == {
        "insurbias_documents": 144, "carrier_paid_subject": 53, "carrier_paid_keyword": 53,
        "pde_form": 58, "pde_form_keywords": 58, "pde_condition_link": 6,
        "property_invoice_total": 8, "property_keywords": 25, "property_keywords_removed": 26,  # 4 "House", printed only in "Household"
        "outpatient_date_of_loss": 3, "outpatient_damages": 3,
        "subject_cut": 10,  # 8 claims and 2 corporate records
        "claimed_amount_format": 650,  # every kept amount; 0 are missing from the text
    }
    assert repairs.recode_refused(e) == {
        "corporate_record:intent": 444, "insurance_claim:intent": 150, "correspondence:intent": 104,
        "correspondence:subject_matter": 904, "correspondence:keywords": 904,
        "contract:intent": 89, "contract:subject_matter": 89, "contract:keywords": 89}
    assert repairs.fix_provenance(e) == {"reviewer_cleared": 950, "aeslc_model_named": 162}
    for row in e.rows:
        g, codes = gt(row), presence(row)
        assert not any(codes[f] == POPULATED for f in repairs.refused_fields(row)), row["document_id"]
        if row["expected"] == "insurance_claim" and g["claimed_amount"]:
            printed = e.evidence[(row["document_id"], "claimed_amount")][0]["text"]
            assert g["claimed_amount"] == printed.replace(",", ""), row["document_id"]
    assert not repairs.repair_insurance(e) and not repairs.recode_refused(e), "a second run changes nothing"
