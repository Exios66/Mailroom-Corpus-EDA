"""Signed corrections and proposals: what is applied, what is refused, what moves with it."""
from __future__ import annotations

import csv
import json
from collections import Counter

import pytest

from mailroom_eda.v9_4 import build, repairs, signed
from mailroom_eda.v9_4.core import ABSENT, PENDING, POPULATED, Edits, gt, presence
from mailroom_eda.v9_4_revision import STAGE_DIR_DEFAULT, load_jsonl

STAGE = STAGE_DIR_DEFAULT / "ground_truth_hardened.jsonl"
ANNOTATION = ("annotation_method", "annotation_model", "annotation_reviewer")


def email():
    return {"document_id": "DOC-1", "filename": "a.txt", "split": "train", "expected": "correspondence",
            "expected_subclass": "email", "doc_text": "FYI, please\n send the draft.",
            "annotation_method": "llm_zero_shot", "annotation_model": "deepseek-chat", "annotation_reviewer": "",
            "annotation_confidence": "0.9",
            "gt_fields": {"intent": "update", "intent_source": "llm_zero_shot", "intent_status": "auto_labeled",
                          "intent_confidence": "0.9", "label_evidence": "ordinary email correspondence",
                          "gt_presence": '{"intent": "populated"}'}}


def record():
    return {"document_id": "DOC-2", "filename": "b.htm", "split": "test", "expected": "corporate_record",
            "expected_subclass": "board_resolution", "doc_text": "CERTIFICATE OF AMENDMENT of Acme\nCorporation",
            "gt_fields": {"entity_name": "ACME CORP", "record_type": "other", "intent": "corporate_action_approval",
                          "intent_source": "heuristic", "subject_matter": "Board resolution of ACME CORP.",
                          "keywords": '["Board resolution", "ACME CORP"]', "gt_presence": json.dumps(dict.fromkeys(
                              ("entity_name", "record_type", "intent", "subject_matter", "keywords"), POPULATED))}}


def proposal(field="intent", was="update", now="request", **over):
    return {"document_id": "DOC-1", "filename": "a.txt", "split": "train", "doc_class": "correspondence",
            "field": field, "gold_was": was, "gold_now": now, "presence_now": POPULATED, "scope": "v9.4",
            "certainty": "clear", "reason": "asks for the draft", "evidence": "please send", "second_reading": "agrees",
            "decision": "", "amended_value": "", "decided_by": "", "decided_utc": "", **over}


def corporate_proposal(field, was, now, **over):
    return proposal(field, was, now, document_id="DOC-2", filename="b.htm", split="test",
                    doc_class="corporate_record", **over)


def merger():
    fields = ("target", "outside_date", "parent_termination_fee", "merger_sub")
    return {"document_id": "DOC-3", "filename": "c.txt", "split": "train", "expected": "merger_agreement",
            "expected_subclass": "all_cash",
            "doc_text": "Acme\nHoldings, Inc. and Acme Sub LLC. By December 31, 2021. A fee of $25 million.",
            "gt_fields": dict.fromkeys(fields, "") | {"gt_presence": json.dumps(dict.fromkeys(fields, PENDING))}}


def merger_proposal(field, was, now, **over):
    return proposal(field, was, now, document_id="DOC-3", filename="c.txt", doc_class="merger_agreement", **over)


SIGNED = {"decision": "accept", "decided_by": "JJB"}
REJECTED = {"decision": "reject", "decided_by": "JJB"}


def amended(value):
    return {"decision": "amend", "amended_value": value, "decided_by": "JJB"}


def write_corrections(path, *records):
    cols = ["document_id", "filename", "field", "gold_was", "gold_now", "presence_now", "reason", "decided_by"]
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(records)
    return path


def test_a_signed_intent_moves_its_provenance_in_the_same_step():
    e = Edits([email()])
    row = e.rows[0]
    assert signed.apply_proposals(e, [proposal(**SIGNED)]) == {"signed": 1, "preview": 0, "rejected": 0, "open": 0}
    g = gt(row)
    assert (g["intent"], g["intent_source"], g["intent_status"], g["intent_confidence"]) == (
        "request", "manual", "manual", "1.0")
    assert [row[c] for c in ANNOTATION] == ["human_annotated", "", "human"]
    assert {(c.basis, c.signer) for c in e.changes} == {("signed", "JJB")}
    assert e.evidence[("DOC-1", "intent")][0]["text"] == "please\n send"


