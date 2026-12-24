"""Offline synthetic packets, receipts, checkpoint mocks and loopback HTTP checks."""
from __future__ import annotations

import copy
import hashlib
import http.client
import json
import os
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from mailroom_eda.labeling import checkpoint, registry, review_page, runner
from mailroom_eda.labeling import review_portal as portal
from mailroom_eda.labeling.review_packet import DECISION_KEY

TIME = "2026-11-07T12:00:00+00:00"
TEXT = "Example LLC\nJurisdiction: Delaware\nDate of Report: 2026-02-25\n"


def record(field="entity_name", value="Example LLC", *, doc="D1", text=TEXT, **extra):
    return {"document_id": doc, "field": field, "filename": "synthetic.txt",
            "doc_class": "corporate_record", "subclass": "articles_of_incorporation", "split": "train",
            "candidate_labels": value, "candidate_status": "source_checks_passed",
            "document_sha256": hashlib.sha256(text.encode()).hexdigest(), "full_document_text": text,
            "evidence": [], **extra}


def write_packet(path, records, **extra):
    packet = {"schema": review_page.PACKET_SCHEMA, "records": records, "decision_key": DECISION_KEY,
              "packet_id": review_page.packet_id(records), **extra}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(packet), encoding="utf-8")
    return packet


@pytest.fixture
def env(tmp_path, monkeypatch):
    campaigns = tmp_path / "campaigns"
    folder = campaigns / "test"
    folder.mkdir(parents=True)
    campaign = {"name": "test", "chunks": [
        {"id": "9a", "task": "corporate", "set": "pilot"},
        {"id": "9b", "task": "corporate", "set": "remainder", "needs": ["9a"]}], "steps": []}
    # JSON is a YAML subset; tests never write actual campaign files.
    (folder / "campaign.yaml").write_text(json.dumps(campaign))
    monkeypatch.setattr(registry, "CAMPAIGNS_DIR", campaigns)
    monkeypatch.setattr(runner, "DEFAULT_STAGE", tmp_path / "missing-stage")
    root = tmp_path / "labels"
    out = root / "review_bundle" / "portal"
    source = root / "review_bundle" / "corporate" / "sample-review-data.json"
    write_packet(source, [record(), record("jurisdiction", "Delaware")])
    return SimpleNamespace(root=root, out=out, source=source, campaigns=folder,
                           app=portal.ReviewPortal(root, out, campaign="test"))


def returned(data, *decisions, at=TIME):
    targets = {(r["document_id"], r["field"]): r for r in data["records"]}
    rows = []
    for field, code, corrected in decisions:
        key = ("D1", field)
        rows.append({"document_id": key[0], "field": field,
                     "document_sha256": targets[key]["document_sha256"], "decision": code,
                     "corrected_labels_json": json.dumps(corrected) if code == "CORRECT" else "",
                     "reviewer_initials": "AB" if code != "NOT_REVIEWED" else "",
                     "reviewer_notes": "Synthetic test decision", "updated_at": at})
    return {"schema": review_page.RETURN_SCHEMA, "packet_id": data["packet_id"],
            "state_revision": data["state_revision"], "exported_at": at, "decisions": rows,
            "history": [{"document_id": d["document_id"], "field": d["field"],
                          "at": at, "before": {}, "after": copy.deepcopy(d)} for d in rows]}


def states(data):
    return {r["field"]: r["status"] for r in data["review_states"]}


def test_agent_contract_lists_schema_routes_and_perlabel_rule(env):
    """One machine-readable page tells an agent how to read the packet and save decisions."""
    contract = env.app.agent_contract()
    assert contract["schema"] == "mailroom-review-agent-contract/v1"
    assert contract["packet_schema"] == review_page.PACKET_SCHEMA
    assert contract["return_schema"] == review_page.RETURN_SCHEMA
    assert contract["decision_key"] == DECISION_KEY
    assert set(contract["read"]) == {"packet", "revision_queue"}
    assert set(contract["write"]) == {"save_decisions", "checkpoint_confirmed"}
    all_rules = " ".join(contract["rules"])
    assert "CORRECT" in all_rules and "candidate_labels" in all_rules and "kept labels" in all_rules
    assert "state_revision" in all_rules and "409" in all_rules
    assert "never publishes" in all_rules


