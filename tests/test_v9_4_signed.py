"""Signed corrections and proposals: what is applied, what is refused, what moves with it."""
from __future__ import annotations

import csv
import json
from collections import Counter

import pytest

from mailroom_eda.v9_4 import signed
from mailroom_eda.v9_4.core import ABSENT, POPULATED, Edits, gt, presence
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
            "reason": "asks for the draft", "evidence": "please send", "decision": "", "decided_by": "", **over}


def corporate_proposal(field, was, now, **over):
    return proposal(field, was, now, document_id="DOC-2", filename="b.htm", split="test",
                    doc_class="corporate_record", **over)


SIGNED = {"decision": "accept", "decided_by": "JJB"}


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
    rejected = proposal(decision="reject", decided_by="JJB")
    assert signed.apply_proposals(e, [rejected], preview=True)["rejected"] == 1
    assert not e.changes
    assert signed.open_proposals([rejected, proposal(), proposal(**SIGNED)]) == 1


@pytest.mark.parametrize(("bad", "message"), [
    ({"gold_was": "analysis"}, "DOC-1/intent: gold_was 'analysis' but the row has 'update'"),
    ({"decision": "accept"}, "DOC-1/intent: half signed"),
    ({"decision": "reject"}, "DOC-1/intent: half signed"),
    ({"decided_by": "JJB"}, "DOC-1/intent: half signed"),
    ({"decision": "maybe", "decided_by": "JJB"}, "unknown decision 'maybe'"),
    ({"scope": "v10"}, "scope 'v10' is not v9.4"),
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


def test_a_new_email_subclass_replaces_the_evidence_of_the_old_one():
    e = Edits([email()])
    signed.apply_proposals(e, [proposal("expected_subclass", "email", "memo", **SIGNED)])
    assert e.rows[0]["expected_subclass"] == "memo"
    assert gt(e.rows[0])["label_evidence"] == "please send"
    assert gt(e.rows[0])["intent_source"] == "llm_zero_shot", "the intent was not signed"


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


def test_a_signed_value_is_populated_even_where_the_cell_was_pending(tmp_path):
    row = email()
    gt(row)["gt_presence"] = '{"intent": "pending_annotation"}'
    signed.apply_corrections(Edits([row]), write_corrections(
        tmp_path / "c.csv", proposal(presence_now="", decided_by="JJB")))
    assert presence(row)["intent"] == POPULATED


def test_decisions_are_read_without_case_or_spaces(tmp_path):
    path = tmp_path / "p.csv"
    row = proposal(decision=" Accept ", decided_by=" JJB ")
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, list(row))
        w.writeheader()
        w.writerow(row)
    assert signed.load_proposals(path)[0]["decision"] == "accept"
    assert signed.load_proposals(path)[0]["decided_by"] == "JJB"


def test_the_real_sheets_apply_to_the_real_stage():
    """All 1,539 corrections apply, then every proposal still finds the value it was read against."""
    if not STAGE.is_file():
        pytest.skip("data/v9_4/stage not built")
    e = Edits(load_jsonl(STAGE))
    assert signed.apply_corrections(e) == {
        "claimed_amount": 450, "date_filed": 600, "entity_name": 131, "insurer": 350, "intent": 8}
    proposals = signed.load_proposals()
    assert len(proposals) == 723
    assert signed.proposal_problems(proposals, e) == []
    signed.apply_proposals(e, proposals, preview=True)
    basis = Counter(c.basis for c in e.net_changes() if (c.document_id, c.field) in {
        (p["document_id"], p["field"]) for p in proposals if p["decision"] != "reject"})
    assert basis["rule"] == 0
    for row in e.rows:
        g = gt(row)
        if row["expected"] == "corporate_record" and "entity_name" in g:
            name = g["entity_name"]
            assert name in g["subject_matter"] and (not name or name in json.loads(g["keywords"]))
