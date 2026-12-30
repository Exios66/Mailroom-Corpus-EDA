"""The regenerated CMS carrier notices: file contents, application to rows, vocabulary."""
import copy
import json
import re
from collections import Counter

import pytest

from mailroom_eda import cms_carrier_rerender as ccr
from mailroom_eda.gt_presence import row_gt_presence
from mailroom_eda.gt_quality import COVERAGE_DETERMINATIONS

CHANGED = {fn: r for fn, r in ccr.records().items() if "coverage_determination" in r["gt_fields"]}
OLD = "Notice\nCOVERAGE DETERMINATION: APPROVED - this claim has been adjudicated and paid.\n"


def _record(fn="carrier:1.txt", **gt):
    return {"filename": fn, "old_content_sha256": ccr._sha(OLD), "doc_text": "New notice\n", "gt_fields": gt}


def _row(fn="carrier:1.txt", text=OLD, **gt):
    fields = {"coverage_determination": "approved", "denial_reasons": "[]", "token_estimate": "1",
              "gt_presence": "{}", **gt}
    return {"filename": fn, "expected": "insurance_claim", "expected_subclass": "carrier", "doc_text": text,
            "content_sha256": ccr._sha(text), "normalized_text_sha256": "", "metadata": {}, "gt_fields": fields}


@pytest.fixture
def one_record(monkeypatch):
    rec = _record(coverage_determination="denied", denial_reasons='["Non-covered care"]')
    monkeypatch.setattr(ccr, "records", lambda: {rec["filename"]: rec})
    return rec


def test_printed_outcomes_match_the_source_counts():
    printed = Counter(re.search(r"Stated outcome \(verbatim\): (\w+)", r["doc_text"]).group(1)
                      for r in ccr.records().values())
    assert printed == ccr.EXPECTED_OUTCOMES
    assert set(printed) <= COVERAGE_DETERMINATIONS


def test_gold_and_text_state_the_same_outcome():
    """Seven claims change outcome, and each says so in the text, the label, the keywords and the summary."""
    assert len(CHANGED) == 7
    for fn, r in CHANGED.items():
        gt, text = r["gt_fields"], r["doc_text"]
        assert f"Stated outcome (verbatim): {gt['coverage_determination']}\n" in text, fn
        reasons = json.loads(gt["denial_reasons"])
        assert reasons and all(f"[{x}]" in text for x in reasons), fn
        assert "approved" not in json.loads(gt["keywords"]) and "coverage approved" not in gt["keywords"], fn


def test_a_corrected_payment_is_the_total_the_notice_prints():
    """53 old labels stated the first line's allowed amount as the payment."""
    n = 0
    for fn, r in ccr.records().items():
        gold = r["gt_fields"].get("keywords", "") + r["gt_fields"].get("subject_matter", "")
        total = re.search(r"Claim total paid by Medicare: (\S+)", r["doc_text"]).group(1)
        quoted = {f"{float(x.replace(',', '')):,.2f}" for x in re.findall(r"\$([\d,]+(?:\.\d\d)?)", gold)}
        assert quoted <= {total.lstrip("$")}, fn
        n += bool(quoted)
    # the 49 approved claims, and the 6 partly denied ones (4 corrected, 2 already right)
    assert n == 55


def test_other_notices_stay_approved_and_keep_their_other_labels():
    for fn, r in ccr.records().items():
        if fn not in CHANGED:
            assert "Stated outcome (verbatim): approved" in r["doc_text"], fn
            assert set(r["gt_fields"]) <= {"damages_description", "keywords", "subject_matter"}, fn


def test_every_service_line_prints_its_outcome():
    for fn, r in ccr.records().items():
        lines = [ln for ln in r["doc_text"].split("\n") if re.match(r" +\d+\. HCPCS", ln)]
        assert lines and all(ln.endswith("]") for ln in lines), fn


def test_patched_changes_text_labels_and_presence_together(one_record):
    row = _row()
    before = copy.deepcopy(row)
    new = ccr.patched(row)
    assert row == before
    assert new["doc_text"] == one_record["doc_text"]
    assert new["content_sha256"] == ccr._sha(new["doc_text"])
    assert new["gt_fields"]["coverage_determination"] == "denied"
    assert json.loads(new["gt_fields"]["gt_presence"])["denial_reasons"] == "populated"


def test_patched_leaves_other_rows_alone(one_record):
    row = _row(fn="carrier:2.txt")
    assert ccr.patched(row) == row


def test_a_different_source_text_is_refused(one_record):
    with pytest.raises(AssertionError, match="not the v9.3.1 notice"):
        ccr.patched(_row(text="edited since\n"))


def test_apply_needs_all_notices(one_record):
    with pytest.raises(AssertionError, match="expected 150"):
        ccr.apply([_row()])


def test_a_stream_copy_follows_only_when_its_labels_do_not_change(monkeypatch, one_record):
    with pytest.raises(AssertionError, match="labels changed"):
        ccr.retext_copies([_row()])
    monkeypatch.setattr(ccr, "records", lambda: {"carrier:1.txt": _record()})
    rows = [_row(), _row(fn="other.txt")]
    assert ccr.retext_copies(rows) == 1
    assert [r["doc_text"] for r in rows] == ["New notice\n", OLD]


@pytest.mark.parametrize("outcome,code", [("approved", "schema_documented_absence"),
                                          ("partial", "genuine_gap"), ("denied", "genuine_gap")])
def test_a_claim_with_denied_lines_must_name_a_reason(outcome, code):
    row = {**_row()["gt_fields"], "coverage_determination": outcome, "expected": "insurance_claim",
           "expected_subclass": "carrier", "doc_text": OLD, "metadata": {}}
    assert row_gt_presence(row)["denial_reasons"] == code