def test_correct_can_drop_a_single_label_item(env):
    """Per-label keep/drop rides the CORRECT contract as the array of kept labels."""
    text = ("COVERAGE DETERMINATION: APPROVED - this claim has been adjudicated and paid.\n"
            "Date of Report: 2026-02-25\n")
    items = ["Coverage Determination: COVERAGE DETERMINATION: APPROVED - this claim has been adjudicated and paid.",
             "Timely Notice: Date of Report: 2026-02-25",
             "Deductible: invented wrong line"]
    write_packet(env.source, [record("claim_checklist", items, text=text,
                                     doc_class="insurance_claim", subclass="property")])
    assert states(env.app.save(returned(env.app.data(),
                                        ("claim_checklist", "CORRECT", [items[0], items[1]])))["data"])["claim_checklist"] == "human_confirmed"
    receipt = next(iter(env.app.returns.glob("review-*.json"))).read_text()
    row = json.loads(receipt)["decisions"][0]
    assert row["decision"] == "CORRECT"
    assert json.loads(row["corrected_labels_json"]) == [items[0], items[1]]


def test_slim_save_returns_state_without_the_records(env):
    """A save with slim:true answers the page with review state only; the receipt stays canonical."""
    data = env.app.data()
    body = returned(data, ("entity_name", "ACCEPT", None))
    body["slim"] = True
    result = env.app.save(body)
    assert "records" not in result["data"] and "document_texts" not in result["data"]
    assert result["data"]["state_revision"] and result["data"]["review_states"]
    assert result["data"]["saved_decisions"][0]["field"] == "entity_name"
    receipt = json.loads(next(iter(env.app.returns.glob("review-*.json"))).read_text())
    assert "slim" not in receipt


def test_save_logs_model_attribution_and_manual_verification(env):
    """The decision journal keeps which model(s) the reviewer verified and whether the
    human verified a source-check-blocked candidate themselves."""
    # Attribution is only accepted for a model that actually ran on the target (b142a2e).
    runs = [{"model": "synthetic/model-a", "pass": 1, "value": "Example LLC"}]
    write_packet(env.source, [record(model_outputs=runs), record("jurisdiction", "Delaware")])
    data = env.app.data()
    body = returned(data, ("entity_name", "ACCEPT", None))
    body["decisions"][0].update(verified_models=["synthetic/model-a"],
                                manual_source_verification=True)
    body["history"][0]["after"] = copy.deepcopy(body["decisions"][0])
    env.app.save(body)
    event = json.loads((env.out / "confirmed-fields.jsonl").read_text().splitlines()[-1])
    assert event["verified_models"] == ["synthetic/model-a"]
    assert event["manual_source_verification"] is True
    assert event["human_confirmed"] is True


def test_a_slim_save_returns_the_live_revision_queue(env):
    """The page's post-save state carries the production queue, so it is not stale."""
    write_packet(env.source, [record(source_dataset="Lucius-Morningstar/mailroom-dataset",
                                     source_revision="7fd99b40")])
    body = returned(env.app.data(), ("entity_name", "ACCEPT", None))
    body["slim"] = True
    queue = env.app.save(body)["data"]["revision_queue"]
    assert [(q["field"], q["source_revision"]) for q in queue] == [("entity_name", "7fd99b40")]
    assert queue[0]["deployment_status"].startswith("pending v10")
    assert env.app.state()["revision_queue"] == queue


def test_a_failed_checkpoint_does_not_invalidate_the_review_state(env, monkeypatch):
    """A failed backup is audit history, not review state: open pages may still save."""
    write_packet(env.source, [record(), record("jurisdiction", "Delaware")])
    env.app.hf_checkpoint = True
    env.app.save(returned(env.app.data(), ("entity_name", "ACCEPT", None)))
    data = env.app.state()
    before = data["state_revision"]

    def down(*args, **kwargs):
        raise OSError("synthetic Hub outage")

    monkeypatch.setattr(checkpoint, "checkpoint", down)
    result = env.app.checkpoint(data["packet_id"], api=object())
    assert result["verified"] is False
    assert '"verified":false' in (env.out / "checkpoints.jsonl").read_text()
    assert env.app.state()["state_revision"] == before
    assert env.app.save(returned(env.app.data(), ("jurisdiction", "ACCEPT", None)))["receipt_id"]


