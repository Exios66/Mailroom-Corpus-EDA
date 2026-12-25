"""The v9.4 definition checker: each rule fires on a wrong row and stays quiet on a right one."""
from __future__ import annotations

import ast
import csv
import json
import os
import subprocess
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from mailroom_eda.corporate_presence import SUBCLASS_RECORD_TYPES
from mailroom_eda.intent_backfill import CANONICAL_INTENTS
from mailroom_eda.labeling.registry import dojo_snapshot
from mailroom_eda.v9_4 import conformance as C
from mailroom_eda.v9_build import EXPECTED_SUBCLASS_BY_CLASS

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT / "data" / "v9_4" / "stage" / "parquet"

CARRIER = """MEDICARE SUMMARY NOTICE
Beneficiary: SynthB, claim 887213
  1. HCPCS 99232   allowed $150.00   paid $130.00   (coins $30.00, ded $0.00)
  Claim total paid by Medicare: $130.00
"""
TWO_LINES = CARRIER.replace("Medicare: $130.00", "Medicare: $170.00")  # line 1 is part of the total
PDE = "PART D EVENT\nBeneficiary: SynthB\nNDC 00085061304\n  Total drug cost: $10.00\n  Patient pay: $0.00\n"
AUTO = """Insurer: Synth Mutual
Claim number: CL-77
Policy: P-1
Insured: Ann Synth
Adjuster: Lee Marks
Claimed amount: $5,640.93
A broken window.
"""
PROPERTY = """Product: Synth Property Household Insurance
Estimated Damage: $900.00
Total incl. VAT: $984.00
Loss: burst pipe
"""
STAY = """MEDICARE SUMMARY NOTICE
  Insured party:            SYNTH, ANN
  Flagged chronic cond.:    Alzheimer's/dementia, diabetes
  Attending/treating NPIs:  1111111111, 2222222222, 3333333333
  MS-DRG:                   412
  Principal & secondary:    4019, 25000, V5861, 412
  Services (HCPCS):         97110, G0283, 97110
  Claim total paid by Medicare: $3,000.00
"""
STAY_CODES = "4019, 25000, V5861, 412"
NARRATIVE = """  Claim amount: $1,456.00
CLAIM NARRATIVE (source text)
A car swerved into my lane. The impact damaged my front
bumper.
"""
CHARTER = "**CERTIFICATE OF AMENDMENT**\nof\n**MAXLINEAR, INC.**\nThe board adopted this amendment to add shares.\n"