def test_an_unsigned_intent_reaches_only_a_preview_and_says_so():
    e = Edits([email()])
    assert signed.apply_proposals(e, [proposal()])["open"] == 1
    assert not e.changes
    assert signed.apply_proposals(e, [proposal()], preview=True)["preview"] == 1
    row, g = e.rows[0], gt(e.rows[0])
    assert (g["intent"], g["intent_source"], g["intent_status"]) == ("request", *["preview_unsigned"] * 2)
    assert [row[c] for c in ANNOTATION] == ["llm_zero_shot", "deepseek-chat", ""]
    assert {c.basis for c in e.changes} == {"preview"}


def test_a_reject_changes_nothing_even_in_a_preview():
    e = Edits([email()])
    rejected = proposal(**REJECTED)
    assert signed.apply_proposals(e, [rejected], preview=True)["rejected"] == 1
    assert not e.changes and e.provenance == {("DOC-1", "intent"): "kept:JJB"}
    assert signed.open_proposals([rejected, proposal(), proposal(**SIGNED), proposal(**amended("notice"))]) == 1


def test_a_reject_keeps_no_cell_that_does_not_exist_and_no_signed_one():
    row = email()
    e = Edits([row])
    new_field = proposal("agreement_date", "", "2001-05-01", **REJECTED)
    e.provenance["DOC-1", "intent"] = "signed:AB"
    signed.apply_proposals(e, [new_field, proposal(**REJECTED)])
    assert e.provenance == {("DOC-1", "intent"): "signed:AB"}, "the label rule of a new field must still run"


def test_an_amended_value_is_written_in_place_of_the_proposed_one():
    e = Edits([email()])
    assert signed.apply_proposals(e, [proposal(**amended("notice"))])["signed"] == 1
    g = gt(e.rows[0])
    assert (g["intent"], g["intent_source"]) == ("notice", "manual")
    assert ("DOC-1", "intent") not in e.evidence, "the quote supports the proposed value, not this one"
    assert e.changes[0].reason == "the signer's own value; proposed was 'request'"
    e = Edits([record()])
    signed.apply_proposals(e, [corporate_proposal("entity_name", "ACME CORP", "", presence_now=ABSENT,
                                                  **amended("Acme Corporation"))])
    assert presence(e.rows[0])["entity_name"] == POPULATED
    assert e.evidence["DOC-2", "entity_name"][0]["text"] == "Acme\nCorporation"


def test_a_class_word_in_the_text_is_no_evidence_for_an_amended_label():
    row = email()
    row["doc_text"] = "An update for the other team."
    gt(row)["gt_presence"] = '{"intent": "populated", "subject_matter": "pending_annotation"}'
    e = Edits([row])
    signed.apply_proposals(e, [proposal(**amended("other")),
                               proposal("subject_matter", "", "x", **amended("other team."))])
    assert {f: v[0]["text"] for (_, f), v in e.evidence.items()} == {"subject_matter": "other team."}


def test_an_amendment_can_confirm_a_published_heuristic_intent():
    row = email()
    gt(row)["intent_source"] = "heuristic"
    e = Edits([row])
    signed.apply_proposals(e, [proposal(**amended("update"))])
    repairs.recode_refused(e)
    assert (gt(row)["intent"], presence(row)["intent"], gt(row)["intent_source"]) == ("update", POPULATED, "manual")
    assert e.provenance["DOC-1", "intent"] == "signed:JJB"


def test_a_rejected_heuristic_intent_stays_pending():
    row = email()
    gt(row)["intent_source"] = "heuristic"
    e = Edits([row])
    signed.apply_proposals(e, [proposal(**REJECTED)])
    repairs.recode_refused(e)
    assert (gt(row)["intent"], presence(row)["intent"]) == ("update", PENDING)


