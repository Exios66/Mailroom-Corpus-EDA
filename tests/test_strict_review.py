"""Strict label review: specs, prechecks, enforced verdicts, calibration and the spend guard.

No test calls the API: the sender is a fake that returns canned replies.
"""
from __future__ import annotations

import csv
import json

import pytest

from mailroom_eda.labeling import strict_review as sr
from mailroom_eda.labeling import verify
from mailroom_eda.labeling.spend import SpendError

CLAIM = """CLAIM DETERMINATION NOTICE
Insurer: Harbor Mutual Insurance Company
Insured party: Dana Q. Whitfield
Claim number: HM-2291-0045
Policy number: PX-77120
Date of loss: March 3, 2024
Date filed: March 9, 2024
Amount claimed: $12,450.00
Deductible applied: $500.00
The claim is approved subject to the deductible.
"""


def _row(doc_id: str = "DOC-1", text: str = CLAIM) -> dict:
    return {"document_id": doc_id, "expected": "insurance_claim", "expected_subclass": "property",
            "doc_text": text,
            "gt_fields": {"insurer": "Harbor Mutual Insurance Company", "insured_party": "Dana Q. Whitfield",
                          "claim_number": "HM-2291-0045", "policy_number": "PX-77120",
                          "date_of_loss": "2024-03-03", "date_filed": "2024-03-09",
                          "claimed_amount": "$12,450.00"}}


def _p(field: str, value, evidence: str, status: str = "present", cls: str = "insurance_claim") -> sr.Proposal:
    return sr.Proposal("DOC-1", cls, None, field, status, value, evidence)


def _review(pid: str, verdict: str = "accept", **checks) -> dict:
    base = {c: "pass" for c in sr.CHECKS}
    base["absence_justified"] = "n_a"
    base.update(checks)
    return {"proposal_id": pid, **base, "verdict": verdict, "reason": "the quote states it"}


class FakeSender:
    """Accepts gold values and rejects anything else; records every request."""

    def __init__(self, gold=None, model: str = sr.REVIEW_MODEL, stop: str = "end_turn") -> None:
        self.gold, self.model, self.stop, self.requests = gold or {}, model, stop, []

    def __call__(self, req):
        self.requests.append(req)
        text = req["messages"][0]["content"][1]["text"]
        reviews = []
        for chunk in text.split("<proposal id=\"")[1:]:
            pid = chunk.split("\"", 1)[0]
            field_name = chunk.split("Field: ", 1)[1].split(" ", 1)[0]
            value = json.loads(chunk.split("Value: ", 1)[1].split("\n", 1)[0])
            ok = self.gold.get(field_name) == value
            reviews.append(_review(pid, "accept" if ok else "reject",
                                   right_field="pass" if ok else "fail"))
        usage = {"input_tokens": 100, "output_tokens": 50, "cache_creation_input_tokens": 1000,
                 "cache_read_input_tokens": 0, **getattr(self, "usage", {})}
        return sr.Reply(json.dumps({"reviews": reviews}), self.model, self.stop, usage)


# ------------------------------------------------------------------ specifications

def test_spec_text_carries_type_vocabulary_absence_and_note():
    text = sr.spec_text("contract", "party_roles")
    assert "entity_list:free_text" in text and "licensor" in text and "'<text>: <role>'" in text
    assert "evidence_only" in text and "Silence (not_found) is never accepted" in text
    note = sr.spec_text("correspondence", "sender")
    assert "From: header or sign-off" in note


def test_spec_text_for_a_corporate_subclass_entity_says_what_it_means():
    snap = sr.dojo_snapshot()["corporate_subclass_schemas"]
    sub = next(iter(snap))
    ent = snap[sub]["entities"][0]
    text = sr.spec_text("corporate_record", ent["key"], sub)
    assert ent["description"] in text


def test_unknown_field_is_refused():
    with pytest.raises(KeyError):
        sr.field_spec("contract", "no_such_field")


# ------------------------------------------------------------------ prechecks

def test_precheck_passes_a_grounded_verbatim_value():
    idx = verify.DocIndex.build(CLAIM)
    assert sr.precheck(_p("claim_number", "HM-2291-0045", "Claim number: HM-2291-0045"), idx) == []


@pytest.mark.parametrize("proposal, problem", [
    (_p("claim_number", "HM-2291-0045", "Claim no. HM-2291-0045"), "not verbatim"),
    (_p("claim_number", "HM-9999", "Claim number: HM-2291-0045"), "not grounded"),
    (_p("claim_number", None, "", status="not_found"), "never_absent"),
])
def test_precheck_rejects_without_a_model_call(proposal, problem):
    assert any(problem in p for p in sr.precheck(proposal, verify.DocIndex.build(CLAIM)))