#: kind -> class, subclass, text and labels of one right row. ``other`` codes the blank fields.
GOOD = {
    "contract": ("contract", "License_Agreements", "LICENSE AGREEMENT\nGoverned by Ohio law.", {
        "document_name": "LICENSE AGREEMENT", "agreement_date": "2020-01-31",
        "governing_law": '["Governed by Ohio law."]', "cuad_clause_labels": '{"Governing Law": ["x"]}'}),
    "merger": ("merger_agreement", "all_cash", "Each share converts into $5.00 in cash.", {
        "intent": "effect_merger", "merger_consideration": "all_cash", "parent_termination_fee": "1200000.00",
        "agreement_date": "2020-01-31"}),
    "email": ("correspondence", "email", "From: Ann\nCan we move the desk?", {
        "intent": "request", "content_topic": "general_business", "sentiment_label": "neutral", "sender": "Ann",
        "additional_recipients": '["Bob"]', "communication_date": "2001-05-04",
        "subject_matter": "Ann asks to move a desk.", "keywords": '["desk"]'}),
    "charter": ("corporate_record", "charter_amendment", CHARTER, {
        "intent": "entity_formation", "record_type": SUBCLASS_RECORD_TYPES["charter_amendment"],
        "entity_name": "MAXLINEAR, INC.", "subject_matter": "Amends the charter to add shares.",
        "keywords": '["shares", "Certificate of  Amendment"]'}),
    "carrier": ("insurance_claim", "carrier", CARRIER, {
        "claim_type": "health", "intent": "claim_data_record", "coverage_determination": "approved",
        "claim_number": "887213", "insured_party": "synthb", "keywords": '["HCPCS 99232", "$130.00 paid"]',
        "subject_matter": "Medicare Summary Notice with payment of $130.00; line paid $130.00."}),
    "stay": ("insurance_claim", "inpatient", STAY, {
        "claim_type": "health", "intent": "claim_data_record", "keywords": '["MS-DRG 412"]',
        "supporting_documents": '["provider NPI 1111111111", "provider NPI 2222222222", "provider NPI 3333333333"]',
        "damages_description": f"Stay from 2008-09-18, MS-DRG 412. Diagnoses (ICD-9): {STAY_CODES}; "
                               "services (HCPCS): 97110, G0283, 97110.",
        "subject_matter": "Medicare Summary Notice with diagnosis 4019; flagged for diabetes."}),
    "narrative": ("insurance_claim", "auto", NARRATIVE, {
        "claim_type": "auto", "intent": "claim_filing", "claimed_amount": "1456.00",
        "damages_description": "A car swerved into my lane. The impact damaged my front bumper."}),
    "pde": ("insurance_claim", "pde", PDE, {
        "claim_type": "health", "intent": "claim_data_record", "claimed_amount": "10.00",
        "keywords": '["NDC 00085061304", "$10 drug cost"]', "subject_matter": "Part D event, drug cost $10.00."}),
    "auto": ("insurance_claim", "auto", AUTO, {
        "claim_type": "auto", "intent": "coverage_determination", "coverage_determination": "denied",
        "denial_reasons": '["late report"]', "insurer": "Synth Mutual", "claim_number": "CL-77",
        "policy_number": "P-1", "insured_party": "Ann Synth", "adjuster": "Lee Marks", "claimed_amount": "5640.93",
        "damages_description": "Window broken in a break-in. None of the doors.", "date_of_loss": "2024-02-29",
        "claim_checklist": '["Deductible: $500: collision"]', "subject_matter": "Ann Synth claims a window."}),
    "property": ("insurance_claim", "property", PROPERTY, {
        "claim_type": "property", "intent": "loss_report", "keywords": '["Burst  Pipe"]',
        "subject_matter": "Burst pipe with estimated damage of $900.00."}),
}


def make(kind: str, *, text: str | None = None, subclass: str | None = None,
         codes: dict[str, str | None] | None = None, **labels):
    """The good row of ``kind`` with some labels changed; a code given as ``None`` is removed."""
    cls, sub, body, good = GOOD[kind]
    g = {**good, **labels}
    presence = {k: "populated" if v not in ("", "[]") else "schema_documented_absence"
                for k, v in g.items() if k != "intent_source"}
    presence = {k: v for k, v in {**presence, **(codes or {})}.items() if v is not None}
    return {"document_id": "DOC-1", "filename": "a.txt", "split": "train", "expected": cls,
            "expected_subclass": subclass or sub, "doc_text": body if text is None else text,
            "gt_fields": {**g, "gt_presence": json.dumps(presence)}}


def found(row) -> set[tuple[str, str]]:
    return {(p.field, p.rule) for p in C.check_row(row)}


@pytest.mark.parametrize("kind", GOOD)
def test_a_right_row_has_no_problem(kind):
    assert C.check_row(make(kind)) == []


def test_an_insurer_named_only_in_running_text_is_printed():
    text = "Product: Synth Household Insurance\nBurst Pipe, estimated damage $900.00\nI authorize Acme Insurance to inspect."
    assert ("insurer", "not_printed") not in found(make("property", text=text, insurer="Acme Insurance"))
    assert ("insurer", "not_printed") in found(make("property", text=text, insurer="Synth Household Insurance"))


PENDING, NA, ABSENT = "pending_annotation", "not_applicable", "schema_documented_absence"


