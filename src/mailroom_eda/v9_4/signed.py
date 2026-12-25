"""Apply the label corrections a person signed, and the proposals waiting for a signature.

Both sheets name the value they replace (``gold_was``). If the row holds anything else, the reader
judged a different label, so the whole sheet is refused and nothing is written. Every check runs
before the first edit.
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path

from ..config import ROOT
from .core import ABSENT, NOT_APPLICABLE, PENDING, POPULATED, Edits, Row, as_cell, gt, is_blank

AUDITS = ROOT / "docs" / "reports" / "audits"
CORRECTIONS_CSV = AUDITS / "v9_4_signed_corrections.csv"
PROPOSALS_CSV = AUDITS / "v9_4_label_proposals.csv"

SCOPE = "v9.4"
SUBCLASS = "expected_subclass"
#: ``intent_source`` of an unsigned intent in a preview build. It is not in the release vocabulary,
#: so a preview row can never pass for a signed one.
PREVIEW_SOURCE = "preview_unsigned"
#: Fields that must be copied as the document prints them.
AS_PRINTED = ("entity_name", "insurer")

Record = Mapping[str, str]


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _find(text: str, quote: str) -> list[tuple[int, int]]:
    """The span of ``quote`` in ``text``, whatever the line breaks and spacing; ``[]`` if it is not there."""
    words = quote.split()
    m = re.search(r"\s+".join(map(re.escape, words)), text) if words else None
    return [m.span()] if m else []


def _current(row: Row, field: str) -> str:
    return as_cell(row.get(field) if field == SUBCLASS else gt(row).get(field))


def _problems(records: Sequence[Record], edits: Edits) -> list[str]:
    """Why these records cannot be written to these rows, one message per fault."""
    out: list[str] = []
    seen: Counter[tuple[str, str]] = Counter((r["document_id"], r["field"]) for r in records)
    out += [f"{doc}/{field}: {n} records for one cell" for (doc, field), n in seen.items() if n > 1]
    for r in records:
        name, field, new, code = f"{r['document_id']}/{r['field']}", r["field"], r["gold_now"], r["presence_now"]
        row = edits.by_id.get(r["document_id"])
        if row is None:
            out.append(f"{name}: no such document")
            continue
        out += [f"{name}: {key} is {r[key]!r}, the row has {row[col]!r}"
                for key, col in (("filename", "filename"), ("split", "split"), ("doc_class", "expected"))
                if key in r and r[key] != row[col]]
        if (now := _current(row, field)) != r["gold_was"]:
            out.append(f"{name}: gold_was {r['gold_was']!r} but the row has {now!r}")
        if code not in ("", POPULATED, ABSENT, PENDING, NOT_APPLICABLE):
            out.append(f"{name}: unknown presence code {code!r}")
        elif is_blank(new) != (code in (ABSENT, PENDING, NOT_APPLICABLE)):
            out.append(f"{name}: value {new!r} does not fit presence {code!r}")
        elif field in AS_PRINTED and new and not _find(str(row["doc_text"]), new):
            out.append(f"{name}: {new!r} is not printed in the document")
    return out


def _write(edits: Edits, row: Row, r: Record, *, rule: str, basis: str, signer: str) -> None:
    """Write one checked record, and in the same step everything whose truth depends on it."""
    field, new, text = r["field"], r["gold_now"], str(row["doc_text"])
    how = {"rule": rule, "reason": r["reason"], "basis": basis, "signer": signer}
    signed = basis == "signed"
    if field == SUBCLASS:
        edits.set_top(row, SUBCLASS, new, **how)
        if row["expected"] == "correspondence":
            # It named the marker behind the old subclass. The quote is the marker behind the new one.
            edits.set_meta(row, "label_evidence", r.get("evidence", ""), **how)
    else:
        spans = _find(text, new) if field in AS_PRINTED else _find(text, r.get("evidence", "")) if new else []
        edits.set(row, field, new, r["presence_now"] or None, spans=spans, **how)
    if field == "intent":
        meta = (("intent_source", "manual"), ("intent_status", "manual"), ("intent_confidence", "1.0"))
        if not signed:
            meta = (("intent_source", PREVIEW_SOURCE), ("intent_status", PREVIEW_SOURCE), ("intent_confidence", ""))
        for key, value in meta:
            edits.set_meta(row, key, value, **how)
        if signed:
            for column, value in (("annotation_method", "human_annotated"), ("annotation_model", ""),
                                  ("annotation_reviewer", "human"), ("annotation_confidence", "1.0")):
                edits.set_top(row, column, value, **how)
    if row["expected"] == "corporate_record" and field in (SUBCLASS, "entity_name"):
        from .repairs import rederive_corporate

        # The person signed this cell, not the ones derived from it: those are a rule's, unless
        # either cell they are derived from is still an unsigned proposal, whichever came first.
        unsigned = any(edits.provenance.get((r["document_id"], f), "").startswith("preview:")
                       for f in (SUBCLASS, "entity_name"))
        rederive_corporate(edits, row, basis="preview" if unsigned else "rule", signer="",
                           reason=f"follows the {'signed' if signed else 'proposed'} {field}")


def _refuse(sheet: str, problems: Sequence[str]) -> None:
    if problems:
        raise ValueError(f"{sheet}: {len(problems)} refused, nothing applied:\n  " + "\n  ".join(problems))


def apply_corrections(edits: Edits, path: Path = CORRECTIONS_CSV) -> dict[str, int]:
    """Apply every signed correction; return the number applied per field. Any fault raises."""
    records = _read(path)
    _refuse(path.name, _problems(records, edits) + [
        f"{r['document_id']}/{r['field']}: not signed" for r in records if not r["decided_by"].strip()])
    for r in records:
        _write(edits, edits.by_id[r["document_id"]], r, rule="signed_correction", basis="signed",
               signer=r["decided_by"].strip())
    return dict(sorted(Counter(r["field"] for r in records).items()))


def load_proposals(path: Path = PROPOSALS_CSV) -> list[dict[str, str]]:
    """The proposal sheet, with ``decision`` and ``decided_by`` trimmed and the decision lower-cased."""
    rows = _read(path)
    for r in rows:
        r["decision"], r["decided_by"] = r["decision"].strip().lower(), r["decided_by"].strip()
    return rows


def proposal_problems(rows: Sequence[Record], edits: Edits) -> list[str]:
    """Every reason the sheet cannot be applied. A rejected row is only checked for its signature."""
    out = []
    for r in rows:
        name = f"{r['document_id']}/{r['field']}"
        if r["scope"] != SCOPE:
            out.append(f"{name}: scope {r['scope']!r} is not {SCOPE}")
        if r["decision"] not in ("", "accept", "reject"):
            out.append(f"{name}: unknown decision {r['decision']!r}")
        if bool(r["decision"]) != bool(r["decided_by"]):
            out.append(f"{name}: half signed (decision {r['decision']!r}, decided_by {r['decided_by']!r})")
    return out + _problems([r for r in rows if r["decision"] != "reject"], edits)


def open_proposals(proposals: Sequence[Record]) -> int:
    """Proposals no person has decided. A release needs 0."""
    return sum(not (r["decision"] and r["decided_by"]) for r in proposals)


def apply_proposals(edits: Edits, proposals: Sequence[Record], *, preview: bool = False) -> dict[str, int]:
    """Apply the accepted proposals and, in a preview, the undecided ones. Any fault raises.

    Return how many were ``signed``, ``preview``, ``rejected`` and left ``open``.
    """
    _refuse(PROPOSALS_CSV.name, proposal_problems(proposals, edits))
    done = dict.fromkeys(("signed", "preview", "rejected", "open"), 0)
    for r in proposals:
        outcome = {"accept": "signed", "reject": "rejected"}.get(r["decision"], "preview" if preview else "open")
        done[outcome] += 1
        if outcome in ("signed", "preview"):
            _write(edits, edits.by_id[r["document_id"]], r, rule="label_proposal", basis=outcome,
                   signer=r["decided_by"])
    return done