def test_collector_finished_packets_only_cache_and_auto_refresh(env, monkeypatch):
    (env.root / "raw").mkdir()
    (env.root / "raw" / "fields.csv").write_text("torn,raw,not_ready")
    (env.root / "raw" / "calls.jsonl").write_text("not JSON")
    first = env.app.data()
    write_packet(env.out / "must-ignore-review-data.json", [record(doc="OWN-OUTPUT")])
    reads = []
    original = portal._read
    monkeypatch.setattr(portal, "_read", lambda path: (reads.append(path), original(path))[1])
    assert env.app.data()["packet_id"] == first["packet_id"]
    assert env.source not in reads
    write_packet(env.root / "future" / "batch-review-data.json", [record(doc="D2")])
    updated = env.app.data()
    assert len(updated["records"]) == 3 and updated["packet_id"] != first["packet_id"]
    assert updated["tracker"]["loaded_target_fields"] == 3


def test_saved_decision_and_history_survive_server_restart(env):
    submission = returned(env.app.data(), ("entity_name", "ACCEPT", None))
    env.app.save(submission)
    restored = portal.ReviewPortal(env.root, env.out, campaign="test").data()
    assert restored["saved_decisions"] == submission["decisions"]
    assert restored["saved_history"] == submission["history"]
    assert restored["tracker"]["remaining_loaded_fields"] == 1
    assert restored["tracker"]["campaign_complete"] is False
    assert all(t["status"] != "approved" for t in restored["tracker"]["tasks"])


def test_private_restore_origin_visible_in_tracker(env):
    origin = {"repo": checkpoint.STAGING_REPO, "revision": "a" * 40,
              "status": "byte-verified private restore"}
    (env.root / "review-source.json").write_text(json.dumps(origin))
    assert env.app.data()["tracker"]["private_source"] == origin


def test_production_confirmation_enters_source_bound_v10_queue(env):
    write_packet(env.source, [record(source_dataset="Lucius-Morningstar/mailroom-dataset",
                                    source_revision="a" * 40)])
    env.app.save(returned(env.app.data(), ("entity_name", "ACCEPT", None)))
    queue = env.app.data()["revision_queue"]
    assert len(queue) == 1
    assert queue[0]["source_revision"] == "a" * 40
    assert queue[0]["split"] == "train" and queue[0]["value"] == "Example LLC"
    assert queue[0]["status"] == "human_confirmed"
    assert queue[0]["deployment_status"] == "pending v10 gates; production unchanged"
    env.app.save(returned(env.app.data(), ("entity_name", "REJECT", None)))
    assert env.app.data()["revision_queue"] == []


def test_packet_selection_survives_restored_mtimes_with_explicit_provenance(env):
    newer = env.root / "z" / "second-review-data.json"
    value = record("entity_name", "Example LLC", review_note="new batch")
    write_packet(newer, [value], source_revision="private-test-revision")
    os.utime(env.source, ns=(100, 100))
    os.utime(newer, ns=(100, 100))
    data = env.app.data()
    found = next(r for r in data["records"] if r["field"] == "entity_name")
    assert found["review_note"] == "new batch"
    assert found["portal_provenance"]["selected"]["path"] == "z/second-review-data.json"
    assert len(found["portal_provenance"]["superseded"]) == 1
    assert data["tracker"]["source_revisions"] == ["private-test-revision"]
    os.utime(env.source, ns=(99999, 99999))
    assert env.app.data()["packet_id"] == data["packet_id"]


def test_mixed_source_versions_across_fields_fail_closed(env):
    write_packet(env.root / "z-new-review-data.json", [record("jurisdiction", "Delaware", text=TEXT + "changed")])
    os.utime(env.source, ns=(100, 100))
    with pytest.raises(ValueError, match="mixed source text"):
        env.app.data()


def test_corrupt_finished_packet_is_not_silently_used_as_ready(env):
    env.source.write_text("{torn")
    with pytest.raises(ValueError):
        env.app.data()


