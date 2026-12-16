#!/usr/bin/env python3
"""Formal v9.4 gates, re-derived from the staged bytes in ``data/v9_4_release/stage``.

The base is the v9.3.1 release in ``data/v9_3_1/base``. For the labeling campaign's stage
pass ``--stage-dir data/v9_4/stage --base-dir data/v9_3/stage``.

(a) row set: no duplicate content_sha256, count = base minus removed, md5 split rule
(b) zero drift: survivors byte-identical to the base except the documented fill allowlist
(b2) on a v9.3.1 base: header-restored documents and their sidecars carried unchanged
(c) no nan/None/null placeholder cells in gt_fields
(d) presence key-set law on every row, no genuine_gap
(e) every populated EX-10 CUAD map re-verifies verbatim at its offsets
(f) every ground_truth parquet column == JSONL; blind default config: row set, doc_text, 4 label-free columns
(g) manifest sha table recomputes and lists every staged file
(h) calibration re-derived and re-scored from its journals (PENDING blocks publishing, not staging)

Exit 0 when (a)-(g) pass; ``--require-publish-ready`` also requires (h).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_b = Path(__file__).resolve()
while not (_b / "_bootstrap.py").is_file():
    _b = _b.parent
sys.path.insert(0, str(_b))
from _bootstrap import ROOT  # noqa: E402,F401

from mailroom_eda.v9_4_revision import BASE_STAGE_DIR, STAGE_DIR_DEFAULT, verify_stage  # noqa: E402


def main() -> int:
    """Print each gate verdict and readiness; exit 1 only if ``--require-publish-ready`` is set and (h) is not PASS.

    A failed conformance gate raises ``AssertionError`` from :func:`verify_stage`.
    """
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stage-dir", type=Path, default=STAGE_DIR_DEFAULT)
    ap.add_argument("--base-dir", type=Path, default=BASE_STAGE_DIR)
    ap.add_argument("--require-publish-ready", action="store_true")
    args = ap.parse_args()
    result = verify_stage(args.stage_dir, args.base_dir)
    for name, verdict in result["gates"].items():
        print(f"{name:20s} {verdict}")
    print(f"publish_ready        {result['publish_ready']}")
    if args.require_publish_ready and not result["publish_ready"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