@pytest.mark.parametrize("row, want", [
    # the subclass, and what follows from it
    (make("email", subclass="fax"), {("expected_subclass", "unknown_subclass")}),
    (make("merger", merger_consideration="all_stock"), {("merger_consideration", "not_the_subclass_value")}),
    (make("charter", intent="investor_rights"), {("intent", "not_the_subclass_value")}),
    (make("charter", record_type="bylaws"), {("record_type", "not_the_subclass_value")}),
    (make("carrier", claim_type="auto"), {("claim_type", "not_the_source_table")}),
    (make("carrier", intent="claim_filing"), {("intent", "not_the_source_table")}),
    (make("auto", coverage_determination="approved"), {("denial_reasons", "not_denied")}),
    # vocabularies
    (make("email", intent="governance_rules"), {("intent", "outside_vocabulary")}),
    (make("email", content_topic="sports"), {("content_topic", "outside_vocabulary")}),
    (make("email", sentiment_label="angry"), {("sentiment_label", "outside_vocabulary")}),
    (make("carrier", coverage_determination="paid"), {("coverage_determination", "outside_vocabulary")}),
    (make("auto", claim_checklist='["Weather: rain"]'), {("claim_checklist", "outside_vocabulary")}),
    # types
    (make("auto", date_of_loss="2024-02-30"), {("date_of_loss", "date_format")}),
    (make("email", communication_date="4 May 2001"), {("communication_date", "date_format")}),
    (make("auto", claimed_amount="$5,640.93"), {("claimed_amount", "money_format")}),
    (make("auto", claimed_amount=5640.93), {("claimed_amount", "not_a_string")}),
    (make("merger", parent_termination_fee="1200000"), {("parent_termination_fee", "money_format")}),
    (make("merger", agreement_date="31 January 2020"), {("agreement_date", "date_format")}),
    (make("email", keywords=[], codes={"keywords": ABSENT}), {("keywords", "not_a_string")}),
    (make("email", keywords="desk, chair"), {("keywords", "not_a_list")}),
    (make("email", additional_recipients='["Bob", ""]'), {("additional_recipients", "not_a_list")}),
    (make("contract", cuad_clause_labels='["x"]'), {("cuad_clause_labels", "not_a_map")}),
    # value and presence code
    (make("email", codes={"intent": "labelled"}), {("intent", "unknown_code")}),
    (make("email", keywords="[]", codes={"keywords": "populated"}), {("keywords", "code_disagrees")}),
    (make("email", codes={"keywords": ABSENT}), {("keywords", "code_disagrees")}),
    (make("email", codes={"keywords": NA}), {("keywords", "code_disagrees")}),
    (make("email", codes={"keywords": None}), {("keywords", "code_missing")}),
    (make("email", policy_number="", codes={"policy_number": PENDING}), {("policy_number", "foreign_field")}),
    (make("charter", trustee="Ann Synth"), {("trustee", "foreign_field")}),  # an indenture's field
    # sentences
    (make("email", subject_matter="Correspondence concerning regulatory."),
     {("subject_matter", "template_frame"), ("subject_matter", "scorer_refuses")}),
    (make("email", subject_matter="Ann asks to move a desk"), {("subject_matter", "unfinished")}),
    (make("email", subject_matter="Ann asks to move a desk on ."), {("subject_matter", "empty_slot")}),
    (make("email", subject_matter="Ann asks on  about a desk."), {("subject_matter", "empty_slot")}),
    (make("email", subject_matter="Ann filed a claim, amount N/A."), {("subject_matter", "empty_slot")}),
    (make("email", subject_matter="Ann asks to move {item}."), {("subject_matter", "empty_slot")}),
    (make("contract", subject_matter="nda agreement (SEC EDGAR EX-10 exhibit)."),
     {("subject_matter", "template_frame"), ("subject_matter", "foreign_field")}),
    (make("charter", subject_matter="Charter amendment (SEC EDGAR exhibit).", keywords='["shares"]'),
     {("subject_matter", "template_frame"), ("subject_matter", "scorer_refuses")}),
    (make("auto", damages_description="Services on None; broken glass"), {("damages_description", "empty_slot")}),
    # printed in the text
    (make("charter", entity_name="Acme Corp"), {("entity_name", "not_printed")}),
    (make("charter", entity_name="MAXLINEAR INC"), {("entity_name", "not_printed")}),
    (make("charter", keywords='["shares", "corporate governance"]'), {("keywords", "not_printed")}),
    (make("auto", claim_number="CL-78"), {("claim_number", "not_printed")}),
    (make("auto", claim_number="CL-7"), {("claim_number", "not_printed")}),  # only part of CL-77
    (make("auto", policy_number="P-2"), {("policy_number", "not_printed")}),
    (make("auto", insured_party="Bob Synth"), {("insured_party", "not_printed")}),
    (make("auto", adjuster="Kim Marks"), {("adjuster", "not_printed")}),
    (make("auto", insurer="Ann Synth"), {("insurer", "not_printed")}),
    (make("property", insurer="Synth Property Household Insurance"), {("insurer", "not_printed")}),
    (make("auto", claimed_amount="5640.00"), {("claimed_amount", "not_printed")}),
    (make("carrier", claimed_amount="130.00"), {("claimed_amount", "not_printed")}),
    (make("carrier", date_filed="2009-01-02"), {("date_filed", "not_printed")}),
    (make("charter", text="MAXLINEAR, INC.\nShares held by stockholders.\nMEETINGS of directors.",
          keywords='["stockholders meetings"]'), {("keywords", "not_printed")}),  # two sentences, not one term
    (make("carrier", keywords='["sepsis"]'), {("keywords", "not_printed")}),
    (make("property", keywords='["pipe burst"]'), {("keywords", "not_printed")}),
    (make("property", keywords='["House"]'), {("keywords", "not_printed")}),  # the text says "Household"
    # the right number in the wrong role
    (make("carrier", subject_matter="Medicare paid a claim with payment of $150.00."),
     {("subject_matter", "wrong_amount")}),
    (make("carrier", keywords='["$150.00 paid"]'), {("keywords", "wrong_amount")}),
    (make("carrier", subject_matter="Medicare claim, paid $150.00 for a visit."), {("subject_matter", "wrong_amount")}),
    (make("carrier", subject_matter="Medicare claim with $150.00 paid."), {("subject_matter", "wrong_amount")}),
    (make("carrier", text=TWO_LINES, subject_matter="A claim.", keywords='["$130.00 paid"]'),
     {("keywords", "wrong_amount")}),  # what line 1 paid, not the claim total
    (make("property", subject_matter="Burst pipe with estimated damage of $984.00."),
     {("subject_matter", "wrong_amount")}),
    (make("pde", subject_matter="Medicare Summary Notice for a drug."), {("subject_matter", "wrong_notice")}),
    (make("stay", subject_matter="A Medicare Summary Notice with diagnoses including Alzheimer's, 4019."),
     {("subject_matter", "condition_as_diagnosis")}),
    (make("stay", subject_matter="A Medicare Summary Notice for diabetes; diagnosed with diabetes."),
     {("subject_matter", "condition_as_diagnosis")}),
    # a list or a story that stops early
    (make("stay", supporting_documents='["provider NPI 1111111111", "provider NPI 2222222222"]'),
     {("supporting_documents", "incomplete")}),
    (make("stay", supporting_documents="[]"), {("supporting_documents", "incomplete")}),
    (make("stay", damages_description="MS-DRG 412. Diagnoses: 4019, 25000, V5861; services: 97110, G0283, 97110."),
     {("damages_description", "incomplete")}),  # 412 is only named as the DRG
    (make("stay", damages_description=f"Diagnoses: {STAY_CODES}; services: 97110, G0283."),
     {("damages_description", "incomplete")}),  # the notice prints 97110 twice
    (make("narrative", damages_description="A car swerved into my lane."), {("damages_description", "incomplete")}),
    # made from the subclass and the entity
    (make("charter", keywords='["Charter amendment", "MAXLINEAR, INC."]'), {("keywords", "template_label")}),
    (make("charter", keywords='["Charter amendment"]'), {("keywords", "template_label")}),
    (make("charter", subject_matter="Charter amendment of MAXLINEAR, INC."), {("subject_matter", "template_label")}),
    (make("charter", subject_matter="Bylaws."), {("subject_matter", "template_label")}),
    (make("charter", subject_matter="Board resolution of Old Name Inc.", keywords='["Bylaws", "Old Name Inc"]'),
     {("subject_matter", "template_label"), ("keywords", "template_label")}),
    # what the official scorer throws away
    (make("email", intent_source="heuristic"), {("intent", "scorer_refuses")}),
])
def test_each_rule_fires_alone(row, want):
    assert found(row) == want