def test_precheck_refuses_silence_for_an_evidence_only_field():
    p = sr.Proposal("DOC-1", "contract", None, "document_name", "not_found", None, "")
    assert any("silence is not absence" in x for x in sr.precheck(p, verify.DocIndex.build("A contract.")))


# ------------------------------------------------------------------ enforced verdicts

def test_every_check_must_pass_for_an_accept():
    p = _p("insurer", "Harbor Mutual Insurance Company", "Insurer: Harbor Mutual Insurance Company")
    ok = sr.final_verdict(p, _review(p.proposal_id), served_model=sr.REVIEW_MODEL, stop_reason="end_turn")
    assert ok.verdict == "accept"
    bad = sr.final_verdict(p, _review(p.proposal_id, exact_and_complete="fail"),
                           served_model=sr.REVIEW_MODEL, stop_reason="end_turn")
    assert bad.verdict == "reject" and "exact_and_complete=fail" in bad.reasons


def test_an_accept_with_a_failed_check_is_still_a_reject():
    p = _p("insurer", "Harbor Mutual Insurance Company", "Insurer: Harbor Mutual Insurance Company")
    v = sr.final_verdict(p, _review(p.proposal_id, "accept", right_field="fail"),
                         served_model=sr.REVIEW_MODEL, stop_reason="end_turn")
    assert v.verdict == "reject"


def test_n_a_is_only_allowed_where_the_status_makes_it_moot():
    p = _p("insurer", "Harbor Mutual Insurance Company", "Insurer: Harbor Mutual Insurance Company")
    v = sr.final_verdict(p, _review(p.proposal_id, evidence_supports="n_a"),
                         served_model=sr.REVIEW_MODEL, stop_reason="end_turn")
    assert v.verdict == "reject"
    absent = _p("adjuster", None, "", status="not_found")
    review = _review(absent.proposal_id, evidence_supports="n_a", exact_and_complete="n_a", absence_justified="pass")
    assert sr.final_verdict(absent, review, served_model=sr.REVIEW_MODEL, stop_reason="end_turn").verdict == "accept"


@pytest.mark.parametrize("served, stop, review, why", [
    ("claude-opus-4-8", "end_turn", True, "not the calibrated reviewer"),
    (sr.REVIEW_MODEL, "refusal", True, "refusal"),
    (sr.REVIEW_MODEL, "max_tokens", True, "max_tokens"),
    (sr.REVIEW_MODEL, "end_turn", False, "no review returned"),
])
def test_fallbacks_refusals_truncations_and_missing_reviews_reject(served, stop, review, why):
    p = _p("insurer", "Harbor Mutual Insurance Company", "Insurer: Harbor Mutual Insurance Company")
    v = sr.final_verdict(p, _review(p.proposal_id) if review else None, served_model=served, stop_reason=stop)
    assert v.verdict == "reject" and any(why in r for r in v.reasons)


# ------------------------------------------------------------------ requests and spend

def test_request_uses_the_direct_api_shape_and_caches_the_document():
    req = sr.build_request(CLAIM, [_p("claim_number", "HM-2291-0045", "Claim number: HM-2291-0045")])
    assert req["model"] == "claude-opus-5-5" and "temperature" not in req and "thinking" not in req
    assert req["output_config"]["effort"] == "high"
    assert req["output_config"]["format"]["schema"] == sr.REVIEW_SCHEMA
    assert req["fallbacks"] == "default" and req["betas"] == [sr.FALLBACK_BETA]
    doc, ask = req["messages"][0]["content"]
    assert CLAIM in doc["text"] and doc["cache_control"] == {"type": "ephemeral"}
    assert "Field: claim_number" in ask["text"] and "HM-2291-0045" in ask["text"]


def test_precheck_failures_are_never_sent():
    send = FakeSender({"claim_number": "HM-2291-0045"})
    props = [_p("claim_number", "HM-2291-0045", "Claim number: HM-2291-0045"),
             _p("policy_number", "PX-0000", "Policy number: PX-77120")]
    verdicts, call = sr.review_document(CLAIM, props, send, sr.Spend(5.0, 60))
    assert call["sent"] == 1 and len(send.requests) == 1
    assert {v.field: v.verdict for v in verdicts} == {"claim_number": "accept", "policy_number": "reject"}
    assert call["cost_usd"] == pytest.approx(sr.cost_usd(sr.REVIEW_MODEL, send.requests and {
        "input_tokens": 100, "output_tokens": 50, "cache_creation_input_tokens": 1000}))


