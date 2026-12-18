"""Review candidates from the sandbox's staged production label overlay (never labels).

``local-mailroom-sandbox`` merges its label layers (Hub v9.3, interim, near-gold, reviewed,
CUAD-derived) into one master and stages it in the mailroom-issues repository as a
``production-overlay`` pre-release (``mailroom_cache/v9.3.0/pre-release/v9.3.1-rc.N/``).
Production scoring applies it now; v10 takes from it only what a person accepts, through
the gates v10 already has. This module turns the overlay into two candidate files:

- ``staged-fill-candidates.csv``: a staged value for a v10 cell that is still
  ``pending_annotation``. Nothing here enters ``v10_build``: route a candidate through a
  calibrated chunk or a reviewer verdict like any other proposed value.
- ``staged-gold-correction-candidates.csv``: a staged value that differs from a gold
  (``populated`` or ``schema_documented_absence``) cell, in ``gold-corrections.csv`` columns
  with ``decided_by`` blank. ``ingest`` refuses a correction without initials, so a candidate
  reaches the dataset only when a person reads it, initials it and moves the row into
  ``gold-corrections.csv`` themselves.

Cells where the staged value equals the v10 cell, fields outside ``fields.yaml``, ``subclass``
(v10 derives it) and ``cuad_clauses`` / ``maud_clauses`` (the sandbox keeps category names,
v10 keeps spans and answers) are counted and dropped.

Integrity: the cut's ``MANIFEST.json`` must have the sha256 given on the command line (the pin
the sandbox records in ``config/staged_overlays.yaml``), and every overlay file must match its
manifest hash. A record is used only when it carries a full sha256 ``content_sha256`` that
equals the stage row's nonempty ``content_sha256`` or ``source_content_sha256``, or that row's
hash in an earlier release named with ``--prior-snapshot``, and its class matches. The overlay
is cut from Hub v9.3; v9.3.1 restored the 1,000 correspondence mail headers and so re-hashed
those rows, which match only through the v9.3 snapshot (``prior_release_match``).

A correction carries the ``gold-corrections.csv`` columns. ``gold_was`` is the gold as
``v10_build.check_target`` compares it (``str`` of the stored value), so a list-valued gold
matches. A staged documented absence is ``gold_now`` empty with ``presence_now``
``schema_documented_absence``, the form ``operate.correction_is_absence`` accepts. The CSVs are written by ``export.write_csv``, so formula-leading
text is escaped for spreadsheets and ``export.read_csv`` restores it.

    python -m mailroom_eda.labeling.staged --cut <mailroom-issues>/mailroom_cache/v9.3.0/pre-release/v9.3.1-rc.5 \\
        --manifest-sha256 <pin> [--stage data/v9_4/stage] [--out docs/reports/audits/v10_labels/staged] \\
        [--prior-snapshot data/v9_3/base_snapshot/ground_truth_hardened.jsonl]

Offline; no spend. The output stays in the gitignored labels root by default.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

KIND = "production-overlay"
ABSENT = "schema_documented_absence"
_SHA256 = re.compile(r"[0-9a-f]{64}")
FILL_FILE = "staged-fill-candidates.csv"
CORRECTION_FILE = "staged-gold-correction-candidates.csv"
FILL_COLUMNS = ("document_id", "filename", "field", "value", "presence", "evidence", "source", "agreement",
                "staged_version")
#: overlay fields v10 does not take from here (see the module docstring)
DROPPED_FIELDS = frozenset({"subclass", "cuad_clauses", "maud_clauses"})
GOLD = ("populated", "schema_documented_absence")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load(cut: Path | str, *, manifest_sha256: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """``(manifest, overlay records)`` of a pinned cut; ``SystemExit`` on any byte difference."""
    d = Path(cut)
    mpath = d / "MANIFEST.json"
    if not mpath.exists():
        raise SystemExit(f"{mpath}: not found")
    raw = mpath.read_bytes()
    if _sha256(raw) != manifest_sha256:
        raise SystemExit(f"{mpath}: sha256 {_sha256(raw)[:12]} is not the pinned {manifest_sha256[:12]}")
    manifest = json.loads(raw)
    if manifest.get("kind") != KIND:
        raise SystemExit(f"{mpath}: kind {manifest.get('kind')!r}, not {KIND!r}")
    records = []
    files = {k: v for k, v in (manifest.get("files") or {}).items() if k.startswith("overlay/")}
    if not files:
        raise SystemExit(f"{mpath}: lists no overlay/ files")
    for rel, entry in sorted(files.items()):
        data = (d / rel).read_bytes() if (d / rel).exists() else b""
        if _sha256(data) != entry.get("sha256"):
            raise SystemExit(f"{d / rel}: missing or not the sha256 MANIFEST.json pins")
        # JSON Lines records end at "\n" only: str.splitlines would also split on U+2028 in a value.
        records += [json.loads(line) for line in data.decode("utf-8").split("\n") if line.strip()]
    return manifest, records


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)


def prior_hashes(paths: Sequence[Path]) -> dict[str, set[str]]:
    """``{document_id: {content_sha256, ...}}`` from earlier releases' ``ground_truth_hardened.jsonl``."""
    out: dict[str, set[str]] = {}
    for path in paths:
        for line in Path(path).read_text(encoding="utf-8").split("\n"):
            if line.strip():
                r = json.loads(line)
                if r.get("document_id") and r.get("content_sha256"):
                    out.setdefault(str(r["document_id"]), set()).add(str(r["content_sha256"]))
    return out