@pytest.mark.parametrize(("bad", "message"), [
    ({"gold_was": "analysis"}, "DOC-1/intent: gold_was 'analysis' but the row has 'update'"),
    ({"decision": "accept"}, "DOC-1/intent: half signed"),
    ({"decision": "reject"}, "DOC-1/intent: half signed"),
    ({"decided_by": "JJB"}, "DOC-1/intent: half signed"),
    ({"decided_utc": "2026-12-28"}, "DOC-1/intent: half signed"),
    ({"decision": "maybe", "decided_by": "JJB"}, "unknown decision 'maybe'"),
    ({"scope": "v10"}, "scope 'v10' is not v9.4"),
    ({"decision": "amend", "decided_by": "JJB"}, "amend needs an amended_value"),
    ({**SIGNED, "amended_value": "notice"}, "amended_value 'notice' without the decision 'amend'"),
    ({"amended_value": "notice"}, "amended_value 'notice' without the decision 'amend'"),
    ({**SIGNED, "decided_utc": "12/25/2026"}, "decided_utc '12/25/2026' is not an ISO date"),
    (amended("a question"), "'a question' breaks outside_vocabulary"),
    ({"field": "expected_subclass", "gold_was": "email", **amended("bylaws")}, "'bylaws' breaks unknown_subclass"),
    ({"field": "communication_date", "gold_was": "", **amended("May 1, 2001")}, "'May 1, 2001' breaks date_format"),
    ({**REJECTED, "gold_was": "analysis"}, "gold_was 'analysis' but the row has 'update'"),
    ({**REJECTED, "document_id": "DOC-9"}, "DOC-9/intent: no such document"),
    ({"document_id": "DOC-9"}, "DOC-9/intent: no such document"),
    ({"doc_class": "contract"}, "doc_class is 'contract'"),
    ({"filename": "z"}, "filename is 'z'"),
    ({"gold_now": ""}, "does not fit presence 'populated'"),
    ({"presence_now": ABSENT}, "does not fit presence"),
    ({"presence_now": "maybe"}, "unknown presence code"),
])
def test_a_faulty_row_stops_the_whole_sheet(bad, message):
    e = Edits([email(), record()])
    good = corporate_proposal("expected_subclass", "board_resolution", "charter_amendment", **SIGNED)
    with pytest.raises(ValueError, match="nothing applied") as err:
        signed.apply_proposals(e, [good, proposal(**bad)])
    assert message in str(err.value)
    assert not e.changes


def test_two_records_for_one_cell_are_refused():
    with pytest.raises(ValueError, match="2 records for one cell"):
        signed.apply_proposals(Edits([email()]), [proposal(), proposal(now="notice")], preview=True)
    with pytest.raises(ValueError, match="2 records for one cell"):
        signed.apply_proposals(Edits([email()]), [proposal(**SIGNED), proposal(**REJECTED)])


@pytest.mark.parametrize("when", ["", "2026-12-25", "2026-12-25T10:00:00Z", "2026-12-25 10:00"])
def test_a_decision_date_is_optional_and_iso(when):
    assert signed.proposal_problems([proposal(**SIGNED, decided_utc=when)], Edits([email()])) == []


def test_a_new_email_subclass_replaces_the_evidence_of_the_old_one():
    e = Edits([email()])
    signed.apply_proposals(e, [proposal("expected_subclass", "email", "memo", **SIGNED)])
    assert e.rows[0]["expected_subclass"] == "memo"
    assert gt(e.rows[0])["label_evidence"] == "please send"
    assert gt(e.rows[0])["intent_source"] == "llm_zero_shot", "the intent was not signed"


@pytest.mark.parametrize(("value", "evidence"), [("email", "ordinary email correspondence"), ("notice", "")])
def test_an_amended_email_subclass_does_not_take_the_quote_of_the_proposed_one(value, evidence):
    e = Edits([email()])
    signed.apply_proposals(e, [proposal("expected_subclass", "email", "memo", **amended(value))])
    assert (e.rows[0]["expected_subclass"], gt(e.rows[0])["label_evidence"]) == (value, evidence)
    assert e.provenance["DOC-1", "expected_subclass"] == "signed:JJB"


