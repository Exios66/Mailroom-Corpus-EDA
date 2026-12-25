#!/usr/bin/env python3
"""CLI: render every document's ``doc_text`` to a PDF and stage the ``renders`` config.

Module: ``src/mailroom_eda/doc_render.py``; plan: ``docs/plans/document-renders.md``.
Needs Playwright and a Chromium (``pip install playwright`` then ``playwright install chromium``,
or point ``--chromium`` / ``$MAILROOM_CHROMIUM`` at one). STAGING only: ``--publish`` raises.

Usage:
    .venv/bin/python scripts/build/render_documents.py --release v9.3                  # the pinned snapshot -> data/renders
    .venv/bin/python scripts/build/render_documents.py --input data/v9_4/release \\
        --out data/v9_5/renders --release v9.5                                         # the v9.5 release
    .venv/bin/python scripts/build/render_documents.py --input data/v9_4/release --release v9.5 \\
        --document-id DOC-dc7f18df501aec90                                             # one document
"""
from __future__ import annotations

import sys
from pathlib import Path

_b = Path(__file__).resolve()
while not (_b / "_bootstrap.py").is_file():
    _b = _b.parent
sys.path.insert(0, str(_b))
from _bootstrap import ROOT  # noqa: F401

from mailroom_eda import doc_render

if __name__ == "__main__":
    raise SystemExit(doc_render.main())
