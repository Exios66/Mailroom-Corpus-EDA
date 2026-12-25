"""Every gate of the v9.4 release candidate fails when the thing it guards is broken.

Most cases build a small candidate from made-up documents, break one thing in it and expect the gate
that guards it. The last ones read ``data/v9_4/release`` (``scripts/build/build_v9_4_release.py``)
and skip without it.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import shutil

import pytest

from mailroom_eda import release_verify
from mailroom_eda.config import ROOT
from mailroom_eda.gt_presence import BASE_GT_FIELDS, V9_4_FIELDS_BY_CLASS
from mailroom_eda.v9_4 import build, documents, email_labels, expert_labels, signed, tables, verify
from mailroom_eda.v9_4.core import NOT_APPLICABLE, PENDING, Edits, gt, presence

BUILT = (build.RELEASE_DIR / "manifest.txt").is_file() and (build.STAGE_DIR / "manifest.txt").is_file()
needs_build = pytest.mark.skipif(not BUILT, reason="data/v9_4/release is not built")

LAW = "This Agreement is governed by the laws of Texas."
CONTRACT = f"SUPPLY AGREEMENT dated May 8, 2014. {LAW}"
MERGER = ("AGREEMENT AND PLAN OF MERGER by Big Corp. (“Parent”), Tiny Sub, Inc. and Small Inc. Shares convert into "
          "$10.00 in cash. The fee is $5 million. Ends June 14, 2021.")
CLAIM = "CLAIM FORM\nDeductible:   $500\nPolice report: none"
EMAIL = ("Date: Tue, 20 Mar 2001 22:33:00 -0800 (PST)\nFrom: a@x.com\nTo: b@x.com, c@x.com\nSubject: {}\n"
         "X-From: Lee,  Ann\nX-To: Bo Ray <b@x.com>, Cy Fox <c@x.com>\nX-cc: \n\n{}")


def make_row(**over):
    """A row with every presence code its class needs, all of them ``not_applicable`` until labeled."""
    row = {"document_id": "DOC-1", "filename": "a", "split": "train", "expected": "corporate_record",
           "expected_subclass": "bylaws", "doc_text": "BYLAWS", "source_corpus": "sec_edgar", "content_sha256": "0",
           "annotation_method": "heuristic", "matter_id": "", "related_document_ids": [], "relationships": [],
           "source_document_id": "s", "source_revision": "", **over}
    codes = dict.fromkeys(BASE_GT_FIELDS, NOT_APPLICABLE) | dict.fromkeys(verify.NEW_FIELDS[row["expected"]], PENDING)
    return {**row, "gt_fields": {"intent": "", "token_estimate": "9", "gt_presence": json.dumps(codes),
                                 "relationships": "[]", "related_document_ids": "[]"} | over.get("gt_fields", {})}


def log_of(edits):
    return [vars(c) for c in edits.net_changes()]


# --- change log and signatures ------------------------------------------------------------------

def test_cell_diff_sees_values_codes_and_types():
    a, b = make_row(thread_size=2), make_row(thread_size="2")
    assert verify.cell_diff(a, b) == {("DOC-1", "thread_size", True): ("2", "2", "", "")}
    b = make_row(thread_size=2)
    gt(b)["gt_presence"] = json.dumps(presence(b) | {"intent": PENDING})
    assert verify.cell_diff(a, b) == {("DOC-1", "intent", False): ("", "", NOT_APPLICABLE, PENDING)}


def test_an_unlogged_change_and_a_false_entry_both_fail():
    base, edits = [make_row()], Edits([make_row()])
    edits.set(edits.rows[0], "intent", "y", rule="r", reason="because")
    log = log_of(edits)
    verify._check_changes(edits.rows, base, log)
    with pytest.raises(AssertionError, match="1 cells differ"):
        verify._check_changes(edits.rows, base, [])
    with pytest.raises(AssertionError, match="1 cells differ"):
        verify._check_changes(base, base, log)


@pytest.mark.parametrize(("key", "value"), [("filename", "b"), ("split", "test"), ("doc_class", "contract")])
def test_a_log_line_under_a_false_name_fails(key, value):
    base, edits = [make_row()], Edits([make_row()])
    edits.set(edits.rows[0], "intent", "y", rule="r", reason="because")
    with pytest.raises(AssertionError, match=f"DOC-1/intent gives {key} '{value}'"):
        verify._check_changes(edits.rows, base, [log_of(edits)[0] | {key: value}])


NAMES = make_row(gt_fields={"entity_name": "Old Co"})
CORRECTION = {"document_id": "DOC-1", "field": "entity_name", "gold_was": "Old Co", "gold_now": "New Co",
              "presence_now": "populated", "decided_by": "AB"}
PROPOSAL = CORRECTION | {"decision": "", "amended_value": "", "decided_by": ""}


def signed_build(name="New Co", basis="signed", signer="AB", rule="label_proposal"):
    """The rows and the change log after ``entity_name`` was set to ``name`` on this basis."""
    edits = Edits([copy.deepcopy(NAMES)])
    edits.set(edits.rows[0], "entity_name", name, basis=basis, signer=signer, rule=rule, reason="r")
    return edits.rows, log_of(edits)


def signatures(built, corrections=(), proposals=(), preview=False):
    return verify._check_signatures(*built, corrections, proposals, preview=preview)


def decision(word, by="AB", **over):
    return PROPOSAL | {"decision": word, "decided_by": by, **over}


def test_an_applied_decision_passes_and_is_counted():
    assert "1 signed decisions are applied" in signatures(signed_build(), [CORRECTION])
    signatures(signed_build(), proposals=[decision("accept")])
    signatures(signed_build("Third Co"), proposals=[decision("amend", amended_value="Third Co")])
    signatures(signed_build("Rule Co", "rule", ""), proposals=[PROPOSAL])  # a rule may still change an open cell


@pytest.mark.parametrize(("built", "sheet", "why"), [
    (signed_build("Other Co"), {"corrections": [CORRECTION]}, "the signed value 'New Co' is not applied"),
    (signed_build("New Co", "rule", ""), {"corrections": [CORRECTION]}, "does not credit the signed decision"),
    (signed_build(signer="CD"), {"corrections": [CORRECTION]}, "does not credit the signed decision"),
    (([NAMES], []), {"proposals": [decision("accept")]}, "the signed value 'New Co' is not applied"),
    (signed_build(), {"proposals": [decision("amend", amended_value="Third Co")]}, "'Third Co' is not applied"),
    (signed_build("New Co", "rule", ""), {"proposals": [PROPOSAL]}, "an undecided proposal is applied"),
    (signed_build("New Co", "rule", ""), {"proposals": [decision("reject")]}, "the published value is not kept"),
    (signed_build("Rule Co", "rule", ""), {"proposals": [decision("reject")]}, "the published value is not kept"),
    (signed_build(), {}, "no sheet holds this decision"),
    (signed_build(signer=""), {}, "basis signed with signer ''"),
    (signed_build("New Co", "rule", "AB"), {}, "basis rule with signer 'AB'"),
    (signed_build("New Co", "expert", ""), {}, "basis expert for rule label_proposal"),
    (signed_build("New Co", "rule", "", "cuad_expert_answer"), {}, "basis rule for rule cuad_expert_answer"),
    (signed_build("New Co", "preview", ""), {}, "unsigned value in a release build"),
    (([NAMES], []), {"proposals": [PROPOSAL, decision("reject")]}, "lists a cell twice"),
    (([NAMES], []), {"proposals": [PROPOSAL | {"document_id": "DOC-9"}]}, "names a document that is not here"),
])
def test_what_the_sheets_do_not_say_fails(built, sheet, why):
    with pytest.raises(AssertionError, match=why.replace("(", r"\(")):
        signatures(built, **sheet)


def test_an_accepted_proposal_supersedes_an_earlier_correction():
    accepted = PROPOSAL | {"gold_was": "New Co", "gold_now": "Newest Co", "decision": "accept", "decided_by": "CD"}
    signatures(signed_build("Newest Co", signer="CD"), [CORRECTION], [accepted])
    with pytest.raises(AssertionError, match="'Newest Co' is not applied"):
        signatures(signed_build(), [CORRECTION], [accepted])


def test_a_confirmed_or_rejected_value_needs_no_log_entry():
    confirmed = decision("amend", amended_value="Old Co")
    rows = [copy.deepcopy(NAMES)]
    gt(rows[0])["gt_presence"] = json.dumps(presence(rows[0]) | {"entity_name": "populated"})
    signatures((rows, []), proposals=[confirmed])
    signatures((rows, []), proposals=[decision("reject")])
    assert verify._origin(rows[0], "entity_name", {}, verify.decisions([], [confirmed], preview=False)) == "signed:AB"
    assert verify._origin(rows[0], "entity_name", {}, {}) == "source:heuristic"


def test_a_rejected_proposal_for_a_new_field_leaves_it_to_the_label_rule():
    p = decision("reject", field="governing_law", gold_was="", gold_now="Mars.")
    for law, ok in ((LAW, True), ("Mars.", False)):
        edits = Edits([make_row(expected="contract", expected_subclass="License_Agreements")])
        edits.set(edits.rows[0], "governing_law", law, basis="expert", rule="cuad_expert_answer", reason="r")
        if ok:
            signatures((edits.rows, log_of(edits)), proposals=[p])
        else:
            with pytest.raises(AssertionError, match="a rejected proposal is applied"):
                signatures((edits.rows, log_of(edits)), proposals=[p])


def test_a_subclass_proposal_is_applied_only_when_signed():
    p = {**PROPOSAL, "field": "expected_subclass", "gold_was": "bylaws", "gold_now": "indenture"}
    signatures(([make_row()], []), proposals=[p])
    with pytest.raises(AssertionError, match="an undecided proposal is applied"):
        signatures(([make_row(expected_subclass="indenture")], []), proposals=[p])
    with pytest.raises(AssertionError, match="'indenture' is not applied"):
        signatures(([make_row()], []), proposals=[p | {"decision": "accept", "decided_by": "AB"}])


def test_cells_that_follow_a_signature_need_that_signature():
    p = decision("accept", field="intent", gold_was="", gold_now="notice")
    edits = Edits([make_row()])
    for signer in ("AB", "CD"):
        edits.set(edits.rows[0], "intent", "notice", basis="signed", signer="AB", rule="label_proposal", reason="r")
        edits.set_meta(edits.rows[0], "intent_source", f"manual {signer}", basis="signed", signer=signer, rule="r",
                       reason="r")
        if signer == "AB":
            signatures((edits.rows, log_of(edits)), proposals=[p])
    with pytest.raises(AssertionError, match="DOC-1/intent_source: no sheet holds"):
        signatures((edits.rows, log_of(edits)), proposals=[p])


def test_a_preview_applies_the_open_proposals_and_says_so():
    built = signed_build("New Co", "preview", "")
    assert "PREVIEW" in signatures(built, proposals=[PROPOSAL], preview=True)
    with pytest.raises(AssertionError, match="the preview value 'New Co' is not applied"):
        signatures(([NAMES], []), proposals=[PROPOSAL], preview=True)


# --- codes and definitions ----------------------------------------------------------------------

@pytest.mark.parametrize(("cls", "sub", "field"), [
    ("contract", "License_Agreements", "renewal_terms"), ("correspondence", "email", "sender"),
    ("merger_agreement", "all_cash", "outside_date"), ("insurance_claim", "pde", "claim_checklist"),
    ("corporate_record", "bylaws", "entity_name")])
def test_a_skipped_label_step_leaves_a_missing_code(cls, sub, field):
    row = make_row(expected=cls, expected_subclass=sub)
    verify._check_codes([row])
    gt(row)["gt_presence"] = json.dumps({f: c for f, c in presence(row).items() if f != field})
    with pytest.raises(AssertionError, match=rf"no presence code for \['{field}'\]"):
        verify._check_codes([row])


def test_a_reject_that_keeps_a_broken_label_names_the_remedy():
    row = make_row(doc_text="BYLAWS OF NEW CO", gt_fields={"entity_name": "Old Co"})
    gt(row)["gt_presence"] = json.dumps(presence(row) | {"entity_name": "populated"})
    why = r"(?s)leave a label that breaks its definition.*DOC-1/entity_name: rejected.*not_printed.*amend it"
    with pytest.raises(AssertionError, match=why):
        verify._check_definitions([row], [decision("reject")], preview=False)
    with pytest.raises(AssertionError, match="DOC-1/entity_name: the amended value breaks not_printed"):
        verify._check_definitions([row], [decision("amend", amended_value="Old Co")], preview=False)


# --- typed tables -------------------------------------------------------------------------------

def at(text, *quotes):
    return [(i := text.index(q), i + len(q)) for q in quotes]


LABELS = {
    "contract": ("License_Agreements", CONTRACT, {
        "document_name": ("SUPPLY AGREEMENT", ["SUPPLY AGREEMENT"]), "agreement_date": ("2014-05-08", ["May 8, 2014"]),
        "governing_law": (LAW, [LAW])}),
    "merger_agreement": ("all_cash", MERGER, {
        "acquirer": ("Big Corp.", ["Big Corp."]), "merger_sub": (["Tiny Sub, Inc."], ["Tiny Sub, Inc."]),
        "outside_date": ("2021-06-14", ["June 14, 2021"]), "parent_termination_fee": ("5000000.00", ["$5 million"]),
        "merger_consideration": ("all_cash", ["$10.00 in cash"])}),
    "insurance_claim": ("auto", CLAIM, {
        "claim_checklist": (["Deductible: Deductible: $500"], ["Deductible:   $500"])}),
}


def labeled(cls, **over):
    """A train and a test row of ``cls`` with v9.4 labels; ``over`` replaces ``(value, quotes)`` of a field."""
    if cls == "correspondence":
        edits = Edits(make_row(document_id=f"DOC-{s}", split=s, expected=cls, expected_subclass="email",
                               doc_text=EMAIL.format("Gas", "Hello")) for s in tables.SPLITS)
        email_labels.label_headers(edits)
        labels = over
    else:
        sub, text, labels = LABELS[cls]
        edits = Edits(make_row(document_id=f"DOC-{s}", split=s, expected=cls, expected_subclass=sub, doc_text=text)
                      for s in tables.SPLITS)
        labels = labels | over
    for row in edits.rows:
        for field, (value, quotes) in labels.items():
            edits.set(row, field, value, rule="made_up", reason="r", spans=at(row["doc_text"], *quotes))
    return edits


def check_typed(tmp_path, edits, break_it=lambda rec: None, decided=None):
    """Write the typed table of ``edits`` with one train record changed, and run its gate."""
    cls = edits.rows[0]["expected"]
    records, schema = tables.typed_records(edits, cls)
    break_it(records[0])
    tables.write_config(tmp_path, f"gt_{cls}", records, schema)
    log = {(c["document_id"], c["field"], c["top"]): c for c in log_of(edits)}
    return verify._check_typed_config(f"gt_{cls}", cls, edits.by_id, tmp_path, log, decided or {})


@pytest.mark.parametrize("cls", list(V9_4_FIELDS_BY_CLASS))
def test_labels_that_their_evidence_prints_pass(tmp_path, cls):
    cells, spans, shown = check_typed(tmp_path, labeled(cls))
    assert cells == shown == {"contract": 6, "merger_agreement": 10, "correspondence": 8, "insurance_claim": 2}[cls]
    assert spans >= shown


@pytest.mark.parametrize(("cls", "field", "value", "quotes"), [
    ("correspondence", "sender", "Nobody", ["Lee,  Ann"]),
    ("correspondence", "communication_date", "2001-01-01", ["Tue, 20 Mar 2001"]),
    ("correspondence", "additional_recipients", ["Cy Fox", "Di Orr"], ["Cy Fox"]),
    ("contract", "governing_law", "Mars.", [LAW]),
    ("contract", "agreement_date", "2014-05-09", ["May 8, 2014"]),
    ("contract", "document_name", "SUPPLY AGREEMENT", []),
    ("merger_agreement", "parent_termination_fee", "5.00", ["$5 million"]),
    ("merger_agreement", "merger_consideration", "all_stock", ["$10.00 in cash"]),
    ("merger_agreement", "merger_consideration", "all_cash", []),
    ("merger_agreement", "outside_date", "2021-06-14", ["$5 million"]),
    ("insurance_claim", "claim_checklist", ["Deductible: Deductible: $900"], ["Deductible:   $500"]),
    ("insurance_claim", "claim_checklist", ["Deductible: Deductible: $500"], []),
])
def test_a_label_its_evidence_does_not_print_fails(tmp_path, cls, field, value, quotes):
    with pytest.raises(AssertionError, match=rf"DOC-train/{field}: its evidence does not print"):
        check_typed(tmp_path, labeled(cls, **{field: (value, quotes)}))


def test_a_signed_label_may_lack_evidence(tmp_path):
    edits = labeled("contract")
    for row in edits.rows:
        edits.set(row, "governing_law", "Texas law", basis="signed", signer="AB", rule="label_proposal", reason="r")
    p = [decision("accept", document_id=i, field="governing_law", gold_now="Texas law") for i in edits.by_id]
    check_typed(tmp_path, edits, decided=verify.decisions([], p, preview=False))


def empty_evidence(rec):
    rec["evidence"]["sender"] = []


def first_characters(rec):
    rec["evidence"]["sender"] = [{"start": 0, "end": 5, "text": "Date:"}]


def shifted(rec):
    rec["evidence"]["sender"][0]["start"] += 1


@pytest.mark.parametrize(("break_it", "why"), [
    (empty_evidence, "sender: its evidence does not print"),
    (first_characters, "sender: its evidence does not print"),
    (shifted, "sender: evidence is not the text at"),
    (lambda rec: rec.update(sender="Nobody"), "sender: differs from ground_truth"),
    (lambda rec: rec["presence"].update(sender=PENDING), "sender: differs from ground_truth"),
    (lambda rec: rec["provenance"].update(sender="signed:AB"), "provenance 'signed:AB', the change log says 'rule:"),
    (lambda rec: rec["provenance"].update(expected_subclass="signed:AB"), "is not what the change log says"),
    (lambda rec: rec.update(expected_subclass="memo"), "identity differs"),
])
def test_a_typed_table_that_was_changed_fails(tmp_path, break_it, why):
    with pytest.raises(AssertionError, match=why):
        check_typed(tmp_path, labeled("correspondence"), break_it)


def test_unedited_labels_state_the_method_that_made_them():
    codes = {"intent": "populated", "content_topic": "populated", "keywords": "populated", "sender": PENDING}
    row = make_row(expected="correspondence", annotation_method="human_annotated", gt_fields={
        "intent_source": "llm_zero_shot", "gt_presence": json.dumps(codes)})
    log = {("DOC-1", "annotation_method", True): {"old": "verified_join", "basis": "signed"}}
    assert [verify._origin(row, f, log, {}) for f in (*codes, "expected_subclass")] == [
        "source:llm_zero_shot", "source:keyword_rule", "source:verified_join", "", "source"]
    claim = make_row(expected="insurance_claim", annotation_method="synthetic", gt_fields={
        "intent_source": "manual", "gt_presence": json.dumps(codes)})
    assert verify._origin(claim, "intent", {}, {}) == "source:synthetic"


# --- expert answers and documents ---------------------------------------------------------------

def answers_candidate(tmp_path):
    marks = {"Governing Law": [{"text": LAW, "start": CONTRACT.index(LAW)}],
             "Document Name": [{"text": "SUPPLY", "start": 0}]}
    rows = [make_row(document_id=f"{cls}-{s}", split=s, expected=cls, source_corpus="theatticusproject/cuad",
                     doc_text=text, metadata={"contract": f"contract_{s}"},
                     gt_fields={"cuad_clause_labels": json.dumps(marks)})
            for cls, text in (("contract", CONTRACT), ("merger_agreement", MERGER)) for s in tables.SPLITS]
    maud = [{"data_type": "main", "contract_name": f"contract_{s}", "category": "Terms", "text_type": kind,
             "question": f"{kind}-Answer", "subquestion": "<NONE>", "answer": answer,
             "text": "Shares convert into $10.00 in cash."}
            for s in tables.SPLITS for kind, answer in (("Type of Consideration", "All Cash"), ("MAE", "Yes"))]
    for name, records, schema in (
            ("cuad_clauses", expert_labels.cuad_clause_rows(rows), tables.CUAD_CLAUSES_SCHEMA),
            ("maud_answers", expert_labels.maud_answer_rows(rows, maud), tables.MAUD_ANSWERS_SCHEMA)):
        tables.write_config(tmp_path, name, records, schema)
    return rows, maud


@pytest.mark.parametrize(("name", "break_it", "why"), [
    ("cuad_clauses", lambda rs: rs[1:], "cuad_clauses: 3 rows, 4 expected"),
    ("cuad_clauses", lambda rs: [{**r, "category": "Governing Law"} for r in rs], r"\['category'\] are not"),
    ("maud_answers", lambda rs: rs[1:], "maud_answers: 3 rows, 4 expected"),
    ("maud_answers", lambda rs: [{**r, "answer": "No"} for r in rs], r"\['answer'\] are not"),
    ("maud_answers", lambda rs: [{**r, "excerpt_spans": []} for r in rs], r"\['excerpt_spans'\] are not"),
])
def test_expert_answers_that_differ_from_their_source_fail(tmp_path, name, break_it, why):
    rows, maud = answers_candidate(tmp_path)
    assert verify._check_answers(rows, tmp_path, maud).startswith("4 CUAD clauses")
    records, schema = tables.read_config(tmp_path, name)
    tables.write_config(tmp_path, name, break_it(records), schema)
    with pytest.raises(AssertionError, match=why):
        verify._check_answers(rows, tmp_path, maud)


@pytest.mark.parametrize(("column", "value"), [
    ("near_dup_group", ""), ("near_dup_across_splits", False), ("chars", 1), ("body_chars", 1),
    ("document_form", "indenture"), ("license", "mit")])
def test_a_documents_column_that_was_changed_fails(tmp_path, column, value):
    text = "BYLAWS OF NEW CO " + " ".join(f"word{i}" for i in range(50))
    rows = [make_row(document_id=f"DOC-{s}", split=s, doc_text=text) for s in reversed(tables.SPLITS)]
    records = documents.document_records(rows)
    tables.write_config(tmp_path, "documents", records, tables.DOCUMENTS_SCHEMA)
    assert "2 are near-copies, 2 of them" in verify._check_documents(rows, tmp_path)
    tables.write_config(tmp_path, "documents", [{**r, column: value} for r in records], tables.DOCUMENTS_SCHEMA)
    with pytest.raises(AssertionError, match=rf"\['{column}'\] are not"):
        verify._check_documents(rows, tmp_path)


# --- threads ------------------------------------------------------------------------------------

@pytest.fixture
def thread(tmp_path):
    """Two emails in one listed thread, one email in none, and the list."""
    listing = tmp_path / "threads.json"
    emails = [{"document_id": "DOC-1", "evidence": []}, {"document_id": "DOC-2", "evidence": ["reply_prefix"]}]
    listing.write_text(json.dumps({"threads": [{"about": "gas", "emails": emails}], "removed": []}))
    edits = Edits(make_row(document_id=f"DOC-{i}", filename=f"lee/{i}", expected="correspondence",
                           expected_subclass="email", doc_text=EMAIL.format(s, "Hello"))
                  for i, s in ((1, "Gas"), (2, "Re: Gas"), (3, "Oil")))
    email_labels.apply_threads(edits, listing)
    assert "2 emails in 1 threads" in verify._check_relations(edits.rows, listing)
    return edits.rows, listing


@pytest.mark.parametrize(("column", "value"), [
    ("thread_position", 77), ("thread_size", 3), ("group_id", "GROUP-X"), ("matter_id", "MATTER-X"),
    ("thread_evidence", "")])
def test_a_wrong_thread_column_fails(thread, column, value):
    rows, listing = thread
    rows[1][column] = value
    with pytest.raises(AssertionError, match=f"DOC-2: {column} is {value!r}"):
        verify._check_relations(rows, listing)


def unlink(row):
    row.update(email_labels._NO_THREAD)
    gt(row).update(relationships="[]", related_document_ids="[]")


def test_a_deleted_thread_and_an_unlisted_one_fail(thread):
    rows, listing = thread
    lost = copy.deepcopy(rows)
    for row in lost:
        unlink(row)
    with pytest.raises(AssertionError, match="DOC-1: matter_id is ''"):
        verify._check_relations(lost, listing)
    listing.write_text('{"threads": [], "removed": []}')
    with pytest.raises(AssertionError, match="DOC-1: matter_id is 'MATTER-SUBJ-lee"):
        verify._check_relations(rows, listing)


def test_a_one_way_relation_fails(thread):
    rows, listing = thread
    unlink(rows[1])
    with pytest.raises(AssertionError, match="DOC-1: a relation is not mutual"):
        verify._check_relations(rows, listing)


# --- manifest, card and changelog ---------------------------------------------------------------

STAGE_MANIFEST = ("rows       : 9\ncomposition: x\nconfigs    : x\nsplit_rule : md5\nbuilt_utc  : 2026\n"
                  "revision   : v9.3\nlabels_version: v9.3\namendment  : a\namendment  : b\n"
                  "sha256     :\n  README.md  0\n")
MANIFEST = ("rows       : 2 (train 1, test 1)\ncomposition: corporate_record 2\nconfigs    : blind 2\n"
            "split_rule : md5\nbuilt_utc  : 2027\nrevision   : v9.4 repair\nlabels_version: v9.4\n"
            "amendment  : a\namendment  : b\nsha256     :\n  README.md  0\n")
CARD = "| `corporate_record` | 1 | 1 | 2 | 1 | 1 |\n| `blind` | 1 | 1 | text |\n"


@pytest.fixture
def small(tmp_path):
    """``(rows, out, stage)`` with a manifest, a card, a changelog and one config."""
    out, stage = tmp_path / "out", tmp_path / "stage"
    stage.mkdir()
    rows = [make_row(document_id=f"DOC-{s}", split=s) for s in tables.SPLITS]
    tables.write_config(out, "blind", tables.blind_records(rows), tables.BLIND_SCHEMA)
    (stage / "manifest.txt").write_text(STAGE_MANIFEST)
    (out / "manifest.txt").write_text(MANIFEST)
    (out / "README.md").write_text(CARD)
    older = build.CHANGELOG_BASE.read_text(encoding="utf-8")
    (out / "CHANGELOG.md").write_text(f"## [v9.4] - not released yet\n{older}", encoding="utf-8")
    verify._check_manifest(rows, out, stage)
    verify._check_card(rows, out)
    return rows, out, stage


@pytest.mark.parametrize(("old", "new", "why"), [
    ("2 (train 1, test 1)", "7 (train 5, test 2)", "rows is '7 "),
    ("corporate_record 2", "x", "composition is 'x', counted 'corporate_record 2'"),
    ("blind 2", "blind 3", "configs is 'blind 3'"),
    ("labels_version: v9.4", "labels_version: v1", "labels_version is 'v1'"),
    ("v9.4 repair", "v9.3", "revision is 'v9.3'"),
    ("split_rule : md5", "split_rule : random", "split_rule is 'random'"),
    ("amendment  : b\n", "", "header lines differ"),
])
def test_a_manifest_header_edited_by_hand_fails(small, old, new, why):
    rows, out, stage = small
    (out / "manifest.txt").write_text(MANIFEST.replace(old, new))
    with pytest.raises(AssertionError, match=why):
        verify._check_manifest(rows, out, stage)


def test_an_empty_dataset_info_fails(small):
    rows, out, stage = small
    (out / "parquet" / "blind" / "dataset_info.json").write_text("{}")
    with pytest.raises(AssertionError, match="blind: dataset_info.json does not describe"):
        verify._check_manifest(rows, out, stage)


@pytest.mark.parametrize(("name", "text", "why"), [
    ("README.md", CARD.replace("`blind` | 1 | 1", "`blind` | 9,999 | 1"), "blind has"),
    ("README.md", CARD.replace("`corporate_record` | 1", "`corporate_record` | 2"), "corporate_record has"),
    ("README.md", "", "the card says"),
    ("CHANGELOG.md", "## [v9.4] - 2027-01-02\n", "no entry"),
])
def test_a_card_or_changelog_that_does_not_fit_the_files_fails(small, name, text, why):
    rows, out, _ = small
    (out / name).write_text(text)
    with pytest.raises(AssertionError, match=why):
        verify._check_card(rows, out)


@pytest.mark.parametrize(("heading", "dated"), [
    ("## [v9.4] - 2027-01-02", "2027-01-02"), ("## [v9.4] - not released yet", ""), ("## [v9.4] - 2027-02-31", ""),
    ("## [v9.4]", ""), ("## [v9.3] - 2026-11-06", ""), ("see ## [v9.4] - 2027-01-02", "")])
def test_only_a_dated_heading_is_ready_to_publish(heading, dated):
    log = f"# Changelog\n\n{heading}\n\ntext\n"
    assert verify.release_date(log) == dated
    done = [decision("accept")]
    assert bool(verify._blocking(done, log, preview=False)) == (not dated)
    assert verify._blocking([PROPOSAL], "## [v9.4] - 2027-01-02", preview=False) == ["1 label proposals undecided"]
    assert verify._blocking(done, "## [v9.4] - 2027-01-02", preview=True) == ["preview build"]


# --- the build and the real candidate -----------------------------------------------------------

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
    assert len(result["gates"]) == 14
    dated = verify.release_date((build.RELEASE_DIR / "CHANGELOG.md").read_text(encoding="utf-8"))
    assert result["publish_ready"] == (bool(dated) and signed.open_proposals(signed.load_proposals()) == 0)


@needs_build
def test_a_build_made_before_the_last_decision_is_refused(monkeypatch):
    later = signed.load_proposals()
    later[0] |= {"decision": "reject", "decided_by": "AB"}
    monkeypatch.setattr(signed, "load_proposals", lambda: later)
    with pytest.raises(AssertionError, match="changed after this build: build again"):
        verify.verify_release_stage(build.RELEASE_DIR)


@needs_build
def test_a_changed_file_fails_the_manifest_and_the_digest(tmp_path):
    out = tmp_path / "release"
    shutil.copytree(build.RELEASE_DIR, out)
    assert release_verify.check_manifest(out) == []
    with (out / "README.md").open("a") as fh:
        fh.write("\nedited by hand\n")
    assert [str(f) for f in release_verify.check_manifest(out)] == ["[manifest] sha256 mismatch: README.md"]
    told = json.loads(build.report_path(build.RELEASE_DIR).read_text(encoding="utf-8"))["content_digest"]
    assert tables.content_digest(out) != told


@pytest.mark.parametrize(("argv", "dated"), [([], ""), (["--release-date", "2027-01-02"], "2027-01-02")])
def test_the_build_command_runs_with_and_without_a_release_date(monkeypatch, argv, dated):
    spec = importlib.util.spec_from_file_location("build_cli", ROOT / "scripts" / "build" / "build_v9_4_release.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    seen = {}
    report = {"rows": 0, "changed_cells": 0, "open_proposals": 0, "conformance": [], "content_digest": ""}
    monkeypatch.setattr(cli.build, "build", lambda *a, **kw: seen.update(kw) or report)
    assert cli.main(argv) == 0 and seen["release_date"] == dated
    with pytest.raises(SystemExit):
        cli.main(["--release-date", "January 2"])