def test_an_unsigned_subclass_marks_the_recoded_intent_as_preview():
    e = Edits([record()])
    signed.apply_proposals(e, [corporate_proposal("expected_subclass", "board_resolution", "charter_amendment")],
                           preview=True)
    repairs.recode_refused(e)
    c = next(c for c in e.net_changes() if c.field == "intent")
    assert (c.new, c.new_presence, c.basis, c.rule) == ("entity_formation", PENDING, "preview", "rederive_corporate")


def test_a_rejected_proposal_cannot_keep_a_label_that_breaks_its_definition():
    row = record()
    gt(row)["entity_name"] = "ACME HOLDINGS"
    sheet = [corporate_proposal("entity_name", "ACME HOLDINGS", "Acme Corporation", **REJECTED)]
    signed.apply_proposals(Edits([row]), sheet)
    (message,) = signed.broken_decisions(sheet, [row])
    assert message.startswith("DOC-2/entity_name: rejected, but the value it keeps breaks not_printed")
    assert message.endswith("accept the proposal, or amend it")
    assert signed.broken_decisions([{**sheet[0], "decision": ""}], [row]) == []
    gt(row)["entity_name"] = "Acme Corporation"
    assert signed.broken_decisions(sheet, [row]) == []


@pytest.mark.parametrize("name_first", [False, True])
def test_corporate_changes_reach_the_derived_labels(name_first):
    e = Edits([record()])
    row = e.rows[0]
    sheet = [corporate_proposal("expected_subclass", "board_resolution", "charter_amendment", **SIGNED),
             corporate_proposal("entity_name", "ACME CORP", "Acme Corporation")]
    signed.apply_proposals(e, sheet[::-1] if name_first else sheet, preview=True)
    g = gt(row)
    assert (g["record_type"], g["intent"], g["intent_source"]) == (
        "articles_of_incorporation", "entity_formation", "heuristic")
    assert g["subject_matter"] == "Charter amendment of Acme Corporation."
    assert e.evidence[("DOC-2", "entity_name")][0]["text"] == "Acme\nCorporation"
    basis = {c.field: c.basis for c in e.net_changes()}
    assert basis["expected_subclass"] == "signed"
    if not name_first:
        assert basis["record_type"] == "rule", "nobody signed the derived cell itself"
    assert basis["subject_matter"] == "preview", "it holds an unsigned name"


def test_an_absent_or_unprinted_entity_name():
    e = Edits([record()])
    with pytest.raises(ValueError, match="'Acme Inc' is not printed"):
        signed.apply_proposals(e, [corporate_proposal("entity_name", "ACME CORP", "Acme Inc", **SIGNED)])
    with pytest.raises(ValueError, match="'Acme Ltd' is not printed"):
        signed.apply_proposals(e, [corporate_proposal("entity_name", "ACME CORP", "Acme", **amended("Acme Ltd"))])
    with pytest.raises(ValueError, match="'Acme Corp' is not printed"):
        signed.apply_proposals(e, [corporate_proposal("entity_name", "ACME CORP", "Acme Corp", **SIGNED)])
    signed.apply_proposals(e, [corporate_proposal("entity_name", "ACME CORP", "", presence_now=ABSENT, **SIGNED)])
    g = gt(e.rows[0])
    assert presence(e.rows[0])["entity_name"] == ABSENT
    assert (g["subject_matter"], g["keywords"]) == ("Board resolution.", '["Board resolution"]')


def test_a_correction_applies_only_to_the_value_it_was_signed_for(tmp_path):
    good = proposal(presence_now="", decided_by="JJB")
    e = Edits([email()])
    with pytest.raises(ValueError, match="gold_was 'notice' but the row has 'update'"):
        signed.apply_corrections(e, write_corrections(tmp_path / "c.csv", {**good, "gold_was": "notice"}))
    with pytest.raises(ValueError, match="not signed"):
        signed.apply_corrections(e, write_corrections(tmp_path / "c.csv", {**good, "decided_by": " "}))
    assert not e.changes
    assert signed.apply_corrections(e, write_corrections(tmp_path / "c.csv", good)) == {"intent": 1}
    assert gt(e.rows[0])["intent_source"] == "manual" and presence(e.rows[0])["intent"] == POPULATED


