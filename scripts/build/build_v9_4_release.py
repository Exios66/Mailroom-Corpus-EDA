#!/usr/bin/env python3
"""CLI: build the v9.4 release candidate on top of the dedup stage. Never publishes.

    .venv/bin/python scripts/build/build_v9_4_release.py --fetch-sources  # CUAD and MAUD answers, then build
    .venv/bin/python scripts/build/build_v9_4_release.py                  # signed labels -> data/v9_4/release
    .venv/bin/python scripts/build/build_v9_4_release.py --preview        # and open proposals -> data/v9_4/preview
    .venv/bin/python scripts/audit/verify_v9_4_release.py

Needs ``data/v9_4/stage`` (``build_v9_4_dedup_labels.py --fetch-base``).
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

_b = Path(__file__).resolve()
while not (_b / "_bootstrap.py").is_file():
    _b = _b.parent
sys.path.insert(0, str(_b))
from _bootstrap import ROOT  # noqa: F401

from mailroom_eda.v9_4 import build, signed, sources


def iso_date(value: str) -> str:
    """``YYYY-MM-DD``: the verifier reads the release date from the changelog in this form only."""
    return date.fromisoformat(value).strftime("%Y-%m-%d")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fetch-sources", action="store_true", help="download the pinned CUAD and MAUD files first")
    ap.add_argument("--preview", action="store_true", help="also apply undecided proposals; never publishable")
    ap.add_argument("--stage", type=Path, default=build.STAGE_DIR)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--release-date", type=iso_date,
                    help="YYYY-MM-DD for the card and changelog; a build without it is never publish_ready")
    args = ap.parse_args(argv)
    if args.fetch_sources:
        sources.fetch()
    try:
        report = build.build(args.stage, args.out, preview=args.preview, release_date=args.release_date or "")
    except signed.SheetError as e:
        raise SystemExit(f"Stopped, nothing was written.\n{e}") from None
    print(f"rows {report['rows']}, changed cells {report['changed_cells']}")
    print(f"open proposals {report['open_proposals']}, labels against a definition {len(report['conformance'])}")
    print(f"content digest {report['content_digest']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
