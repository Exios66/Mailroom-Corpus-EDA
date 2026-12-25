"""The v9.4 change log refuses a label that contradicts its presence code or its text."""
from __future__ import annotations

import pytest

from mailroom_eda.v9_4 import sources
from mailroom_eda.v9_4.core import ABSENT, PENDING, Edits, decided, gt, presence


def make_row(**over):
    row = {"document_id": "DOC-1", "filename": "a.txt", "split": "train", "expected": "contract",
           "expected_subclass": "IP", "doc_text": "This Agreement is made in Ohio.",
           "gt_fields": {"intent": "x", "gt_presence": '{"intent": "populated"}'}}
    return {**row, **over}


def kw():
    return {"rule": "r", "reason": "because"}


def test_value_code_and_span_must_agree():
    e = Edits([make_row()])
    r = e.rows[0]
    with pytest.raises(ValueError, match="needs a presence code"):
        e.set(r, "a", "", **kw())
    with pytest.raises(ValueError, match="populated but blank"):
        e.set(r, "a", "[]", "populated", **kw())
    with pytest.raises(ValueError, match="has a value"):
        e.set(r, "a", "v", ABSENT, **kw())
    with pytest.raises(ValueError, match="outside the text"):
        e.set(r, "a", "v", spans=[(0, 999)], **kw())
    with pytest.raises(ValueError, match="unknown basis"):
        e.set(r, "a", "v", basis="guess", **kw())
    assert "a" not in gt(r) and not e.changes


def test_a_value_is_logged_with_its_evidence():
    e = Edits([make_row()])
    r = e.rows[0]
    assert e.set(r, "law", "Ohio", spans=[(26, 30)], **kw())
    assert e.evidence[("DOC-1", "law")] == [{"start": 26, "end": 30, "text": "Ohio"}]
    assert presence(r)["law"] == "populated"
    assert not e.set(r, "law", "Ohio", **kw())
    e.set(r, "law", "Iowa", **kw())
    assert ("DOC-1", "law") not in e.evidence, "a new value must not keep the old value's span"


def test_a_pending_cell_may_keep_its_old_value():
    e = Edits([make_row()])
    assert e.set(e.rows[0], "intent", "x", PENDING, **kw())
    c = e.net_changes()[0]
    assert (c.old, c.new, c.old_presence, c.new_presence) == ("x", "x", "populated", PENDING)


def test_net_changes_join_steps_and_drop_round_trips():
    e = Edits([make_row()])
    r = e.rows[0]
    e.set(r, "intent", "y", **kw())
    e.set(r, "intent", "z", **kw())
    e.set_top(r, "expected_subclass", "Supply", **kw())
    e.set_top(r, "expected_subclass", "IP", **kw())
    got = e.net_changes()
    assert [(c.field, c.old, c.new) for c in got] == [("intent", "x", "z")]


@pytest.mark.parametrize(("basis", "code_only", "want"), [
    ("preview", True, ("preview", "r", "", "because")),
    ("signed", True, ("signed", "r", "AB", "because")),
    ("rule", True, ("rule", "recode", "", "refused")),
    ("preview", False, ("rule", "recode", "", "refused")),
])
def test_a_recode_does_not_hide_who_wrote_the_value(basis, code_only, want):
    e = Edits([make_row()])
    r = e.rows[0]
    e.set(r, "intent", "y", basis=basis, signer="AB" if basis == "signed" else "", **kw())
    e.set(r, "intent", "y" if code_only else "z", PENDING, rule="recode", reason="refused")
    (c,) = e.net_changes()
    assert (c.basis, c.rule, c.signer, c.reason) == want
    assert (c.old, c.old_presence, c.new_presence) == ("x", "populated", PENDING)


def test_a_signed_confirmation_is_not_credited_to_the_earlier_value():
    e = Edits([make_row()])
    r = e.rows[0]
    e.set(r, "intent", "y", PENDING, basis="signed", signer="AB", **kw())
    e.set(r, "intent", "y", basis="signed", signer="CD", rule="r", reason="confirmed")
    assert [(c.signer, c.reason) for c in e.net_changes()] == [("CD", "confirmed")]


def test_decided_cells():
    e = Edits([make_row()])
    e.provenance |= {("DOC-1", f): how for f, how in {
        "a": "signed:AB", "b": "preview:label_proposal", "c": "kept:AB", "d": "rule:r", "e": "expert:r"}.items()}
    assert [f for f in "abcdef" if decided(e, "DOC-1", f)] == ["a", "b", "c"]


def test_identity_and_text_never_change():
    e = Edits([make_row()])
    for col in ("doc_text", "document_id", "split", "expected", "content_sha256"):
        with pytest.raises(ValueError, match="never changes"):
            e.set_top(e.rows[0], col, "x", **kw())
    with pytest.raises(ValueError, match="duplicate"):
        Edits([make_row(), make_row()])


def test_an_altered_source_file_is_refused(tmp_path):
    (tmp_path / "maud_dev.csv").write_text("changed")
    with pytest.raises(AssertionError, match="is not theatticusproject/maud"):
        sources.source_path("maud_dev.csv", tmp_path)
    with pytest.raises(FileNotFoundError, match="--fetch-sources"):
        sources.source_path("maud_test.csv", tmp_path)