def test_one_of_two_fields_confirmation_is_durable_not_document_or_campaign_complete(env):
    request = returned(env.app.data(), ("entity_name", "ACCEPT", None))
    saved = env.app.save(request)
    assert saved["changed_fields"] == 1
    assert states(saved["data"]) == {"entity_name": "human_confirmed", "jurisdiction": "awaiting_review"}
    assert saved["data"]["documents"][0]["loaded_targets_complete"] is False
    assert saved["data"]["tracker"]["campaign_complete"] is False
    journal = portal._lines(env.app.journal)
    assert len(journal) == 1 and journal[0]["field"] == "entity_name" and journal[0]["value"] == "Example LLC"
    assert journal[0]["reviewer"] == "AB" and journal[0]["server_received_at"]
    assert journal[0]["receipt_sha256"] == saved["receipt_id"]
    restarted = portal.ReviewPortal(env.root, env.out, campaign="test")
    assert states(restarted.data()) == states(saved["data"])
    assert list(env.app.returns.glob("review-*.json"))


def test_receipt_idempotency_and_defaults_do_not_erase_prior_confirmation(env):
    request = returned(env.app.data(), ("entity_name", "ACCEPT", None))
    first = env.app.save(request)
    assert env.app.save(request)["changed_fields"] == 0
    assert len(portal._lines(env.app.journal)) == 1
    defaults = returned(first["data"], ("entity_name", "NOT_REVIEWED", None))
    result = env.app.save(defaults)
    assert result["changed_fields"] == 0
    assert states(result["data"])["entity_name"] == "human_confirmed"


@pytest.mark.parametrize("legacy", [False, True])
def test_timestamp_only_resave_creates_no_event_or_receipt(env, legacy):
    env.app.save(returned(env.app.data(), ("entity_name", "ACCEPT", None)))
    if legacy:
        events = portal._lines(env.app.journal)
        del events[0]["content_sha256"]
        env.app.journal.write_text(json.dumps(events[0]) + "\n")
    before = env.app.journal.read_bytes()
    receipts = set(env.app.returns.glob("review-*.json"))
    request = returned(env.app.data(), ("entity_name", "ACCEPT", None),
                       at="2026-11-08T12:00:00+00:00")
    assert env.app.save(request)["changed_fields"] == 0
    assert env.app.journal.read_bytes() == before
    assert set(env.app.returns.glob("review-*.json")) == receipts
    request["decisions"][0]["reviewer_notes"] = "Rechecked source evidence."
    request["history"][-1]["after"] = copy.deepcopy(request["decisions"][0])
    assert env.app.save(request)["changed_fields"] == 1
    assert len(portal._lines(env.app.journal)) == 2


@pytest.mark.parametrize("code", ["REJECT", "NEEDS_SOURCE"])
def test_explicit_rejection_supersedes_confirmation_without_losing_history(env, code):
    first = env.app.save(returned(env.app.data(), ("entity_name", "ACCEPT", None)))
    latest = env.app.save(returned(first["data"], ("entity_name", code, None)))
    assert states(latest["data"])["entity_name"] == "changes_requested"
    assert [e["human_confirmed"] for e in portal._lines(env.app.journal)] == [True, False]


def test_source_or_candidate_change_invalidates_confirmation_and_stale_tabs(env):
    initial = env.app.data()
    request = returned(initial, ("entity_name", "ACCEPT", None))
    env.app.save(request)
    with pytest.raises(portal.Conflict, match="another tab"):
        env.app.save(returned(initial, ("jurisdiction", "ACCEPT", None)))
    write_packet(env.source, [record(review_note="new candidate audit"), record("jurisdiction", "Delaware")])
    refreshed = env.app.data()
    assert states(refreshed)["entity_name"] == "awaiting_review"
    assert next(s for s in refreshed["review_states"] if s["field"] == "entity_name")["stale_confirmation"]
    with pytest.raises(portal.Conflict, match="packet changed"):
        env.app.save(request)


def test_only_validated_source_grounded_confirmations_are_written(env):
    write_packet(env.source, [record("entity_name", "INVENTED NAME")])
    with pytest.raises(ValueError, match="not grounded"):
        env.app.save(returned(env.app.data(), ("entity_name", "ACCEPT", None)))
    assert not env.app.journal.exists()
    assert not list(env.app.returns.glob("review-*.json"))


