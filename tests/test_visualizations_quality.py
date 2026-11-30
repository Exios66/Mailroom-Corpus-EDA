"""Pure-frame tests for the label-quality figures (31-36); no snapshot needed."""
import json

import pandas as pd

from mailroom_eda import visualizations_quality as q


def _gt():
    pres = lambda **kw: json.dumps(kw)  # noqa: E731
    return pd.DataFrame({
        "filename": ["a.txt", "b.txt", "c.txt", "d.txt"],
        "document_id": ["D1", "D2", "D3", "D4"],
        "expected": ["insurance_claim", "insurance_claim", "correspondence", "correspondence"],
        "expected_subclass": ["auto", "auto", "email", "notice"],
        "expected_specialist": ["insurance_claims_specialist"] * 2 + ["correspondence_specialist"] * 2,
        "annotation_method": ["synthetic", "synthetic", "llm_zero_shot", "heuristic"],
        "annotation_confidence": ["0.9", "0.9", "0.7", "0.5"],
        "context_window_band": ["<=4k", "<=16k", "<=4k", "<=4k"],
        "split": ["train", "test", "train", "train"],
        "date_of_loss": ["2020-01-01", "N/A", "", ""],
        "gt_presence": [
            pres(date_of_loss="populated", intent="not_applicable"),
            pres(date_of_loss="populated", intent="not_applicable"),
            pres(date_of_loss="not_applicable", intent="populated"),
            pres(date_of_loss="not_applicable", intent="pending_annotation"),
        ],
    })


def _blind():
    return pd.DataFrame({"filename": ["a.txt", "b.txt", "c.txt", "d.txt"],
                         "doc_text": ["x" * 500, "y" * 500, "short note", "z" * 300]})


def test_presence_frame_shares_sum_to_one_per_cell():
    p = q.presence_frame(_gt())
    assert set(p["code"]) <= set(q.PRESENCE_ORDER)
    sums = p.groupby(["doc_type", "field"])["share"].sum()
    assert (sums.round(9) == 1).all()


def test_applicable_fill_ignores_not_applicable():
    fill = q.applicable_fill(q.presence_frame(_gt()))
    assert fill.loc["date_of_loss", "insurance_claim"] == 1.0
    assert fill.loc["intent", "correspondence"] == 0.5
    assert pd.isna(fill.loc["intent", "insurance_claim"])


def test_watchlist_flags_near_empty_and_sentinels_only():
    w = q.watchlist_frame(_blind(), _gt())
    assert list(w.loc[w.issue == "near_empty_text", "document_id"]) == ["D3"]
    sent = w[w.issue == "sentinel_coded_populated"]
    assert list(sent["document_id"]) == ["D2"] and list(sent["field"]) == ["date_of_loss"]


def test_split_coverage_flags_strata_without_test_rows():
    cov = q.split_coverage_frame(_gt())
    gaps = cov[cov.no_test_rows]
    assert set(zip(gaps.doc_type, gaps.subclass)) == {("correspondence", "email"), ("correspondence", "notice")}
    auto = cov[(cov.doc_type == "insurance_claim")].iloc[0]
    assert (auto.train, auto.test, auto.test_share) == (1, 1, 0.5)


def test_provenance_and_band_frames_follow_canonical_order():
    prov = q.provenance_frame(_gt())
    assert list(prov.columns) == ["llm_zero_shot", "heuristic", "synthetic"]
    bands = q.band_frame(_gt())
    assert list(bands.columns) == ["<=4k", "<=16k"]
    assert (bands.sum(axis=1).round(9) == 1).all()


def test_summary_counts():
    frames = q._frames(_blind(), _gt())
    s = q.summary(frames)
    assert s["near_empty_rows"] == 1 and s["sentinel_coded_populated"] == 1
    assert s["strata_without_test_rows"] == 2 and s["strata_total"] == 3