def test_the_cap_stops_a_request_before_it_is_sent():
    send = FakeSender()
    with pytest.raises(SpendError):
        sr.review_document(CLAIM, [_p("claim_number", "HM-2291-0045", "Claim number: HM-2291-0045")],
                           send, sr.Spend(0.01, 60))
    assert send.requests == []


def test_rounds_never_put_two_candidates_for_one_field_in_a_request():
    props = [_p("insurer", "Harbor Mutual Insurance Company", "x"), _p("insurer", "Harbor Mutual", "y"),
             _p("claim_number", "HM-2291-0045", "z")]
    batches = sr.rounds(props)
    assert len(batches) == 2 and all(len({p.field for p in b}) == len(b) for b in batches)
    assert sorted(p.proposal_id for b in batches for p in b) == sorted(p.proposal_id for p in props)


def test_the_key_comes_from_the_users_variables_and_the_session_base_url_is_ignored(monkeypatch):
    with pytest.raises(SpendError):
        sr.api_key({})
    assert sr.api_key({"ANTHROPIC_API_KEY": "b", "GYM_ANTHROPIC_API_KEY": "a"}) == "a"
    pytest.importorskip("anthropic")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://session-proxy.invalid")
    monkeypatch.setenv("GYM_ANTHROPIC_API_KEY", "sk-test")
    import anthropic

    seen = {}
    real = anthropic.Anthropic

    def spy(**kw):
        client = real(**kw)
        seen["base"] = str(client.base_url)
        return client
    monkeypatch.setattr(anthropic, "Anthropic", spy)
    sr.make_sender()
    assert seen["base"].rstrip("/") == sr.API_BASE_URL


# ------------------------------------------------------------------ calibration

def test_seeded_errors_pass_the_precheck_and_the_gold_does_too():
    row = _row()
    gold = sr.gold_proposals(row)
    seeds = sr.seeded_errors(row, gold)
    idx = verify.DocIndex.build(CLAIM)
    assert {g.field for g in gold} == set(row["gt_fields"])
    assert all(not sr.precheck(g, idx) for g in gold)
    kinds = {s.origin.split(":")[1] for s in seeds if not sr.precheck(s, idx)}
    assert {"truncated", "other_in_document", "swap_from_date_of_loss", "swap_from_insurer"} <= kinds
    assert all(s.expected == "reject" for s in seeds) and all(g.expected == "accept" for g in gold)


def test_a_reviewer_that_catches_seeds_and_keeps_gold_passes_the_gate(tmp_path, monkeypatch):
    monkeypatch.setitem(sr.GATE, "min_seeded", 5)
    monkeypatch.setitem(sr.GATE, "min_gold", 5)
    rows = [_row(f"DOC-{i}") for i in range(3)]
    docs = sr.calibration_set(rows, per_class=3)
    send = FakeSender(rows[0]["gt_fields"])
    verdicts = sr.run(docs, tmp_path, send=send, spend=sr.Spend(50.0, 600), initials="JJB")
    score = sr.score_calibration(verdicts)
    assert score["passed"] and score["seeded_error_catch_rate"] == 1.0 and score["gold_accept_rate"] == 1.0
    # a reviewer that accepts everything misses every seed
    lax = [sr.Verdict(**{**v.__dict__, "verdict": "accept"}) for v in verdicts]
    assert not sr.score_calibration(lax)["passed"]


def test_review_requires_a_passing_calibration_for_todays_prompt(tmp_path):
    path = tmp_path / "calibration.json"
    with pytest.raises(SpendError, match="no reviewer calibration"):
        sr.require_calibration(path)
    path.write_text(json.dumps({"prompt_sha256": sr.prompt_sha(), "score": {"passed": False}}))
    with pytest.raises(SpendError, match="did not pass"):
        sr.require_calibration(path)
    path.write_text(json.dumps({"prompt_sha256": "0" * 64, "score": {"passed": True}}))
    with pytest.raises(SpendError, match="changed since calibration"):
        sr.require_calibration(path)
    path.write_text(json.dumps({"prompt_sha256": sr.prompt_sha(), "score": {"passed": True}}))
    assert sr.require_calibration(path)["score"]["passed"]


# ------------------------------------------------------------------ campaign proposals and runs