def test_checklist_correction_is_source_checked_not_just_json_shaped(env):
    text = "Date of Report: 2026-02-25\n"
    r = record("claim_checklist", ["Timely Notice: " + text.strip()], text=text,
               doc_class="insurance_claim", subclass="property")
    write_packet(env.source, [r])
    bad = returned(env.app.data(), ("claim_checklist", "CORRECT", ["Timely Notice: invented"]))
    with pytest.raises(ValueError, match="source checks failed"):
        env.app.save(bad)
    good = returned(env.app.data(), ("claim_checklist", "CORRECT", ["Timely Notice: " + text.strip()]))
    assert states(env.app.save(good)["data"])["claim_checklist"] == "human_confirmed"


def test_proposal_review_retains_receipt_but_never_confirms_gold_or_schema(env):
    proposal = record("v10_subclass", "governance_record", split="unassigned",
                      eligible_for_gold=False, schema_alignment="proposal_only_not_pinned")
    write_packet(env.source, [proposal])
    # the page cannot read the registry, so the state says which targets bypass value checks
    assert [s["schema_blocked"] for s in env.app.data()["review_states"]] == [True]
    result = env.app.save(returned(env.app.data(), ("v10_subclass", "ACCEPT", None)))
    assert states(result["data"])["v10_subclass"] == "reviewed_needs_schema"
    assert result["data"]["tracker"]["reviewed_needs_schema_fields"] == 1
    assert result["data"]["tracker"]["human_confirmed_fields"] == 0
    event = portal._lines(env.app.journal)[0]
    assert event["value"] == "governance_record" and event["human_confirmed"] is False
    assert len(list(env.app.returns.glob("review-*.json"))) == 1


def test_documented_null_absence_allowed_but_never_absent_field_refused(env):
    write_packet(env.source, [record("jurisdiction", None, candidate_presence="schema_documented_absence")])
    assert [s["schema_blocked"] for s in env.app.data()["review_states"]] == [False]
    assert states(env.app.save(returned(env.app.data(), ("jurisdiction", "ACCEPT", None)))["data"])["jurisdiction"] == "human_confirmed"
    write_packet(env.source, [record("record_type", None, candidate_presence="schema_documented_absence")])
    with pytest.raises(ValueError, match="absence-permitting"):
        env.app.save(returned(env.app.data(), ("record_type", "ACCEPT", None)))


def test_checkpoint_disabled_and_failed_verification_keep_local_confirmations(env, monkeypatch):
    result = env.app.save(returned(env.app.data(), ("entity_name", "ACCEPT", None)))
    with pytest.raises(PermissionError):
        env.app.checkpoint(result["data"]["packet_id"])
    env.app.hf_checkpoint = True
    monkeypatch.setattr(checkpoint, "checkpoint", lambda *a, **k: {"verified": False})
    failed = env.app.checkpoint(result["data"]["packet_id"], api=object())
    assert failed["verified"] is False and failed["pending_fields"] == 1
    assert states(env.app.data())["entity_name"] == "human_confirmed"


def test_local_mirror_failure_never_blocks_the_private_checkpoint(env, monkeypatch):
    env.app.hf_checkpoint = True
    env.app.local_backup = env.root / "staging-mirror"
    saved = env.app.save(returned(env.app.data(), ("entity_name", "ACCEPT", None)))

    def refuse(*args, **kwargs):
        raise ValueError("already reviewed in an earlier backup: D1")

    monkeypatch.setattr(portal.local_backup, "backup", refuse)
    monkeypatch.setattr(checkpoint, "checkpoint",
                        lambda *a, **k: {"repo": checkpoint.STAGING_REPO, "files": 1,
                                         "verified": True, "revision": "fake-revision"})
    receipt = env.app.checkpoint(saved["data"]["packet_id"], api=object())
    assert receipt["verified"] is True and receipt["revision"] == "fake-revision"
    assert receipt["local_backup"] is None
    assert "already reviewed" in receipt["local_backup_error"]


