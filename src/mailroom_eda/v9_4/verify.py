"""The gates of the v9.4 release candidate, re-derived from its files and the dedup stage.

Nothing the build reported is trusted: labels are compared with the stage they came from, with the
two sheets people sign, with the document text and with each other. A broken gate raises
``AssertionError``. Work that waits for a person (undecided proposals, and definition faults those
proposals would mend) does not raise; it keeps ``publish_ready`` false.
"""
from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .. import release_verify
from ..gt_presence import presence_law_problems
from ..release_sections import MATTER_LISTS
from ..v9_2_revision import gt_parquet_record
from ..v9_4_revision import EX10_SOURCE, _gate, sha256_file
from . import conformance, repairs, signed, stage_configs, tables
from .build import (
    CARRIED,
    LABEL_CHANGES,
    STAGE_DIR,
    TYPED,
    config_record,
    read_jsonl,
    read_stage,
    report_path,
)
from .core import ABSENT, NOT_APPLICABLE, POPULATED, Row, as_cell, gt, is_blank, presence

Cell = tuple[str, str, bool]  # document_id, field, top-level column
#: Recomputed from other cells; never a change of their own.
DERIVED = ("gt_presence",)


def cell_diff(old: Row, new: Row) -> dict[Cell, tuple[str, str, str, str]]:
    """``{cell: (old, new, old code, new code)}`` for every cell that differs between two rows."""
    doc, out = str(new["document_id"]), {}
    for c in {*old, *new} - {"gt_fields"}:
        if old.get(c) != new.get(c):
            out[doc, c, True] = (as_cell(old.get(c)), as_cell(new.get(c)), "", "")
    a, b, was, now = gt(old), gt(new), presence(old), presence(new)
    for f in {*a, *b, *was, *now} - set(DERIVED):
        cell = (as_cell(a.get(f)), as_cell(b.get(f)), was.get(f, ""), now.get(f, ""))
        if cell[0] != cell[1] or cell[2] != cell[3]:
            out[doc, f, False] = cell
    return out


def _check_rows(rows: Sequence[Row], base: Sequence[Row], out: Path, stage: Path) -> str:
    _gate([r["document_id"] for r in rows] == [r["document_id"] for r in base], "rows or row order changed")
    for r, b in zip(rows, base):
        for c in ("filename", "split", "expected", "doc_text", "content_sha256", "normalized_text_sha256", "metadata"):
            _gate(r.get(c) == b.get(c), f"{r['document_id']}: {c} changed")
    _gate(tables.read_config(out, "default") == tables.read_config(stage, "default"), "default changed")
    for name in CARRIED:
        _gate(sha256_file(out / name) == sha256_file(stage / name), f"{name} changed")
    return f"{len(rows)} rows, texts, ids and splits, and every default value, equal the dedup stage"


def _check_changes(rows: Sequence[Row], base: Sequence[Row], changes: Sequence[Mapping[str, Any]]) -> str:
    found: dict[Cell, tuple[str, str, str, str]] = {}
    for b, r in zip(base, rows):
        found |= cell_diff(b, r)
    logged = {(c["document_id"], c["field"], c["top"]): (c["old"], c["new"], c["old_presence"], c["new_presence"])
              for c in changes}
    _gate(len(logged) == len(changes), f"{LABEL_CHANGES} lists a cell twice")
    wrong = sorted(k for k in found.keys() | logged.keys() if found.get(k) != logged.get(k))
    _gate(not wrong, f"{len(wrong)} cells differ between the rows and {LABEL_CHANGES}, e.g. {wrong[:3]}")
    return f"the {len(found)} changed cells are exactly those {LABEL_CHANGES} lists"