def test_proposals_from_fields_csv(tmp_path):
    path = tmp_path / "chunk" / "fields.csv"
    path.parent.mkdir()
    cols = ["document_id", "doc_class", "subclass", "field", "decision", "model_a_value", "model_a_status",
            "model_a_evidence", "model_b_value", "model_b_status", "model_b_evidence"]
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerow({"document_id": "D1", "doc_class": "correspondence", "field": "sender", "decision": "accept",
                    "model_a_value": "Ann Lee", "model_a_status": "present", "model_a_evidence": "From: Ann Lee",
                    "model_b_value": "Ann Lee", "model_b_status": "present", "model_b_evidence": "From: Ann Lee"})
        w.writerow({"document_id": "D1", "doc_class": "correspondence", "field": "recipient", "decision": "adjudicate",
                    "model_a_value": "Bo Diaz", "model_a_status": "present", "model_a_evidence": "To: Bo Diaz",
                    "model_b_value": "", "model_b_status": "not_found", "model_b_evidence": ""})
        w.writerow({"document_id": "D1", "doc_class": "correspondence", "field": "urgency", "decision": "unlabeled",
                    "model_a_value": "", "model_a_status": "not_found"})
    props = sr.proposals_from_fields_csv(path)
    assert [(p.field, p.value, p.origin) for p in props] == [
        ("sender", "Ann Lee", "chunk:accept:model_a"), ("recipient", "Bo Diaz", "chunk:adjudicate:model_a")]


def test_a_rerun_resumes_and_sends_nothing_twice(tmp_path):
    row = _row()
    props = [_p("claim_number", "HM-2291-0045", "Claim number: HM-2291-0045")]
    send = FakeSender({"claim_number": "HM-2291-0045"})
    sr.run([(row, props)], tmp_path, send=send, spend=sr.Spend(5.0, 60), initials="JJB")
    again = sr.run([(row, props)], tmp_path, send=send, spend=sr.Spend(5.0, 60), initials="JJB")
    assert len(send.requests) == 1 and [v.verdict for v in again] == ["accept"]
    rec = json.loads((tmp_path / "verdicts.jsonl").read_text().splitlines()[0])
    assert rec["initials"] == "JJB" and rec["prompt_sha256"] == sr.prompt_sha()
    sr.write_csv(again, tmp_path / "strict_review.csv")
    assert "strict_verdict" in (tmp_path / "strict_review.csv").read_text()


def test_plan_only_spends_nothing(tmp_path, monkeypatch, capsys):
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "ground_truth_hardened.jsonl").write_text(json.dumps(_row()) + "\n")
    monkeypatch.setattr(sr, "make_sender", lambda *a, **k: pytest.fail("plan-only must not build a client"))
    assert sr.main(["calibrate", "--stage", str(stage), "--out", str(tmp_path / "o"), "--plan-only"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["requests"] >= 1 and out["typical_usd"] > 0 and not (tmp_path / "o").exists()


def test_a_paid_run_needs_initials_and_a_cap(tmp_path, monkeypatch, capsys):
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "ground_truth_hardened.jsonl").write_text(json.dumps(_row()) + "\n")
    monkeypatch.setattr(sr, "make_sender", lambda *a, **k: pytest.fail("refused runs must not build a client"))
    assert sr.main(["calibrate", "--stage", str(stage), "--out", str(tmp_path / "o")]) == 2
    assert "initials" in capsys.readouterr().err


def test_workers_review_documents_concurrently_and_the_cap_still_holds(tmp_path):
    rows = [_row(f"DOC-{i}") for i in range(6)]
    docs = [(r, [sr.Proposal(r["document_id"], "insurance_claim", None, "claim_number", "present",
                             "HM-2291-0045", "Claim number: HM-2291-0045")]) for r in rows]
    send = FakeSender({"claim_number": "HM-2291-0045"})
    send.usage = {"output_tokens": sr.MAX_TOKENS}  # each reply bills most of its worst case
    worst = sr.worst_case_usd(sr.build_request(CLAIM, docs[0][1]))
    spend = sr.Spend(worst * 2.5, 600)  # room for about three replies, not six
    with pytest.raises(SpendError):
        sr.run(docs, tmp_path, send=send, spend=spend, initials="JJB", workers=3)
    done = sr.load_verdicts(tmp_path)
    assert len(done) == len(send.requests) and spend.spent_usd <= spend.cap_usd
    assert spend.in_flight_usd == 0
    # a resume with more budget finishes the rest and pays for nothing twice
    send.usage = {}
    sr.run(docs, tmp_path, send=send, spend=sr.Spend(50.0, 600), initials="JJB", workers=3)
    assert len(send.requests) == 6 and len(sr.load_verdicts(tmp_path)) == 6


def test_a_failed_request_releases_its_reservation():
    def boom(_req):
        raise RuntimeError("network down")
    spend = sr.Spend(5.0, 60)
    with pytest.raises(RuntimeError):
        sr.review_document(CLAIM, [_p("claim_number", "HM-2291-0045", "Claim number: HM-2291-0045")], boom, spend)
    assert spend.in_flight_usd == 0 and spend.spent_usd == 0 and spend.calls == 0
