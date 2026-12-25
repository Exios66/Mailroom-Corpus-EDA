"""The v9.4 rule repairs: one real-shaped row per rule, then the counts on the real stage."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

from mailroom_eda.v9_4 import conformance, repairs, signed
from mailroom_eda.v9_4.core import ABSENT, NOT_APPLICABLE, PENDING, POPULATED, Edits, as_cell, gt, presence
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


NARRATIVE = """CLAIM RECORD EXTRACT (system)
  Policy number:        POL-7
  Insurance company:    BQ
  Insured party:        PEREZ, PATRICIA
  Claim amount:         $3,418.00
  Date of loss (recorded):      2024-12-06
  Attached:             police report image

CLAIM NARRATIVE (source text)
"""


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


def test_insurbias_describes_the_whole_loss_and_names_the_insured_as_claimant():
    told = "I was driving when the accident occurred.\nA deer appeared, and my car hit a tree."
    row = make_row(subclass="auto", text=NARRATIVE + told + "\n\n", source=repairs.INSURBIAS,
                   damages_description="I was driving when the accident occurred.",
                   subject_matter="Insurance claim narrative (auto) for BQ in the amount of $3,418.00.")
    e, _ = repaired(row)
    assert gt(row)["damages_description"] == told.replace("\n", " ")
    assert e.evidence[("DOC-1", "damages_description")][0]["text"] == told
    assert gt(row)["subject_matter"] == ("Auto insurance claim narrative by PEREZ, PATRICIA under policy POL-7 with "
                                         "insurer BQ, for a loss on 2024-12-06, with a claim amount of $3,418.00.")
    assert not repairs.repair_insurance(e), "a second run changes nothing"


def test_a_form_without_an_expected_line_is_an_error_not_a_hole():
    text = NARRATIVE.replace("POL-7", "") + "A tree fell."
    with pytest.raises(ValueError, match="no Policy number line"):
        repaired(make_row(subclass="auto", text=text, source=repairs.INSURBIAS))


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


OUTPATIENT = """  Insured party:            SMITH, MICHAEL
  Flagged chronic cond.:    Alzheimer's/dementia, congestive heart failure, diabetes
  Service start date:       {start}
  Service end date:         {end}
  Facility provider number: 3600RB
  Treating NPIs:            {npis}
  Diagnoses (ICD-9):        {codes}
  Services (HCPCS):         {services}
COVERAGE DETERMINATION: APPROVED - paid.
"""


def outpatient(start="2008-10-21", end="2008-11-10", npis="1, 2, 3", codes="V5867", services="80061, 80061", **g):
    text = OUTPATIENT.format(start=start, end=end, npis=npis, codes=codes, services=services)
    return make_row(subclass="outpatient", text=text, **g)


def test_outpatient_without_a_service_date_has_an_absent_date():
    row = outpatient("N/A", "N/A", codes="not reported", services="A4657", date_of_loss="N/A", damages_description=(
        "Outpatient facility services on None; diagnoses (ICD-9): unspecified; services (HCPCS): A4657."))
    repaired(row)
    assert (gt(row)["date_of_loss"], presence(row)["date_of_loss"]) == ("", ABSENT)
    assert gt(row)["damages_description"] == ("Outpatient facility services, service dates not reported; "
                                              "diagnoses (ICD-9): not reported; services (HCPCS): A4657.")


def test_outpatient_lists_every_printed_day_code_and_provider():
    row = outpatient(codes="1, 2, 3, 4, 5, 6", damages_description="Outpatient facility services on 2008-10-21; ...",
                     subject_matter="Notice showing approved claim for service on 2008-10-21 with payment of $0.00.")
    e, done = repaired(row)
    assert gt(row)["damages_description"] == ("Outpatient facility services from 2008-10-21 to 2008-11-10; diagnoses "
                                              "(ICD-9): 1, 2, 3, 4, 5, 6; services (HCPCS): 80061, 80061.")
    assert json.loads(gt(row)["supporting_documents"]) == [
        "facility provider 3600RB", "provider NPI 1", "provider NPI 2", "provider NPI 3", "HCPCS detail (2 codes)"]
    assert "for service from 2008-10-21 to 2008-11-10 with payment" in gt(row)["subject_matter"]
    assert done["service_days"] == 1
    assert not repairs.repair_insurance(e), "a second run changes nothing"


def test_one_day_and_missing_values_read_as_printed():
    row = outpatient(end="2008-10-21", npis="not reported", services="none reported",
                     subject_matter="Notice showing approved claim for service on 2008-10-21 with payment of $0.00.")
    _, done = repaired(row)
    assert gt(row)["damages_description"] == ("Outpatient facility services on 2008-10-21; diagnoses (ICD-9): V5867; "
                                              "services (HCPCS): none reported.")
    assert json.loads(gt(row)["supporting_documents"]) == ["facility provider 3600RB"]
    assert not done["service_days"]


INPATIENT = """  Claim period start:       {start}
  Claim period end:         2009-11-24
  Admission date:           2009-10-27
  Discharge date:           2009-11-24
  Covered days:             {days}
  Facility provider number: 3100PS
  Attending/treating NPIs:  7402142447
  MS-DRG:                   OTH
  Principal & secondary:    53190, 33829, 2767, 29689, 25000, 58881
