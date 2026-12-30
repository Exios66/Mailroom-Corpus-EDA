"""Regenerated CMS carrier notices: the outcome now comes from the source file (v10).

The first renderer printed ``COVERAGE DETERMINATION: APPROVED`` on every CMS notice without
reading the line processing codes. Seven of the 150 carrier claims are denied or partly
denied in the source (``docs/reports/audits/cms_carrier_outcomes.md``). All 150 notices are
regenerated with the current claims-data-eda renderer, so the seven do not stand out by
layout, and text and gold labels change together.

``revision_data/cms_carrier_rerender.jsonl`` holds one record per notice: the hash of the
text it replaces, the new ``doc_text`` and the ``gt_fields`` that change with it. It is
written by ``scripts/build/build_cms_carrier_rerender.py`` and applied by the v9.4 stage
build (:mod:`mailroom_eda.v9_4_revision`), which the v10 build reads. Document ids and
splits come from the filename, so neither moves.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterable, Mapping
from functools import cache
from pathlib import Path
from typing import Any

from .dataset_export import estimate_tokens
from .gt_presence import row_gt_presence
from .identity import normalized_text_sha256

DATA_PATH = Path(__file__).resolve().parent / "revision_data" / "cms_carrier_rerender.jsonl"
EXPECTED_ROWS = 150
#: ``coverage_determination`` over the 150 notices, read from the CMS source file.
EXPECTED_OUTCOMES = {"approved": 143, "partial": 6, "denied": 1}
#: Gold fields a record may set. ``token_estimate`` and ``gt_presence`` are recomputed.
GT_KEYS = frozenset({"coverage_determination", "denial_reasons", "damages_description",
                     "subject_matter", "keywords"})


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@cache
def records() -> dict[str, dict[str, Any]]:
    """``{filename: record}`` from the committed revision file."""
    # split on "\n" only: a document may hold U+2028
    lines = DATA_PATH.read_text(encoding="utf-8").split("\n")
    out = {r["filename"]: r for r in map(json.loads, filter(None, lines))}
    if len(out) != EXPECTED_ROWS:
        raise AssertionError(f"{DATA_PATH.name}: {len(out)} notices, expected {EXPECTED_ROWS}")
    for fn, r in out.items():
        if set(r["gt_fields"]) - GT_KEYS:
            raise AssertionError(f"{fn}: unexpected gt_fields {sorted(set(r['gt_fields']) - GT_KEYS)}")
    return out


def _retext(row: dict[str, Any], rec: Mapping[str, Any]) -> None:
    """Swap the document text of ``row`` and recompute its hashes."""
    if row["content_sha256"] != rec["old_content_sha256"] or _sha(row["doc_text"]) != rec["old_content_sha256"]:
        raise AssertionError(f"{row['filename']}: text is not the v9.3.1 notice this record replaces")
    row["doc_text"] = rec["doc_text"]
    row["content_sha256"] = _sha(rec["doc_text"])
    row["normalized_text_sha256"] = normalized_text_sha256(rec["doc_text"])


def patched(row: Mapping[str, Any]) -> dict[str, Any]:
    """A copy of a v9.3.1 row with its regenerated notice, or an unchanged copy of any other row."""
    out = copy.deepcopy(dict(row))
    rec = records().get(str(row.get("filename")))
    if rec is None:
        return out
    if out.get("expected_subclass") != "carrier":
        raise AssertionError(f"{row['filename']}: not a carrier claim")
    _retext(out, rec)
    gt = out["gt_fields"]
    gt.update(rec["gt_fields"])
    if "token_estimate" in gt:
        gt["token_estimate"] = str(int(estimate_tokens(rec["doc_text"])))
    presence = row_gt_presence({**gt, "expected": out["expected"], "expected_subclass": out["expected_subclass"],
                                "doc_text": out["doc_text"], "metadata": out.get("metadata") or {}})
    gt["gt_presence"] = json.dumps(presence, sort_keys=True)
    return out


def apply(rows: list[dict[str, Any]]) -> set[str]:
    """Replace every carrier notice in ``rows`` in place and return the changed filenames."""
    changed = set()
    for i, r in enumerate(rows):
        if r["filename"] in records():
            rows[i] = patched(r)
            changed.add(r["filename"])
    if len(changed) != EXPECTED_ROWS:
        raise AssertionError(f"{len(changed)} carrier notices found, expected {EXPECTED_ROWS}")
    return changed


def retext_copies(rows: Iterable[dict[str, Any]]) -> int:
    """Give sidecar rows that embed a carrier notice the regenerated text; return how many."""
    n = 0
    for r in rows:
        rec = records().get(str(r.get("filename")))
        if rec is None:
            continue
        if rec["gt_fields"]:
            raise AssertionError(f"{r['filename']}: a sidecar copies a notice whose labels changed")
        _retext(r, rec)
        n += 1
    return n