@pytest.mark.parametrize("row", [
    make("contract", subclass="other"),
    make("merger", subclass="other", merger_consideration="other"),
    make("email", codes={"keywords": PENDING}),  # a pending cell may keep its old value
    make("email", codes={"intent": PENDING}, intent_source="heuristic"),
    make("charter", subject_matter="", keywords="[]", codes={"subject_matter": PENDING, "keywords": PENDING}),
    make("email", keywords='["relocation"]'),  # email keywords need not be printed terms
    make("charter", subject_matter="Charter amendment of MAXLINEAR, INC. that adds shares."),
    # a condition may be named as what it is, and a pending list may be short
    make("stay", subject_matter="Medicare Summary Notice, diagnosis 4019, flagged conditions including diabetes."),
    make("stay", subject_matter="A Medicare Summary Notice with diagnoses 4019, 25000. The patient has diabetes."),
    make("stay", supporting_documents="[]", codes={"supporting_documents": PENDING}),
    make("narrative", damages_description="Front bumper damaged by a car that swerved."),
    make("carrier", text=TWO_LINES, keywords='["payment for HCPCS 99232"]',
         subject_matter="Medicare Summary Notice with payment of $170.00; line 1 paid $130.00."),
    make("property", subject_matter="Burst pipe, invoiced at $984.00."),
    make("auto", claimed_amount="", codes={"claimed_amount": ABSENT}),
])
def test_allowed_rows(row):
    assert C.check_row(row) == []