def test_verified_checkpoint_and_restore_into_clean_root_replay_per_field_state(env, tmp_path, monkeypatch):
    env.app.hf_checkpoint = True
    saved = env.app.save(returned(env.app.data(), ("entity_name", "ACCEPT", None)))
    staged = tmp_path / "mock-private-hub"
    snapshots = {}

    def fake_checkpoint(root, approvals, message, **kwargs):
        assert root == env.root and "explicit human" in message
        snapshots.update(checkpoint.stage(root, approvals, staged))
        return {"repo": checkpoint.STAGING_REPO, "files": len(snapshots), "verified": True,
                "revision": "fake-private-revision"}

    monkeypatch.setattr(checkpoint, "checkpoint", fake_checkpoint)
    result = env.app.checkpoint(saved["data"]["packet_id"], api=object())
    assert result["verified"] and result["revision"] == "fake-private-revision"
    assert states(env.app.data())["entity_name"] == "checkpointed"
    restarted = portal.ReviewPortal(env.root, env.out, campaign="test", hf_checkpoint=True)
    assert states(restarted.data())["entity_name"] == "checkpointed"
    # The verified receipt is appended AFTER upload, so a clean Hub-only restore
    # honestly recovers human_confirmed until that receipt is itself checkpointed.
    clean = tmp_path / "restored-labels"
    fake_api = SimpleNamespace(
        repo_info=lambda **kw: SimpleNamespace(private=True, sha="a" * 40),
        list_repo_tree=lambda **kw: [SimpleNamespace(path=p, blob_id=checkpoint.git_blob_sha(f.read_bytes()))
                                    for p, f in snapshots.items()])
    def download(api, repo, path, dest, *, revision):
        assert revision == "a" * 40
        return snapshots[path]
    monkeypatch.setattr(checkpoint.hf_interface, "download_file", download)
    checkpoint.restore(clean, api=fake_api)
    restored = portal.ReviewPortal(clean, clean / "review_bundle" / "portal", campaign="test")
    assert states(restored.data()) == {"entity_name": "human_confirmed", "jurisdiction": "awaiting_review"}
    assert len(list(restored.returns.glob("review-*.json"))) == 1
    assert portal._lines(restored.journal)[0]["value"] == "Example LLC"


def test_legacy_decision_resent_with_page_defaults_keeps_its_checkpoint(env, monkeypatch):
    """An older receipt lacks verified_outputs / manual_source_verification. The page re-sends
    that decision with those fields at their defaults on every Save; that is no change, so the
    field keeps its event and its checkpoint. A real edit still makes a new event."""
    env.app.hf_checkpoint = True
    legacy = env.app.save(returned(env.app.data(), ("entity_name", "ACCEPT", None)))
    assert "verified_outputs" not in json.loads(
        (env.app.returns / f"review-{legacy['receipt_id']}.json").read_text())["decisions"][0]
    staged = env.root.parent / "mock-private-hub"
    monkeypatch.setattr(checkpoint, "checkpoint", lambda root, approvals, message, **kw: {
        "repo": checkpoint.STAGING_REPO, "files": len(checkpoint.stage(root, approvals, staged)),
        "verified": True, "revision": "fake-private-revision"})
    assert env.app.checkpoint(legacy["data"]["packet_id"], api=object())["verified"]
    assert states(env.app.data())["entity_name"] == "checkpointed"

    def page_save(notes):
        body = returned(env.app.data(), ("entity_name", "ACCEPT", None), ("jurisdiction", "ACCEPT", None),
                        at="2026-12-24T00:00:00Z")
        for d in body["decisions"]:
            d.update(verified_models=[], verified_outputs=[], manual_source_verification=False)
            if d["field"] == "jurisdiction":
                d["reviewer_notes"] = notes
        for h in body["history"]:
            h["after"] = copy.deepcopy(next(d for d in body["decisions"] if d["field"] == h["field"]))
        return env.app.save(body)

    # change detection uses stored hashes only: no save below may read a prior receipt (that
    # path is kept for events stored before content_sha256)
    def no_read(*_):
        raise AssertionError("change detection read a receipt")
    monkeypatch.setattr(portal.ReviewPortal, "_receipt_decision", no_read)
    before = len(portal._lines(env.app.journal))
    result = page_save("Jurisdiction checked")
    assert result["changed_fields"] == 1  # only the new target
    assert len(portal._lines(env.app.journal)) == before + 1
    assert states(result["data"]) == {"entity_name": "checkpointed", "jurisdiction": "human_confirmed"}
    # a decision that really changed still gets its event
    edited = returned(env.app.data(), ("entity_name", "ACCEPT", None))
    edited["decisions"][0]["reviewer_notes"] = edited["history"][0]["after"]["reviewer_notes"] = "Re-read"
    assert env.app.save(edited)["changed_fields"] == 1
    assert states(env.app.data())["entity_name"] == "human_confirmed"
    assert env.app.save(returned(env.app.data(), ("entity_name", "REJECT", None)))["changed_fields"] == 1
    assert page_save("Jurisdiction checked")["changed_fields"] == 1  # entity_name REJECT -> ACCEPT
    assert page_save("Jurisdiction checked")["changed_fields"] == 0  # resent unchanged
    # the other direction: an API caller leaves out the defaults the stored decision carried
    bare = returned(env.app.data(), ("entity_name", "ACCEPT", None), ("jurisdiction", "ACCEPT", None),
                    at="2026-12-25T00:00:00Z")
    for d in bare["decisions"]:
        if d["field"] == "jurisdiction":
            d["reviewer_notes"] = "Jurisdiction checked"
    for h in bare["history"]:
        h["after"] = copy.deepcopy(next(d for d in bare["decisions"] if d["field"] == h["field"]))
    assert env.app.save(bare)["changed_fields"] == 0


