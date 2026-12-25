#!/usr/bin/env python3
"""CLI: build the v9.4 release candidate on top of the dedup stage. Never publishes.

    .venv/bin/python scripts/build/build_v9_4_release.py --fetch-sources   # CUAD and MAUD answers, then build
    .venv/bin/python scripts/build/build_v9_4_release.py                   # signed labels only -> data/v9_4/release
    .venv/bin/python scripts/build/build_v9_4_release.py --preview         # plus undecided proposals -> data/v9_4/preview
    .venv/bin/python scripts/audit/verify_v9_4_release.py

Needs ``data/v9_4/stage`` (``build_v9_4_dedup_labels.py --fetch-base``).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_b = Path(__file__).resolve()
while not (_b / "_bootstrap.py").is_file():
    _b = _b.parent
sys.path.insert(0, str(_b))
from _bootstrap import ROOT  # noqa: F401

from mailroom_eda.v9_4 import build, sources


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fetch-sources", action="store_true", help="download the pinned CUAD and MAUD files first")
    ap.add_argument("--preview", action="store_true", help="also apply undecided proposals; never publishable")
    ap.add_argument("--stage", type=Path, default=build.STAGE_DIR)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--release-date", default="", help="YYYY-MM-DD for the card; blank for a candidate")
    args = ap.parse_args()
    if args.fetch_sources:
        sources.fetch()
    report = build.build(args.stage, args.out, preview=args.preview, release_date=args.release_date)
    print(f"rows {report['rows']}, changed cells {report['changed_cells']}")
    print(f"open proposals {report['open_proposals']}, labels against a definition {len(report['conformance'])}")
    print(f"content digest {report['content_digest']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