def _check_signatures(rows: Sequence[Row], changes: Sequence[Mapping[str, Any]],
                      proposals: Sequence[Mapping[str, str]], *, preview: bool) -> str:
    """A cell says ``signed`` only when a sheet holds that person's decision for that value."""
    decided: dict[tuple[str, str], set[tuple[str, str]]] = {}
    sheet = [*signed._read(signed.CORRECTIONS_CSV), *(p for p in proposals if p["decision"] == "accept")]
    for r in sheet:
        decided.setdefault((r["document_id"], r["field"]), set()).add((r["gold_now"], r["decided_by"]))
    by_id = {r["document_id"]: r for r in rows}
    n = 0
    for c in changes:
        _gate(preview or c["basis"] != "preview", f"{c['document_id']}/{c['field']}: unsigned value in a release build")
        if c["basis"] == "signed" and (c["old_presence"] or c["field"] == "expected_subclass"):
            n += 1
            _gate(bool(c["signer"]), f"{c['document_id']}/{c['field']}: signed by nobody")
            _gate(any(who == c["signer"] for _, who in decided.get((c["document_id"], c["field"]), ()))
                  or c["field"] == "merger_consideration", f"{c['document_id']}/{c['field']}: no sheet holds this decision")
    for p in proposals:
        r = by_id[p["document_id"]]
        now = as_cell(r.get("expected_subclass") if p["field"] == "expected_subclass" else gt(r).get(p["field"]))
        if p["decision"] == "accept":
            _gate(now == p["gold_now"] or is_blank(now) and is_blank(p["gold_now"]),
                  f"{p['document_id']}/{p['field']}: accepted value not applied")
        elif not preview and p["field"] == "expected_subclass":
            _gate(now == p["gold_was"], f"{p['document_id']}: an undecided or rejected subclass was applied")
    return f"{n} signed cells trace to a signed sheet row; no unsigned proposal is applied" if not preview else \
        "PREVIEW: undecided proposals are applied"


def _check_codes(rows: Sequence[Row]) -> str:
    for r in rows:
        doc, codes = r["document_id"], presence(r)
        problems = presence_law_problems(codes, r["expected"], r["expected_subclass"])
        _gate(not problems, f"{doc}: {problems[:2]}")
        for f, code in codes.items():
            value = as_cell(gt(r).get(f))
            _gate(code != POPULATED or not is_blank(value), f"{doc}/{f}: populated but blank")
            _gate(code not in (ABSENT, NOT_APPLICABLE) or is_blank(value), f"{doc}/{f}: {code} but holds a value")
        refused = [f for f in repairs.refused_fields(r) if codes.get(f) == POPULATED]
        _gate(not refused, f"{doc}: the scorer refuses {refused}, coded populated")
        if r["expected"] == "contract" and r["source_corpus"] == EX10_SOURCE:
            _gate(codes["cuad_clause_labels"] != POPULATED, f"{doc}: clause labels no calibrated labeler wrote")
    return f"{sum(len(presence(r)) for r in rows)} presence codes agree with their values; no refused label is populated"


def _check_typed(rows: Sequence[Row], out: Path) -> str:
    """The parquet configs repeat the JSONL rows, and every evidence span is the document's own text."""
    want = [gt_parquet_record(r) for split in tables.SPLITS for r in rows if r["split"] == split]
    _gate(tables.read_config(out, "ground_truth")[0] == want, "ground_truth parquet differs from its JSONL")
    cells = spans = 0
    by_id = {r["document_id"]: r for r in rows}
    for name, cls in TYPED.items():
        records, _ = tables.read_config(out, name)
        _gate(sorted(r["document_id"] for r in records) == sorted(i for i, r in by_id.items() if r["expected"] == cls),
              f"{name}: not one row per {cls}")
        for rec in records:
            row = by_id[rec["document_id"]]
            codes, text = presence(row), row["doc_text"]
            _gate(all(rec[c] == row[c] for c in tables.ID_COLUMNS), f"{name}/{rec['document_id']}: identity differs")
            missing = [f for f, c in codes.items() if c in (POPULATED, ABSENT) and f not in rec["presence"]]
            _gate(not missing, f"{name}: no column for {missing}")
            for f, code in rec["presence"].items():
                want = tables.native(cls, f, gt(row).get(f)) if codes.get(f) == POPULATED else None
                _gate(code == codes.get(f, "pending_annotation") and rec[f] == want,
                      f"{name}/{rec['document_id']}/{f}: differs from ground_truth")
                cells += code == POPULATED
                for s in rec["evidence"][f]:
                    spans += 1
                    _gate(text[s["start"]:s["end"]] == s["text"] != "",
                          f"{name}/{rec['document_id']}/{f}: evidence is not the text at {s['start']}")
    for name in ("cuad_clauses", "maud_answers"):
        for r in tables.read_config(out, name)[0]:
            text = by_id[r["document_id"]]["doc_text"]
            if name == "cuad_clauses":
                _gate(text[r["start"]:r["end"]] == r["text"], f"cuad_clauses/{r['document_id']}: text is not at its offsets")
            else:
                _gate(all(0 <= s["start"] < s["end"] <= len(text) for s in r["excerpt_spans"]),
                      f"maud_answers/{r['document_id']}: a span outside the text")
    return f"{cells} typed labels equal ground_truth; {spans} evidence spans equal the text at their offsets"


