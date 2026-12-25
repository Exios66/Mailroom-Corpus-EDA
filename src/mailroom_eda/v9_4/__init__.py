"""The v9.4 release layer: repairs, free labels and new configs on top of the dedup stage.

``mailroom_eda.v9_4_revision`` builds the dedup stage (``data/v9_4/stage``), which is also the
input the v10 labeling campaign pins, so it is never changed here. This package reads that stage
and writes the release candidate to ``data/v9_4/release``.

Plan: ``docs/superpowers/plans/2026-12-25-v9.4-repair-revision.md``.
"""