def test_an_accepted_proposal_may_replace_a_signed_correction(tmp_path):
    e = Edits([email()])
    signed.apply_corrections(e, write_corrections(tmp_path / "c.csv", proposal(presence_now="", decided_by="AB")))
    with pytest.raises(ValueError, match="gold_was 'update' but the row has 'request'"):
        signed.apply_proposals(e, [proposal(now="notice", **SIGNED)])
    signed.apply_proposals(e, [proposal(was="request", now="notice", **SIGNED)])
    c = next(c for c in e.net_changes() if c.field == "intent")
    assert (c.old, c.new, c.basis, c.signer) == ("update", "notice", "signed", "JJB")


def test_a_signed_value_is_populated_even_where_the_cell_was_pending(tmp_path):
    row = email()
    gt(row)["gt_presence"] = '{"intent": "pending_annotation"}'
    signed.apply_corrections(Edits([row]), write_corrections(
        tmp_path / "c.csv", proposal(presence_now="", decided_by="JJB")))
    assert presence(row)["intent"] == POPULATED


@pytest.fixture
def sheet(tmp_path):
    path = tmp_path / "p.csv"
    signed.write_sheet([proposal(reason="says \u2018send\u2019"),
                        corporate_proposal("entity_name", "ACME CORP", "Acme")], path)
    return path


def test_a_written_sheet_reads_back(sheet):
    rows = signed.load_proposals(sheet)
    assert list(rows[0]) == list(signed.COLUMNS)
    assert rows[0]["check"] == signed.row_check(rows[0]) and len(rows[0]["check"]) == 14
    assert signed.load_proposals(sheet, signed.digest(rows[::-1])) == rows
    text = sheet.read_bytes()
    assert b"\r" not in text and text.startswith(b'"document_id","filename"')


def test_decisions_are_read_without_case_or_spaces(sheet):
    rows = signed.load_proposals(sheet)
    before = signed.digest(rows)
    rows[0] |= {"decision": " Amend ", "amended_value": " notice ", "decided_by": " JJB ", "decided_utc": "2026-12-25 "}
    signed.write_sheet(rows, sheet)
    got = signed.load_proposals(sheet, before)[0]
    assert [got[c] for c in signed.SIGNING] == ["amend", "notice", "JJB", "2026-12-25"]


@pytest.mark.parametrize("column", ["gold_now", "evidence", "certainty", "check"])
def test_a_changed_proposal_is_refused_by_name(sheet, column):
    rows = signed.load_proposals(sheet)
    rows[1][column] = "#NAME?"
    with sheet.open("w", newline="") as fh:
        w = csv.DictWriter(fh, signed.COLUMNS)
        w.writeheader()
        w.writerows(rows)
    with pytest.raises(ValueError, match="1 rows changed outside") as err:
        signed.load_proposals(sheet)
    assert "DOC-2/entity_name" in str(err.value) and "DOC-1" not in str(err.value)


def test_a_missing_or_added_row_is_refused(sheet):
    rows = signed.load_proposals(sheet)
    want = signed.digest(rows)
    for other in (rows[:1], [*rows, rows[0]]):
        signed.write_sheet(other, sheet)
        with pytest.raises(ValueError, match="rows are missing or were added"):
            signed.load_proposals(sheet, want)


def test_a_sheet_with_a_byte_order_mark_and_windows_line_ends_is_read(sheet):
    want = signed.load_proposals(sheet)
    sheet.write_bytes(b"\xef\xbb\xbf" + sheet.read_bytes().replace(b"\n", b"\r\n"))
    assert signed.load_proposals(sheet) == want


