#!/usr/bin/env python3
"""Re-derive every gate of the v9.4 release candidate from its files (``mailroom_eda.v9_4.verify``).

Exit 0 when all gates hold; ``--require-publish-ready`` also needs every proposal decided
and a release date in the changelog.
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

from mailroom_eda.v9_4 import build, verify


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stage", type=Path, default=build.STAGE_DIR)
    ap.add_argument("--out", type=Path, default=build.RELEASE_DIR)
    ap.add_argument("--require-publish-ready", action="store_true")
    args = ap.parse_args()
    result = verify.verify_release_stage(args.out, args.stage)
    for name, verdict in result["gates"].items():
        print(f"{name:22s} {verdict}")
    print(f"{'publish_ready':22s} {result['publish_ready']}")
    for why in result["blocking"]:
        print(f"{'':22s} {why}")
    return 0 if result["publish_ready"] or not args.require_publish_ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