def test_an_unknown_class_is_one_problem():
    assert [p.rule for p in C.check_row({**make("email"), "expected": "invoice"})] == ["unknown_class"]


@pytest.mark.parametrize("name, text, printed", [
    # spacing, quote style and markdown marks are the extraction's
    ("Walker & Dunlop, Inc.", "Walker& Dunlop,Inc.", True),
    ("Ruth's Chris Steak House, Inc.", "officer of **Ruth’s Chris**\nSteak House, Inc.)", True),
    ("NANOSTRING TECHNOLOGIES, INC.", "**S UBSIDIARIES OF N ANO S TRING T ECHNOLOGIES, I NC.**", True),
    ("REMY INTERNATIONAL, INC.", "REMY INTERNATIONAL, INC.ORE HILL HUB FUND LTD.", True),
    # punctuation and case are the document's
    ("MAXLINEAR INC", "**MAXLINEAR, INC.**", False),
    ("Ruths Chris Steak House, Inc.", "Ruth’s Chris Steak House, Inc.", False),
    ("RYDER VEHICLE LEASE TRUST 2001 A", "RYDER VEHICLE LEASE TRUST 2001-A", False),
    ("ACCENTURE LTD", "Accenture Ltd", False),
    ("Invea Therapeutics, Inc", "Invea Therapeutics, Inc., a Delaware corporation", False),
    ("Invea Therapeutics, Inc", "Invea Therapeutics, Inc, a Delaware corporation", True),
    ("Accenture", "a list of the subsidiaries of Accenture.", True),
    ("Green Dot Corp", "Green Dot Corporation, a Delaware corporation", False),
    ("ACCURAY INC", "ACCURAY INCORPORATED", False),
    ("*", "* * *", False),
])
def test_a_name_is_compared_as_printed(name, text, printed):
    assert C._name_printed(name, text) is printed