def test_amounts_and_dates_a_spreadsheet_rewrote_are_restored_by_the_checksum(tmp_path):
    path = tmp_path / "p.csv"
    signed.write_sheet([merger_proposal("parent_termination_fee", "", "6000000.00"),
                        merger_proposal("outside_date", "", "2021-12-31")], path)
    want = signed.load_proposals(path)
    text = path.read_text().replace('"6000000.00"', '"6000000"').replace('"2021-12-31"', '"12/31/2021"')
    path.write_text(text + "," * (len(signed.COLUMNS) - 1) + "\n")  # and an empty row at the end
    assert signed.load_proposals(path) == want
    path.write_text(text.replace('"6000000"', '"6000001"'))
    with pytest.raises(signed.SheetError, match="1 rows changed outside"):
        signed.load_proposals(path)


@pytest.mark.parametrize(("typed", "kept"), [
    ("$25,000,000", "25000000.00"), ("25000000", "25000000.00"), ("25000000.5", "25000000.50"), ("25 million", "25 million")])
def test_an_amended_amount_may_be_typed_as_people_write_it(tmp_path, typed, kept):
    signed.write_sheet([merger_proposal("parent_termination_fee", "", "6000000.00", **amended(typed))], tmp_path / "p.csv")
    assert signed.load_proposals(tmp_path / "p.csv")[0]["amended_value"] == kept


@pytest.mark.parametrize(("field", "good", "slip"), [
    ("target", "Acme Holdings, Inc.", "Acme Holding, Inc."), ("outside_date", "2021-12-31", "2021-11-30"),
    ("outside_date", "2021-12-31", "1901-12-31"),
    ("parent_termination_fee", "25000000.00", "2500000.00"), ("merger_sub", '["Acme Sub LLC"]', '["Acme Sub LLC", "Nobody LLC"]')])
def test_an_amended_value_of_a_new_field_must_be_printed(field, good, slip):
    e = Edits([merger()])
    assert signed.proposal_problems([merger_proposal(field, "", "x", **amended(good))], e) == []
    assert signed.proposal_problems([merger_proposal(field, "", "x", **amended(slip))], e) == [
        f"DOC-3/{field}: {slip!r} is not printed in the document"]


def test_amending_to_absent_records_that_the_document_states_no_value():
    row = record()
    sheet = [corporate_proposal("entity_name", "ACME CORP", "Acme Corporation", **amended("absent"))]
    e = Edits([row])
    signed.apply_proposals(e, sheet)
    assert (gt(row)["entity_name"], presence(row)["entity_name"]) == ("", ABSENT)
    assert e.provenance["DOC-2", "entity_name"] == "signed:JJB"
    e = Edits([merger()])
    gt(e.rows[0])["merger_consideration"] = ""
    (message,) = signed.proposal_problems([merger_proposal("merger_consideration", "", "all_cash", **amended("ABSENT"))], e)
    assert "ABSENT does not fit" in message, "it always equals the subclass"
    for field, was in (("intent", "update"), ("expected_subclass", "email")):
        assert "ABSENT does not fit" in signed.proposal_problems(
            [proposal(field, was, "x", **amended("ABSENT"))], Edits([email()]))[0]


def test_a_wrong_word_is_answered_with_the_allowed_ones():
    (intent,) = signed.proposal_problems([proposal(**amended("Request"))], Edits([email()]))
    assert "breaks outside_vocabulary; use one of: " in intent and "payment_demand" in intent
    (day,) = signed.proposal_problems([merger_proposal("outside_date", "", "x", **amended("Dec 3 2020"))], Edits([merger()]))
    assert day.endswith("breaks date_format; write YYYY-MM-DD")


def test_an_amended_value_is_held_to_another_label_once_the_document_is_decided():
    row = record()
    own = [corporate_proposal("entity_name", "ACME CORP", "x", **amended("Nobody Inc.")),
           corporate_proposal("expected_subclass", "board_resolution", "charter_amendment")]
    broken = record()
    gt(broken)["entity_name"] = "Nobody Inc."
    assert "breaks not_printed" in signed.broken_decisions(own, [broken])[0], "no other cell can mend this one"
    sheet = [corporate_proposal("subject_matter", "Board resolution of ACME CORP.", "x", **amended("Board resolution.")),
             corporate_proposal("expected_subclass", "board_resolution", "charter_amendment")]
    gt(row)["subject_matter"] = "Board resolution."
    assert signed.broken_decisions(sheet, [row]) == [], "the other row may still change what this one must say"
    sheet[1] |= SIGNED
    (message,) = signed.broken_decisions(sheet, [row])
    assert message.startswith("DOC-2/subject_matter: the amended value breaks ")


