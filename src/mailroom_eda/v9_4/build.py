"""Build the v9.4 release candidate from the dedup stage. Local files only: nothing here publishes.

The stage (``data/v9_4/stage``) is the v10 campaign's pinned input and is only read. A release build
applies the corrections and proposals a person signed. A preview build also applies the undecided
proposals, says so in its card and manifest, and can never be ``publish_ready``.
"""
from __future__ import annotations

import json
import shutil
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa

from ..config import DATA_DIR, ROOT
from ..dataset_export import safe_jsonl_line
from ..hardened import _scalar
from ..release_sections import MATTER_LISTS
from ..v9_2_revision import gt_parquet_record
from ..v9_4_revision import refuse_overlapping_stage, sha256_file
from . import (
    card,
    checklist,
    conformance,
    documents,
    email_labels,
    expert_labels,
    repairs,
    signed,
    sources,
    stage_configs,
    tables,
)
from .core import PENDING, Edits, Row, presence

STAGE_DIR = DATA_DIR / "v9_4" / "stage"
RELEASE_DIR = DATA_DIR / "v9_4" / "release"
PREVIEW_DIR = DATA_DIR / "v9_4" / "preview"
CHANGELOG_BASE = ROOT / "docs" / "dataset-cards" / "mailroom-dataset-CHANGELOG.md"
LABELS_VERSION = "v9.4"
LABEL_CHANGES = "label_changes.jsonl"
CARRIED = ("dedup_removed.jsonl", "header_restoration.jsonl", "header_restoration_refused.jsonl")
#: The one typed table per class.
TYPED = {f"gt_{c}": c for c in (
    "contract", "merger_agreement", "correspondence", "insurance_claim", "corporate_record")}


def read_jsonl(path: Path) -> list[Row]:
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        fh.writelines(safe_jsonl_line(dict(r)) + "\n" for r in rows)


def read_stage(stage: Path = STAGE_DIR) -> list[Row]:
    """The stage's rows. Raise unless they are the bytes the v10 campaign pins."""
    from ..labeling.registry import campaign

    path = stage / "ground_truth_hardened.jsonl"
    if sha256_file(path) != campaign("v10")["stage_sha256"]:
        raise ValueError(f"{path} is not the stage campaign.yaml pins: run scripts/build/build_v9_4_dedup_labels.py")
    return read_jsonl(path)


def code_every_entity(edits: Edits) -> int:
    """A corporate row without an ``entity_name`` cell says so: ``pending_annotation``."""
    return sum(edits.set(row, "entity_name", "", PENDING, rule="missing_code", reason="no name was ever recorded")
               for row in edits.rows if row["expected"] == "corporate_record" and "entity_name" not in presence(row))


def label(edits: Edits, proposals: Sequence[Mapping[str, str]], *, preview: bool) -> dict[str, Any]:
    """Every label step, in the one order that works, and what each did.

    People first, so that every rule after them can see which cells are decided and leave them
    alone. A signed subclass must also stand before ``label_mergers``, which copies it. The steps that
    clear or recode text come after every step that writes an intent, a subject or keywords, and the
    row provenance after those. Raise when a rejected proposal leaves a label that breaks its
    definition.
    """
    maud = [r for part in ("train", "dev", "test") for r in sources.read_csv(f"maud_{part}.csv")]
    steps = {
        "corrections": signed.apply_corrections(edits),
        "proposals": signed.apply_proposals(edits, proposals, preview=preview),
        "repairs": repairs.repair_insurance(edits),
        "entity_codes": code_every_entity(edits),
        "headers": email_labels.label_headers(edits),
        "contracts": expert_labels.label_contracts(edits, sources.read_csv("cuad_master_clauses.csv")),
        "ex10": expert_labels.label_ex10(edits),
        "mergers": expert_labels.label_mergers(edits, maud, proposals),
        "checklists": checklist.label_checklists(edits),
        "recoded": repairs.recode_refused(edits),
        "corporate_templates": repairs.clear_corporate_templates(edits),
        "topics": repairs.recode_topics(edits),
        "provenance": repairs.fix_provenance(edits),
        "threads": email_labels.apply_threads(edits),
    }
    if broken := signed.broken_decisions(proposals, edits.rows):
        raise signed.SheetError(f"{len(broken)} decisions leave a label that breaks its definition:\n  "
                                + "\n  ".join(broken))
    return steps | {"maud_answers": expert_labels.maud_answer_rows(edits.rows, maud)}


def config_record(row: Mapping[str, Any], schema: pa.Schema) -> dict[str, Any]:
    """A ``bundles``, ``streams`` or ``fixtures`` row as its parquet holds it: strings, and lists of strings."""
    return {f.name: [str(x) for x in row.get(f.name) or []] if pa.types.is_list(f.type) else _scalar(row.get(f.name))
            for f in schema} | {"split": row["split"]}