def test_source_change_during_checkpoint_never_marks_stale_fields_checkpointed(env, monkeypatch):
    env.app.hf_checkpoint = True
    saved = env.app.save(returned(env.app.data(), ("entity_name", "ACCEPT", None)))

    def changed(*args, **kwargs):
        write_packet(env.source, [record(review_note="new source audit"), record("jurisdiction", "Delaware")])
        return {"verified": True, "repo": checkpoint.STAGING_REPO, "files": 1, "revision": "mock-revision"}

    monkeypatch.setattr(checkpoint, "checkpoint", changed)
    assert env.app.checkpoint(saved["data"]["packet_id"], api=object())["verified"] is False
    assert states(env.app.data())["entity_name"] == "awaiting_review"


def test_tracker_uses_real_inventory_gates_and_approvals_not_loaded_sample(env, tmp_path):
    stage = tmp_path / "stage"
    stage.mkdir()
    inventory = [{"document_id": f"C{i}", "filename": f"{i}.txt", "expected": "corporate_record",
                  "expected_subclass": "articles_of_incorporation", "doc_text": TEXT, "gt_fields": {}}
                 for i in range(10)]
    (stage / "ground_truth_hardened.jsonl").write_text("\n".join(json.dumps(r) for r in inventory))
    env.app.stage = stage
    write_packet(env.source, [record(doc="C0")])
    gate = env.root / "9a_corporate-pilot" / "gate.json"
    gate.parent.mkdir()
    gate.write_text(json.dumps({"passed": True}))
    tracker = env.app.data()["tracker"]
    first, second = tracker["tasks"]
    assert first["status"] == "gate_passed_unapproved" and second["status"] == "blocked"
    assert first["documents_total"] == 3 and second["documents_total"] == 7
    assert first["reviewed"] == 0 and tracker["loaded_target_fields"] == 1
    assert not tracker["campaign_complete"]
    (env.campaigns / "approved.yaml").write_text(json.dumps({"approved": [
        {"chunk": "9a", "task": "corporate", "arm": None, "approved_by": "TEST"}]}))
    next_tasks = env.app.data()["tracker"]["tasks"]
    assert next_tasks[0]["status"] == "approved" and next_tasks[0]["approved_by"] == "TEST"
    assert next_tasks[1]["status"] == "pending"


@contextmanager
def http_server(app):
    server = portal.make_server(app, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def request(server, method, path, body=None, **headers):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    headers.setdefault("Origin", f"http://127.0.0.1:{server.server_port}")
    headers.setdefault("Content-Type", "application/json")
    connection.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=headers)
    response = connection.getresponse()
    data = response.read()
    result = response.status, data, dict(response.getheaders())
    connection.close()
    return result