def test_every_signed_name_is_one_the_check_accepts():
    """They settle what counts: 61 of the 131 change punctuation and 16 change only the case."""
    with (ROOT / "docs/reports/audits/v9_4_signed_corrections.csv").open(encoding="utf-8", newline="") as fh:
        names = [(r["gold_was"], r["gold_now"]) for r in csv.DictReader(fh)
                 if r["field"] == "entity_name" and r["gold_now"]]
    assert sum(was.casefold() == now.casefold() for was, now in names) == 16
    for was, now in names:
        assert C._name_printed(now, f"by {now} and others")
        if was != now and was.casefold() == now.casefold():
            assert not C._name_printed(was, f"by {now} and others")


def test_a_printed_term_ignores_case_marks_quotes_and_line_breaks():
    row = make("property", text=PROPERTY + "**Owner’s**\n  Tools\n", keywords='["owner\'s tools"]')
    assert C.check_row(row) == []


@pytest.mark.parametrize("last, text, cut", [
    ("determinatio", "The coverage determination stands.", True),
    ("Business", "after a Business Combination, holders", True),
    ("Business", "sale of the Business. Holders", False),
    ("Business", "sale of the Business. After a Business Combination, holders", False),
    ("exhibits", "with the exhibits and annexes", False),
])
def test_a_subject_at_the_cap_is_checked_against_the_document(last, text, cut):
    subject = "x" * (C.SUBJECT_CAP - len(last) - 1) + f" {last}."
    assert (("subject_matter", "unfinished") in found(make("email", text=text, subject_matter=subject))) is cut
    assert ("subject_matter", "unfinished") not in found(make("email", text=text, subject_matter=subject[1:]))


def test_check_rows_sorts_by_document():
    a, b = ({**make("email", content_topic="sports"), "document_id": d} for d in ("DOC-2", "DOC-1"))
    assert [p.document_id for p in C.check_rows([a, b])] == ["DOC-1", "DOC-2"]


# --- the definitions --------------------------------------------------------------------------

def test_the_vocabulary_is_the_registry_and_the_snapshot():
    classes = C.definitions()["classes"]
    assert set(classes) == set(EXPECTED_SUBCLASS_BY_CLASS)
    for cls, subs in EXPECTED_SUBCLASS_BY_CLASS.items():
        got = classes[cls]["subclasses"]
        assert set(got) == set(subs) | ({"other"} if cls == "contract" else set())
        assert classes[cls]["rule"] and all(got.values())
    snapshot = dojo_snapshot()
    assert set(classes["merger_agreement"]["subclasses"]) == set(snapshot["maud_consideration_types"])
    assert {f["key"] for f in snapshot["cuad_families"]} | {"other"} == set(C.SUBCLASS_GUIDE["contract"])
    assert C.INTENT_LABELS["correspondence"] == CANONICAL_INTENTS


def _dojo_module(name: str) -> ast.Module:
    """A schema file of the llm-dojo-scoring clone at the pinned commit."""
    for path in (os.environ.get("LLM_DOJO_SCORING_ROOT"), ROOT.parent / "llm-dojo-scoring",
                 ROOT.parent / "exios66" / "llm-dojo-scoring"):
        if path and (Path(path) / ".git").exists():
            show = subprocess.run(
                ["git", "-C", str(path), "show", f"{C.DOJO_COMMIT}:llm_dojo_scoring/schemas/{name}"],
                capture_output=True, text=True, check=False)
            if show.returncode == 0:
                return ast.parse(show.stdout)
    pytest.skip("no llm-dojo-scoring clone holds the pinned commit")


def _constant(module: ast.Module, name: str):
    for node in module.body:
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            value = node.value
            if isinstance(value, ast.Call):  # frozenset({...}), tuple([...])
                value = value.args[0]
            return ast.literal_eval(value)
    raise LookupError(name)


def test_the_copied_constants_equal_the_dojo():
    guide, corpus = _dojo_module("sorter_guide.py"), _dojo_module("corpus.py")
    assert C.SUBCLASS_GUIDE == _constant(guide, "SORTER_SUBCLASS_GUIDE")
    assert C.SUBCLASS_RULES == _constant(guide, "SORTER_SUBCLASS_INSTRUCTIONS")
    for name in ("CORRESPONDENCE_TOPICS", "CORRESPONDENCE_SENTIMENT_LABELS", "INSURANCE_PRODUCT_LINES",
                 "COVERAGE_DETERMINATIONS"):
        assert set(getattr(C, name)) == set(_constant(corpus, name)), name