def _write_configs(stage: Path, out: Path, edits: Edits, near_dups: Mapping[str, str],
                   maud_answers: Sequence[Row]) -> None:
    rows = edits.rows
    tables.write_config(out, "default", *tables.read_config(stage, "default"))
    _, schema = tables.read_config(stage, "ground_truth")
    tables.write_config(out, "ground_truth", [gt_parquet_record(r) for r in rows], schema)
    tables.write_config(out, "blind", tables.blind_records(rows), tables.BLIND_SCHEMA)
    tables.write_config(out, "documents", documents.document_records(rows, near_dups), tables.DOCUMENTS_SCHEMA)
    tables.write_config(out, "cuad_clauses", expert_labels.cuad_clause_rows(rows), tables.CUAD_CLAUSES_SCHEMA)
    tables.write_config(out, "maud_answers", maud_answers, tables.MAUD_ANSWERS_SCHEMA)
    for name, cls in TYPED.items():
        tables.write_config(out, name, *tables.typed_records(edits, cls))

    before = tuple(read_jsonl(stage / f"{n}.jsonl") for n in stage_configs.COLUMNS)
    after = stage_configs.revise(*before, rows)
    if found := stage_configs.verify(before, after, rows):
        raise ValueError("; ".join(found[:5]))
    for name, part in zip(stage_configs.COLUMNS, after):
        write_jsonl(out / f"{name}.jsonl", part)
        schema = pa.schema([(c, pa.list_(pa.string()) if c in MATTER_LISTS else pa.string())
                            for c in stage_configs.COLUMNS[name]])
        tables.write_config(out, name, [config_record(r, schema) for r in part], schema)


def _manifest(stage: Path, out: Path, rows: Sequence[Row], *, preview: bool) -> str:
    """The stage's header lines brought up to date, then the sha256 of every staged file."""
    head = (stage / "manifest.txt").read_text(encoding="utf-8").split("\nsha256 ", 1)[0].splitlines()
    split, cls = Counter(r["split"] for r in rows), Counter(r["expected"] for r in rows)
    sizes = {n: len(tables.read_config(out, n)[0]) for n in tables.configs(out)}
    new = {
        "rows": f"{len(rows)} (train {split['train']}, test {split['test']})",
        "composition": ", ".join(f"{c} {n}" for c, n in sorted(cls.items())),
        "configs": "; ".join(f"{n} {k}" for n, k in sizes.items()),
        "built_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "revision": "v9.4 repair revision over v9.3.1: duplicates removed, labels repaired and added, typed "
                    f"configs added; every changed label cell is in {LABEL_CHANGES}",
        "labels_version": LABELS_VERSION + (
            " PREVIEW: holds unsigned label proposals, never publish" if preview else ""),
    }
    lines = []
    for line in head:
        key = line.split(":", 1)[0].strip()
        lines.append(f"{key:<11}: {new.pop(key)}" if key in new else line)
    if new:
        raise ValueError(f"the stage manifest has no {sorted(new)} line")
    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    return "\n".join([*lines, "sha256     :", *(f"  {f}  {sha256_file(out / f)}" for f in files), ""])


def build(stage: Path = STAGE_DIR, out: Path | None = None, *, preview: bool = False,
          release_date: str = "") -> dict[str, Any]:
    """Write the release candidate to ``out`` and its report beside it; return the report.

    The files are written to ``<out>.partial`` and replace ``out`` only when all are done.
    ``release_date`` (``YYYY-MM-DD``) goes on the card; leave it blank for a candidate.
    """
    out = Path(out or (PREVIEW_DIR if preview else RELEASE_DIR))
    refuse_overlapping_stage(stage, out)
    if out.exists() and any(out.iterdir()) and not (out / "manifest.txt").is_file():
        raise ValueError(f"{out} holds files that are not a build")
    part = out.with_name(out.name + ".partial")
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir(parents=True)

    edits, proposals = Edits(read_stage(stage)), signed.load_proposals()
    steps = label(edits, proposals, preview=preview)
    maud_answers = steps.pop("maud_answers")
    if steps["repairs"].get("claimed_amount_not_printed"):
        raise ValueError("a kept claimed_amount is not printed in its document")

    near_dups = documents.near_dup_groups(edits.rows)
    write_jsonl(part / "ground_truth_hardened.jsonl", edits.rows)
    write_jsonl(part / LABEL_CHANGES, (asdict(c) for c in edits.net_changes()))
    for name in CARRIED:
        shutil.copyfile(stage / name, part / name)
    _write_configs(stage, part, edits, near_dups, maud_answers)
    facts = card.card_facts(edits, part, preview=preview, proposals=proposals, near_dups=near_dups,
                            release_date=release_date)
    (part / "README.md").write_text(card.render_card(facts, tables.dataset_infos(part)), encoding="utf-8")
    (part / "CHANGELOG.md").write_text(
        card.render_changelog(CHANGELOG_BASE.read_text(encoding="utf-8"), facts), encoding="utf-8")
    digest = tables.content_digest(part)
    (part / "manifest.txt").write_text(_manifest(stage, part, edits.rows, preview=preview), encoding="utf-8")

    report = {
        "preview": preview, "content_digest": digest, "rows": len(edits.rows),
        "changed_cells": facts["changes"], "open_proposals": signed.open_proposals(proposals),
        "decisions_digest": signed.decisions_digest(proposals),
        "near_dup_groups": len(set(near_dups.values())), "steps": steps,
        "conformance": [asdict(p) for p in conformance.check_rows(edits.rows)],
    }
    if out.exists():
        shutil.rmtree(out)
    part.rename(out)
    report_path(out).write_text(
        json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def report_path(out: Path) -> Path:
    return out.with_name(out.name + "_report.json")
