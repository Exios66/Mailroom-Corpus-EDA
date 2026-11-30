#!/usr/bin/env python3
"""Fail if reports/index.html links to a local file that does not exist.

Standard library only, so CI can run it without installing the pipeline.

Usage:
    python scripts/reports/check_site_links.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "reports"
ATTR = re.compile(r'(?:src|href|data-src|data-table)="([^"#]+)"')


def local_targets(page: str) -> set[str]:
    out = set()
    for raw in ATTR.findall(page):
        if re.match(r"^(?:[a-z]+:|//|data:|\{|'|\$)", raw):
            continue
        out.add(f"tables/{raw}" if "/" not in raw and raw.endswith((".csv", ".json")) else raw)
    return out


def main() -> int:
    page = (SITE / "index.html").read_text(encoding="utf-8")
    targets = local_targets(page) | {"SUMMARY_REPORT.md"}  # fetched by the page script
    missing = sorted(t for t in targets if not (SITE / t).is_file())
    for t in missing:
        print(f"MISSING  {t}")
    print(f"{len(targets) - len(missing)}/{len(targets)} local site links resolve")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