def test_each_known_contradiction_is_in_the_files():
    def strings(name: str) -> str:
        return "\n".join(n.value for n in ast.walk(_dojo_module(name))
                         if isinstance(n, ast.Constant) and isinstance(n.value, str))

    assert C.KNOWN_CONTRADICTIONS
    for c in C.KNOWN_CONTRADICTIONS:
        assert c.guide_quote in strings("sorter_guide.py"), c.question
        for quote in c.other_quotes:
            assert " ".join(quote.split()) in " ".join(strings(c.other_file).split()), quote


# --- the real stage, before any v9.4 correction -----------------------------------------------

#: Problems the checker finds on the v9.4 stage as built: the faults this release repairs.
STAGE_COUNTS = {
    ("contract", "intent", "code_disagrees"): 89,
    ("contract", "keywords", "code_disagrees"): 89,
    ("contract", "subject_matter", "code_disagrees"): 89,
    ("contract", "subject_matter", "template_frame"): 89,
    ("corporate_record", "entity_name", "not_printed"): 260,
    ("corporate_record", "intent", "scorer_refuses"): 444,
    ("corporate_record", "keywords", "not_printed"): 30,
    ("corporate_record", "keywords", "template_label"): 405,
    ("corporate_record", "subject_matter", "template_label"): 406,
    ("corporate_record", "subject_matter", "unfinished"): 1,
    ("correspondence", "intent", "scorer_refuses"): 105,
    ("correspondence", "keywords", "scorer_refuses"): 904,
    ("correspondence", "subject_matter", "scorer_refuses"): 904,
    ("correspondence", "subject_matter", "template_frame"): 904,
    ("correspondence", "subject_matter", "unfinished"): 587,
    ("insurance_claim", "claimed_amount", "money_format"): 1100,
    ("insurance_claim", "claimed_amount", "not_a_string"): 150,
    ("insurance_claim", "claimed_amount", "not_printed"): 450,
    ("insurance_claim", "damages_description", "empty_slot"): 3,
    ("insurance_claim", "damages_description", "incomplete"): 312,
    ("insurance_claim", "date_filed", "date_format"): 3,
    ("insurance_claim", "date_filed", "not_printed"): 600,
    ("insurance_claim", "date_of_loss", "date_format"): 3,
    ("insurance_claim", "insurer", "not_printed"): 350,
    ("insurance_claim", "intent", "scorer_refuses"): 150,
    ("insurance_claim", "keywords", "not_printed"): 143,
    ("insurance_claim", "keywords", "wrong_amount"): 111,
    ("insurance_claim", "subject_matter", "condition_as_diagnosis"): 11,
    ("insurance_claim", "subject_matter", "empty_slot"): 2,
    ("insurance_claim", "subject_matter", "unfinished"): 7,
    ("insurance_claim", "subject_matter", "wrong_amount"): 119,
    ("insurance_claim", "subject_matter", "wrong_notice"): 58,
    ("insurance_claim", "supporting_documents", "incomplete"): 13,
}


def _read(config: str) -> list[dict]:
    return [r for f in sorted((STAGE / config).rglob("*.parquet")) for r in pq.ParquetFile(f).read().to_pylist()]


@pytest.mark.skipif(not (STAGE / "ground_truth").exists(), reason="needs data/v9_4/stage")
def test_the_uncorrected_stage_shows_the_known_faults_and_no_other():
    texts = {r["filename"]: r["doc_text"] for r in _read("default")}
    rows = []
    for r in _read("ground_truth"):
        g = r["gt_fields"]
        rows.append({**r, "doc_text": texts[r["filename"]], "gt_fields": json.loads(g) if isinstance(g, str) else g})
    cls = {r["document_id"]: r["expected"] for r in rows}
    assert Counter((cls[p.document_id], p.field, p.rule) for p in C.check_rows(rows)) == STAGE_COUNTS