"""


@pytest.mark.parametrize(("start", "days", "stay"), [
    ("2009-10-27", "28", " (28 covered days)"),
    ("2009-10-27", "1", " (1 covered day)"),
    ("2009-11-14", "10", ", claim period from 2009-11-14 to 2009-11-24 (10 covered days)"),
])
def test_inpatient_lists_every_code_under_the_printed_heading(start, days, stay):
    codes = "53190, 33829, 2767, 29689, 25000, 58881"
    row = make_row(subclass="inpatient", text=INPATIENT.format(start=start, days=days), damages_description=(
        "Inpatient hospital stay ... Principal diagnoses (ICD-9): 53190, 33829, 2767, 29689, 25000."))
    e, _ = repaired(row)
    assert gt(row)["damages_description"] == (f"Inpatient hospital stay from 2009-10-27 to 2009-11-24{stay}, MS-DRG "
                                              f"OTH. Principal and secondary diagnoses (ICD-9): {codes}.")
    assert e.evidence[("DOC-1", "damages_description")][-1]["text"] == codes


@pytest.mark.parametrize(("old", "new"), [
    ("Notice, with diagnoses including Alzheimer's and diabetes.",
     "Notice, with flagged chronic conditions including Alzheimer's and diabetes."),
    ("Notice, diagnoses including congestive heart failure, diabetes, and paid $1.",
     "Notice, flagged chronic conditions including congestive heart failure, diabetes, and paid $1."),
    # Not a flagged condition: a reader has to judge where the name came from.
    ("Notice, with diagnoses including sleep apnea.", "Notice, with diagnoses including sleep apnea."),
    ("Notice with diagnoses V5867.", "Notice with diagnoses V5867."),
])
def test_a_flagged_condition_is_not_a_diagnosis_of_the_claim(old, new):
    row = outpatient(subject_matter=old)
    repaired(row)
    assert gt(row)["subject_matter"] == new


def test_name_order_and_determination_follow_the_form():
    row = outpatient(subject_matter="Notice for beneficiary Smith Michael.",
                     keywords='["Smith Michael", "covered determination approved"]')
    repaired(row)
    assert gt(row)["subject_matter"] == "Notice for beneficiary Michael Smith."
    assert json.loads(gt(row)["keywords"]) == ["Michael Smith", "coverage determination approved"]
    printed_order = outpatient(subject_matter="Notice for Michael Smith.", keywords='["Smith Michael"]')
    repaired(printed_order)
    assert gt(printed_order)["keywords"] == '["Smith Michael"]', "the printed order without its comma is no error"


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


@pytest.mark.parametrize("origin", ["signed:JJB", "preview:label_proposal", "kept:JJB"])
def test_a_decided_cell_is_never_repaired(origin):
    old = "Notice with payment of $60.00."
    row = make_row(text=CARRIER.format(paid="$30.00"), subject_matter=old)
    e = Edits([row])
    e.provenance[("DOC-1", "subject_matter")] = origin
    assert not repairs.repair_insurance(e)
    assert gt(row)["subject_matter"] == old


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


def test_prose_rows_keep_only_printed_keywords():
    prose = "Bylaws of Acme Corp governing meetings."
    row = corporate("bylaws", subject_matter=prose,
                    keywords='["Acme Corp", "annual  meeting", "Corporate Governance"]')
    row["doc_text"] = "ACME CORP.\nAnnual\nMeeting of holders"
    _, done = repaired(row)
    assert json.loads(gt(row)["keywords"]) == ["Acme Corp", "annual  meeting"]
    assert done == {"corporate_keywords": 1, "corporate_keywords_removed": 1}
    unprinted = corporate("bylaws", subject_matter=prose, keywords='["Corporate Governance"]')
    assert not repaired(unprinted)[1], "the last keyword stays, for the checker to report"
    assert not repaired(corporate("bylaws"))[1], "a generated list is cleared as a whole, not trimmed"


def test_corporate_templates_become_pending():
    row = corporate("charter_amendment")
    e = rederive(row, "preview")  # rebuilt around a proposed name: still a template
    assert repairs.clear_corporate_templates(e) == {"subject_matter": 1, "keywords": 1}
    assert (gt(row)["subject_matter"], gt(row)["keywords"]) == ("", "[]")
    assert {presence(row)[f] for f in ("subject_matter", "keywords")} == {PENDING}
    assert not repairs.clear_corporate_templates(e), "a second run changes nothing"


def test_prose_and_decided_corporate_cells_are_not_cleared():
    prose = corporate("bylaws", subject_matter="Bylaws of Acme Corp governing meetings.")
    assert not repairs.clear_corporate_templates(Edits([prose]))
    row = corporate()
    e = Edits([row])
    e.provenance[("DOC-1", "subject_matter")] = "kept:JJB"
    assert repairs.clear_corporate_templates(e) == {"keywords": 1}
    assert gt(row)["subject_matter"] == "Board resolution of Acme Corp."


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


def test_a_kept_heuristic_intent_is_still_pending_but_a_kept_template_stands():
    row = email(intent_source="heuristic", subject_matter="Correspondence concerning scheduling.")
    e = Edits([row])
    e.provenance.update({("DOC-1", "intent"): "kept:JJB", ("DOC-1", "subject_matter"): "kept:JJB"})
    assert repairs.recode_refused(e) == {"correspondence:intent": 1}


def test_a_topic_from_the_word_termination_alone_is_pending():
    weak = email(content_topic="hr_personnel", topic_evidence="1 marker hit(s): termination")
    strong = {**email(content_topic="hr_personnel", topic_evidence="2 marker hit(s): termination, payroll"),
              "document_id": "DOC-2"}
    e = Edits([weak, strong])
    assert repairs.recode_topics(e) == {"content_topic": 1}
    assert (gt(weak)["content_topic"], presence(weak)["content_topic"]) == ("hr_personnel", PENDING)
    assert presence(strong)["content_topic"] == POPULATED
    assert not repairs.recode_topics(e), "a second run changes nothing"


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
        "insurbias_documents": 144, "insurbias_narrative": 150, "insurbias_subject": 150,
        "carrier_paid_subject": 53, "carrier_paid_keyword": 53,
        "pde_form": 58, "pde_form_keywords": 58, "pde_condition_link": 6,
        "property_invoice_total": 8, "property_keywords": 25, "property_keywords_removed": 26,  # 4 "House", printed only in "Household"
        "inpatient_damages": 150, "outpatient_damages": 49, "outpatient_date_of_loss": 3, "provider_lines": 13,
        "service_days": 71,  # 61 inpatient, 7 outpatient, 3 carrier
        "flagged_conditions": 9, "insured_name_order": 3, "determination_keyword": 1,
        "corporate_keywords": 16, "corporate_keywords_removed": 27,
        "subject_cut": 10,  # 8 claims and 2 corporate records
        "claimed_amount_format": 650,  # every kept amount; 0 are missing from the text
    }
    assert repairs.recode_refused(e) == {
        "corporate_record:intent": 444, "insurance_claim:intent": 150, "correspondence:intent": 104,
        "correspondence:subject_matter": 904, "correspondence:keywords": 904,
        "contract:intent": 89, "contract:subject_matter": 89, "contract:keywords": 89}
    assert repairs.recode_topics(e) == {"content_topic": 23}
    assert repairs.clear_corporate_templates(e) == {"subject_matter": 406, "keywords": 406}
    assert repairs.fix_provenance(e) == {"reviewer_cleared": 950, "aeslc_model_named": 162}
    for row in e.rows:
        g, codes = gt(row), presence(row)
        assert not any(codes[f] == POPULATED for f in repairs.refused_fields(row)), row["document_id"]
        if row["expected"] == "insurance_claim" and g["claimed_amount"]:
            printed = e.evidence[(row["document_id"], "claimed_amount")][0]["text"]
            assert g["claimed_amount"] == printed.replace(",", ""), row["document_id"]
    for rule in (repairs.repair_insurance, repairs.recode_refused, repairs.recode_topics,
                 repairs.clear_corporate_templates):
        assert not rule(e), "a second run changes nothing"


@pytest.mark.parametrize("preview", [False, True])
def test_every_rebuilt_cell_fits_its_definition(stage, preview):
    """With and without the proposals: a rule never writes over one, and never leaves a broken label
    outside the cells the sheet asks a person about."""
    e, proposals = Edits(copy.deepcopy(stage)), signed.load_proposals()
    signed.apply_corrections(e)
    signed.apply_proposals(e, proposals, preview=preview)
    asked = {(p["document_id"], p["field"]): as_cell(gt(e.by_id[p["document_id"]]).get(p["field"]))
             for p in proposals if p["field"] != "expected_subclass"}
    repairs.repair_insurance(e)
    repairs.recode_refused(e)
    repairs.clear_corporate_templates(e)
    assert not any(repairs._is_corporate_template(r) for r in e.rows if r["expected"] == "corporate_record")
    for (doc, field), value in asked.items():
        assert not preview or as_cell(gt(e.by_id[doc]).get(field)) == value, f"{doc}/{field}"
    fields = ("subject_matter", "keywords", "damages_description", "supporting_documents")
    broken = {(p.document_id, p.field) for r in e.rows if r["expected"] in ("insurance_claim", "corporate_record")
              for p in conformance.check_row(r) if p.field in fields}
    assert broken <= set(asked)