def _check_relations(rows: Sequence[Row]) -> str:
    links: dict[str, set[str]] = {}
    for r in rows:
        targets = r.get("related_document_ids") or []
        links[r["document_id"]] = set(targets)
        _gate(bool(targets) == bool(r.get("matter_id")), f"{r['document_id']}: matter and relations disagree")
        for c in MATTER_LISTS:
            _gate(json.loads(gt(r).get(c) or "[]") == list(r.get(c) or []), f"{r['document_id']}: {c} mirror differs")
    for doc, targets in links.items():
        _gate(all(doc in links.get(t, ()) and t != doc for t in targets), f"{doc}: a relation is not mutual")
    return f"{sum(map(bool, links.values()))} documents in {len({r['matter_id'] for r in rows} - {''})} matters, every relation mutual"


def _check_stage_configs(rows: Sequence[Row], out: Path, stage: Path) -> str:
    before, after = (tuple(read_jsonl(d / f"{n}.jsonl") for n in stage_configs.COLUMNS) for d in (stage, out))
    problems = stage_configs.verify(before, after, rows)
    _gate(not problems, "; ".join(problems[:3]))
    for name, part in zip(stage_configs.COLUMNS, after):
        got, schema = tables.read_config(out, name)
        _gate(tuple(schema.names) == stage_configs.COLUMNS[name], f"{name}: columns differ")
        want = [config_record(r, schema) for s in tables.SPLITS for r in part if r["split"] == s]
        _gate(got == want, f"{name}: parquet differs from its JSONL")
    return "bundles, streams and fixtures copy the revised labels and nothing else changed"


def verify_release_stage(out: Path, stage: Path = STAGE_DIR) -> dict[str, Any]:
    """``{"gates": {name: verdict}, "publish_ready": bool, "blocking": [...]}``. Raise on a broken gate."""
    out = Path(out)
    base, rows = read_stage(stage), read_jsonl(out / "ground_truth_hardened.jsonl")
    changes, proposals = read_jsonl(out / LABEL_CHANGES), signed.load_proposals()
    preview = "PREVIEW" in (out / "manifest.txt").read_text(encoding="utf-8").split("\nsha256 ", 1)[0]
    gates = {
        "1_rows": _check_rows(rows, base, out, stage),
        "2_change_log": _check_changes(rows, base, changes),
        "3_signatures": _check_signatures(rows, changes, proposals, preview=preview),
        "4_codes": _check_codes(rows),
        "5_typed_and_evidence": _check_typed(rows, out),
        "6_relations": _check_relations(rows),
        "7_stage_configs": _check_stage_configs(rows, out, stage),
    }
    findings = release_verify.check_invariants(out)
    _gate(not findings, "; ".join(map(str, findings[:5])))
    gates["8_release_invariants"] = f"{len(release_verify.INVARIANTS)} checks every Hub release must pass, manifest included"

    report = json.loads(report_path(out).read_text(encoding="utf-8"))
    _gate(tables.content_digest(out) == report["content_digest"], "the report was not written for these files")
    gates["9_content_digest"] = report["content_digest"]

    waiting = {(p["document_id"], p["field"]) for p in proposals if not (p["decision"] and p["decided_by"])}
    faults = conformance.check_rows(rows)
    broken = [p for p in faults if preview or (p.document_id, p.field) not in waiting]
    _gate(not broken, f"{len(broken)} labels break their definition, e.g. {broken[:3]}")
    gates["10_definitions"] = f"0 labels break a checked definition that no open proposal mends ({len(faults)} wait for one)"

    by_basis = Counter(c["basis"] for c in changes)
    blocking = ["preview build"] if preview else []
    if waiting:
        blocking.append(f"{len(waiting)} label proposals undecided")
    gates["11_decisions"] = f"{len(waiting)} of {len(proposals)} proposals undecided; changed cells by basis {dict(sorted(by_basis.items()))}"
    return {"gates": gates, "publish_ready": not blocking, "blocking": blocking}