def _refused(name: str, spec: Mapping[str, Any] | None, absent: bool) -> str:
    """Why a staged label for ``name`` is never a candidate, or ``''``.

    A field v10 derives (``source: deterministic``, such as ``merger_consideration`` from the
    subclass) is not taken from the overlay, like ``subclass`` itself: correcting one side would
    split it from the other. A ``never_absent`` field never takes a documented absence."""
    if name in DROPPED_FIELDS or spec is None or spec.get("source") == "deterministic":
        return "dropped_field"
    if absent and spec.get("absence") == "never_absent":
        return "absence_not_allowed"
    return ""


def _bind(rec: Mapping[str, Any], by_id: Mapping[str, Mapping[str, Any]],
          prior: Mapping[str, set[str]], counts: Counter) -> Mapping[str, Any] | None:
    """The stage row ``rec`` was cut from, or ``None`` (counted) when its document or hash does not match."""
    row = by_id.get(str(rec.get("doc_id")))
    if row is None:
        counts["no_document"] += 1
        return None
    sha = rec.get("content_sha256")
    current_hashes = {h for h in (row.get("content_sha256"), row.get("source_content_sha256")) if h}
    earlier = prior.get(str(row.get("document_id")), set())
    if not (isinstance(sha, str) and _SHA256.fullmatch(sha) and (sha in current_hashes or sha in earlier)):
        counts["hash_mismatch"] += 1
        return None
    if sha not in current_hashes:
        counts["prior_release_match"] += 1
    return row