def test_http_routes_same_origin_security_conflicts_and_limits(env):
    with http_server(env.app) as server:
        assert server.server_address[0] == "127.0.0.1"
        status, body, headers = request(server, "GET", "/review-data.json")
        assert status == 200 and headers["Cache-Control"] == "no-store"
        data = json.loads(body)
        payload = returned(data, ("entity_name", "ACCEPT", None))
        assert request(server, "POST", "/api/reviews", payload, Origin="https://evil.invalid")[0] == 403
        assert request(server, "POST", "/api/reviews", payload, Host="evil.invalid")[0] == 403
        assert request(server, "POST", "/api/reviews", payload, **{"Content-Type": "text/plain"})[0] == 415
        assert request(server, "POST", "/api/unknown", payload)[0] == 404
        assert request(server, "GET", "/../confirmed-fields.jsonl")[0] == 404
        assert request(server, "POST", "/api/reviews", payload, **{"Content-Length": str(portal.MAX_BODY + 1)})[0] == 413
        assert request(server, "POST", "/api/reviews", payload)[0] == 200
        stale = returned(data, ("jurisdiction", "ACCEPT", None))
        assert request(server, "POST", "/api/reviews", stale)[0] == 409
        assert request(server, "POST", "/api/checkpoint", {"packet_id": data["packet_id"], "confirm": False})[0] == 400
        assert request(server, "POST", "/api/checkpoint", {"packet_id": data["packet_id"], "confirm": True})[0] == 403


def test_symlink_output_state_rejected_and_output_must_stay_private_root(env, tmp_path):
    with pytest.raises(ValueError, match="subfolder"):
        portal.ReviewPortal(env.root, tmp_path / "elsewhere", campaign="test")
    outside = tmp_path / "outside.jsonl"
    outside.write_text("")
    env.app.journal.symlink_to(outside)
    with pytest.raises(ValueError, match="symlinks"):
        env.app.data()


def test_unexpected_handler_error_still_answers_json_500(env, monkeypatch):
    def boom(_value):
        raise TypeError("synthetic malformed decision")
    monkeypatch.setattr(env.app, "save", boom)
    with http_server(env.app) as server:
        status, body, _ = request(server, "POST", "/api/reviews", {"decisions": [1]})
        assert status == 500 and json.loads(body) == {"error": "internal error; see the portal log"}


def test_tracker_subclass_chunks_count_by_expected_subclass(env, tmp_path):
    campaign = {"name": "test", "chunks": [
        {"id": "9b", "task": "corporate", "set": "all", "subclass": ["bylaws"]},
        {"id": "9c", "task": "corporate", "set": "all", "subclass": "articles_of_incorporation"}], "steps": []}
    (env.campaigns / "campaign.yaml").write_text(json.dumps(campaign))
    stage = tmp_path / "stage"
    stage.mkdir()
    subs = ["bylaws", "bylaws", "articles_of_incorporation"]
    inventory = [{"document_id": f"C{i}", "filename": f"{i}.txt", "expected": "corporate_record",
                  "expected_subclass": s, "doc_text": TEXT, "gt_fields": {}} for i, s in enumerate(subs)]
    (stage / "ground_truth_hardened.jsonl").write_text("\n".join(json.dumps(r) for r in inventory))
    env.app.stage = stage
    totals = [t["documents_total"] for t in env.app.data()["tracker"]["tasks"]]
    assert totals == [2, 1]  # a list filter matches expected_subclass, not a missing "subclass" key


def test_public_insurance_fallback_only_when_no_packets(tmp_path):
    calls = []

    def export(root, **kwargs):
        calls.append((root, kwargs))
        return write_packet(root / "production-review-data.json", [record()]) and root / "production-review-data.json"

    root, out = tmp_path / "labels", tmp_path / "labels" / "review_bundle" / "portal"
    out.mkdir(parents=True)
    # A packet inside the portal output is not a labeling packet.
    write_packet(out / "cached-review-data.json", [record()])
    written = portal.ensure_public_fallback(root, out, revision="v9.3", per_subclass=3, export=export)
    assert written == root / portal.PUBLIC_FALLBACK_DIR / "production-review-data.json"
    assert calls == [(root / portal.PUBLIC_FALLBACK_DIR,
                      {"revision": "v9.3", "doc_class": "insurance_claim", "per_subclass": 3})]
    assert portal.ensure_public_fallback(root, out, export=export) is None
    assert len(calls) == 1
    assert portal.ReviewPortal(root, out, campaign="test")._collect()["records"]


def test_existing_labeling_packets_suppress_the_fallback(env):
    def export(*args, **kwargs):
        raise AssertionError("must not download when labeling packets exist")
    assert portal.ensure_public_fallback(env.root, env.out, export=export) is None