def test_the_digest_of_decisions_changes_with_every_later_decision():
    rows = [proposal(), corporate_proposal("entity_name", "ACME CORP", "Acme")]
    before = signed.decisions_digest(rows)
    assert signed.decisions_digest(rows[::-1]) == before
    assert signed.decisions_digest([rows[0] | REJECTED, rows[1]]) != before


@pytest.mark.parametrize("damage", [
    lambda b: b.replace(b'","', b'";"'),
    lambda b: b.replace(b'"decision"', b'"Decision"'),
    lambda b: b.decode().encode("cp1252"),
    lambda b: b + b'"DOC-3","short"\n',
])
def test_a_sheet_saved_in_another_format_says_how_to_save_it(sheet, damage):
    sheet.write_bytes(damage(sheet.read_bytes()))
    with pytest.raises(ValueError, match="p.csv: .*save the sheet as CSV UTF-8, comma separated"):
        signed.load_proposals(sheet)


def test_the_committed_sheet_holds_every_proposal():
    rows = signed.load_proposals()
    assert signed.digest(rows) == signed.PROPOSALS_DIGEST
    assert len({(r["document_id"], r["field"]) for r in rows}) == len(rows)


def test_the_build_refuses_a_rejected_proposal_that_leaves_a_broken_label(monkeypatch):
    row = record()
    gt(row)["entity_name"] = "ACME HOLDINGS"
    sheet = [corporate_proposal("entity_name", "ACME HOLDINGS", "Acme Corporation", **REJECTED)]
    monkeypatch.setattr(build.signed, "apply_corrections", lambda edits: {})
    monkeypatch.setattr(build.sources, "read_csv", lambda name: [])
    monkeypatch.setattr(build.email_labels, "apply_threads", lambda edits: {})
    row |= {"source_corpus": "sec_edgar", "annotation_method": "heuristic", "annotation_reviewer": ""}
    with pytest.raises(ValueError, match="1 decisions leave a label that breaks its definition:\n  DOC-2/entity_name"):
        build.label(Edits([row]), sheet, preview=False)


def test_the_real_sheets_apply_to_the_real_stage():
    """All 1,539 corrections apply, then every proposal still finds the value it was read against."""
    if not STAGE.is_file():
        pytest.skip("data/v9_4/stage not built")
    e = Edits(load_jsonl(STAGE))
    assert signed.apply_corrections(e) == {
        "claimed_amount": 450, "date_filed": 600, "entity_name": 131, "insurer": 350, "intent": 8}
    named = {row["document_id"] for row in e.rows if gt(row).get("entity_name")}
    proposals = signed.load_proposals()
    assert signed.proposal_problems(proposals, e) == []
    signed.apply_proposals(e, proposals, preview=True)
    basis = Counter(c.basis for c in e.net_changes() if (c.document_id, c.field) in {
        (p["document_id"], p["field"]) for p in proposals if p["decision"] != "reject"})
    assert basis["rule"] == 0
    for row in e.rows:
        g = gt(row)
        if row["expected"] == "corporate_record" and "entity_name" in g:
            name = g["entity_name"]
            if name and row["document_id"] in named:  # else subject and keywords were written by hand
                assert name in g["subject_matter"] and name in json.loads(g["keywords"])


def test_a_name_in_extracted_small_capitals_is_found_as_printed():
    text = "S UBSIDIARIES OF N ANO S TRING T ECHNOLOGIES, I NC."
    [(a, b)] = signed._find(text, "NANOSTRING TECHNOLOGIES, INC.", whole=True)
    assert text[a:b] == "N ANO S TRING T ECHNOLOGIES, I NC."
    assert signed._find(text, "NanoString Technologies, Inc.", whole=True) == []
    assert signed._find("Acme Corporation", "Acme Corp", whole=True) == []