def candidates(records: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]], version: str,
               prior: Mapping[str, set[str]] | None = None
               ) -> tuple[list[dict[str, str]], list[dict[str, str]], Counter]:
    """``(fills, corrections, counts)`` for the stage ``rows`` (``runner.load_stage``).

    ``prior`` (``prior_hashes``) lists a document's hashes in earlier releases: a record cut from
    one of them still binds to the row (counted as ``prior_release_match``)."""
    from .. import v10_build

    by_id = {str(r.get("document_id")): r for r in rows}
    fills: list[dict[str, str]] = []
    corrections: list[dict[str, str]] = []
    counts: Counter = Counter()
    for rec in records:
        row = _bind(rec, by_id, prior or {}, counts)
        if row is None:
            continue
        cls = str(rec.get("doc_class"))
        if row.get("expected") != cls:
            counts["class_mismatch"] += 1
            continue
        derived = v10_build.derive_row(row)
        fields = v10_build.class_fields(cls)
        applicable = v10_build.applicable_fields(cls, derived["subclass"])
        for name, lab in sorted((rec.get("labels") or {}).items()):
            spec = fields.get(name)
            absent = lab.get("presence") == "documented_absence"
            skip = _refused(name, spec, absent)
            if skip:
                counts[skip] += 1
                continue
            current, presence, _prov = v10_build.field_cell(derived, name, spec, applicable)
            if presence == "not_applicable":
                counts["not_applicable"] += 1
                continue
            try:
                staged = None if absent else v10_build.typed(lab.get("value"), spec["type"])
            except ValueError:
                counts["untyped_value"] += 1
                continue
            if staged is None and not absent:
                counts["empty_value"] += 1
                continue
            staged_presence = "schema_documented_absence" if absent else "populated"
            if presence == "pending_annotation":
                counts["fill_candidates"] += 1
                fills.append({"document_id": row["document_id"], "filename": row["filename"], "field": name,
                              "value": _cell_text(staged), "presence": staged_presence,
                              "evidence": json.dumps(lab.get("evidence") or [], ensure_ascii=False),
                              "source": str(lab.get("source") or ""), "agreement": str(lab.get("agreement") or ""),
                              "staged_version": version})
            elif presence in GOLD and (staged, staged_presence) != (current, presence):
                counts["correction_candidates"] += 1
                gt = v10_build._gt(row)
                key = v10_build.LEGACY_KEY.get(name, name)
                corrections.append({
                    "document_id": row["document_id"], "filename": row["filename"], "field": name,
                    # exactly what v10_build.check_target compares, so a list-valued gold matches
                    "gold_was": str(gt.get(key) or ""),
                    # an absence clears the value: operate.correction_is_absence wants gold_now empty
                    "gold_now": "" if absent else _cell_text(staged),
                    "presence_now": ABSENT if absent else "populated",
                    "reason": (f"staged overlay v{version} ({lab.get('source')}, {lab.get('agreement')}; "
                               f"sandbox override={bool(lab.get('override'))}); evidence "
                               + json.dumps([e.get("text") for e in lab.get("evidence") or []], ensure_ascii=False)),
                    "decided_by": "", "decided_utc": ""})
            else:
                counts["agrees_with_v10"] += 1
    return fills, corrections, counts


def write(out: Path, fills: Sequence[Mapping[str, str]], corrections: Sequence[Mapping[str, str]]) -> None:
    from . import export
    from .operate import GOLD_CORRECTION_COLUMNS

    out.mkdir(parents=True, exist_ok=True)
    # export.write_csv quotes every cell and prefixes formula-leading text ("=1+1") with "'",
    # so a spreadsheet shows it as text; export.read_csv (used by operate.gold_corrections) undoes it.
    for name, columns, rows in ((FILL_FILE, FILL_COLUMNS, fills),
                                (CORRECTION_FILE, GOLD_CORRECTION_COLUMNS, corrections)):
        export.write_csv(out / name, columns, rows)


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    from . import runner

    ap = argparse.ArgumentParser(prog="python -m mailroom_eda.labeling.staged", description=__doc__.split("\n")[0])
    ap.add_argument("--cut", type=Path, required=True, help="a production-overlay pre-release folder")
    ap.add_argument("--manifest-sha256", required=True, help="the cut's pinned MANIFEST.json sha256")
    ap.add_argument("--stage", type=Path, default=runner.DEFAULT_STAGE)
    ap.add_argument("--out", type=Path, default=runner.DEFAULT_OUT / "staged")
    ap.add_argument("--prior-snapshot", type=Path, action="append", default=[],
                    help="an earlier release's ground_truth_hardened.jsonl whose hashes a record may carry "
                         "(the v9.3 snapshot for an overlay cut from v9.3; repeatable)")
    args = ap.parse_args(argv)
    manifest, records = load(args.cut, manifest_sha256=args.manifest_sha256)
    version = str(manifest.get("version") or "")
    fills, corrections, counts = candidates(records, runner.load_stage(args.stage), version,
                                            prior_hashes(args.prior_snapshot))
    out = args.out / f"v{version}"
    write(out, fills, corrections)
    print(json.dumps({"out": str(out), "version": version, **dict(sorted(counts.items()))}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
