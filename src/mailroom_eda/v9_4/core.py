"""Shared row access and the change log every v9.4 step writes through.

A step never assigns to a row directly: it calls :meth:`Edits.set`, so a cell cannot change
without a record of the old value, the new value, the rule and who or what decided it.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

POPULATED = "populated"
ABSENT = "schema_documented_absence"
PENDING = "pending_annotation"
NOT_APPLICABLE = "not_applicable"
CODES = (POPULATED, ABSENT, PENDING, NOT_APPLICABLE)

#: How a change was decided. ``rule``: computed from the document by code. ``expert``: copied
#: from an upstream human annotation. ``signed``: a person signed this exact cell.
#: ``preview``: an unsigned proposal, applied only in a preview build that cannot be published.
BASES = ("rule", "expert", "signed", "preview")
#: Provenance of a cell a person decided or a proposal set. ``kept:<signer>``: a person rejected the
#: proposal for it, so the published value stays; nothing changed, so the change log has no entry.
DECIDED = ("signed:", "preview:", "kept:")

Row = dict[str, Any]


def gt(row: Mapping[str, Any]) -> dict[str, Any]:
    """The row's ``gt_fields`` dict (the live object, not a copy)."""
    g = row.get("gt_fields")
    if not isinstance(g, dict):
        raise TypeError(f"{row.get('document_id')}: gt_fields is not a dict")
    return g


def presence(row: Mapping[str, Any]) -> dict[str, str]:
    """A copy of the row's ``gt_presence`` map."""
    raw = gt(row).get("gt_presence") or "{}"
    return dict(json.loads(raw) if isinstance(raw, str) else raw)


def as_cell(value: Any) -> str:
    """A label as ``gt_fields`` stores it: a string; lists and dicts as JSON text."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def is_blank(value: Any) -> bool:
    return as_cell(value).strip() in ("", "[]", "{}")


@dataclass(frozen=True)
class Change:
    """One changed cell. ``field`` is a ``gt_fields`` key, or a top-level column when ``top``."""

    document_id: str
    filename: str
    split: str
    doc_class: str
    field: str
    top: bool
    old: str
    new: str
    old_presence: str
    new_presence: str
    basis: str
    rule: str
    reason: str
    signer: str


class Edits:
    """The rows being revised, plus every change, evidence span and provenance recorded so far."""

    def __init__(self, rows: Iterable[Row]) -> None:
        self.rows: list[Row] = list(rows)
        self.by_id: dict[str, Row] = {str(r["document_id"]): r for r in self.rows}
        if len(self.by_id) != len(self.rows):
            raise ValueError("duplicate document_id")
        self.changes: list[Change] = []
        #: (document_id, field) -> [{"start", "end", "text"}] with text == doc_text[start:end]
        self.evidence: dict[tuple[str, str], list[dict[str, Any]]] = {}
        #: (document_id, field) -> "<basis>:<signer or rule>" of the last change, or "kept:<signer>"
        self.provenance: dict[tuple[str, str], str] = {}

    def set(self, row: Row, field: str, value: Any, code: str | None = None, *, rule: str, reason: str,
            basis: str = "rule", signer: str = "", spans: Sequence[tuple[int, int]] = ()) -> bool:
        """Set ``gt_fields[field]`` and its presence code; return whether anything changed.

        ``code`` defaults to ``populated`` for a value and must be given for a blank.
        ``spans`` are ``(start, end)`` offsets into ``doc_text``.
        """
        if basis not in BASES:
            raise ValueError(f"unknown basis {basis!r}")
        new = as_cell(value)
        if code is None:
            if is_blank(new):
                raise ValueError(f"{row['document_id']}/{field}: a blank value needs a presence code")
            code = POPULATED
        if code not in CODES:
            raise ValueError(f"{row['document_id']}/{field}: unknown presence code {code!r}")
        if code == POPULATED and is_blank(new):
            raise ValueError(f"{row['document_id']}/{field}: populated but blank")
        if code in (ABSENT, NOT_APPLICABLE) and not is_blank(new):
            raise ValueError(f"{row['document_id']}/{field}: {code} but has a value")
        g, codes = gt(row), presence(row)
        text = str(row["doc_text"])
        found = []
        for a, b in spans:
            if not 0 <= a < b <= len(text):
                raise ValueError(f"{row['document_id']}/{field}: span {a}:{b} is outside the text")
            found.append({"start": a, "end": b, "text": text[a:b]})
        old, old_code = g.get(field), codes.get(field, "")
        key = (str(row["document_id"]), field)
        if found:
            self.evidence[key] = found
        elif old is None or as_cell(old) != new:
            self.evidence.pop(key, None)
        if old_code == code and isinstance(old, str) and old == new:
            return False
        g[field] = new
        codes[field] = code
        g["gt_presence"] = json.dumps(codes, sort_keys=True)
        self.provenance[key] = f"{basis}:{signer or rule}"
        self._log(row, field, False, old, new, old_code, code, basis, rule, reason, signer)
        return True

    def set_meta(self, row: Row, field: str, value: Any, *, rule: str, reason: str, basis: str = "rule",
                 signer: str = "") -> bool:
        """Set a ``gt_fields`` key that carries no presence code (``intent_source``, ...)."""
        g = gt(row)
        old, new = g.get(field), as_cell(value)
        if old == new:
            return False
        g[field] = new
        self._log(row, field, False, old, new, "", "", basis, rule, reason, signer)
        return True

    def set_top(self, row: Row, column: str, value: Any, *, rule: str, reason: str, basis: str = "rule",
                signer: str = "") -> bool:
        """Set a top-level column (``expected_subclass``, ``annotation_reviewer``, matter lists)."""
        if column in ("document_id", "filename", "split", "expected", "doc_text", "content_sha256"):
            raise ValueError(f"{column} never changes in v9.4")
        old = row.get(column)
        if old == value:
            return False
        row[column] = value
        self.provenance[(str(row["document_id"]), column)] = f"{basis}:{signer or rule}"
        self._log(row, column, True, old, as_cell(value), "", "", basis, rule, reason, signer)
        return True

    def _log(self, row: Row, field: str, top: bool, old: Any, new: str, old_code: str, code: str,
             basis: str, rule: str, reason: str, signer: str) -> None:
        self.changes.append(Change(
            str(row["document_id"]), str(row["filename"]), str(row["split"]), str(row["expected"]), field,
            top, as_cell(old), new, old_code, code, basis, rule, reason, signer))

    def net_changes(self) -> list[Change]:
        """One record per changed cell: first old value to last new value, no-ops dropped.

        The record names the last write. When that is a rule that changed only the presence code, and
        something other than a rule wrote the value, it names the writer of the value instead.
        """
        first: dict[tuple[str, str, bool], Change] = {}
        last: dict[tuple[str, str, bool], Change] = {}
        valued: dict[tuple[str, str, bool], Change] = {}
        for c in self.changes:
            k = (c.document_id, c.field, c.top)
            first.setdefault(k, c)
            last[k] = c
            if c.old != c.new:
                valued[k] = c
        out = []
        for k, c in last.items():
            f, by = first[k], valued.get(k, c)
            if by.basis == "rule" or c.basis != "rule":
                by = c
            if (f.old, f.old_presence) != (c.new, c.new_presence):
                out.append(replace(c, old=f.old, old_presence=f.old_presence, basis=by.basis, rule=by.rule,
                                   reason=by.reason, signer=by.signer))
        return sorted(out, key=lambda c: (c.document_id, c.top, c.field))


def decided(edits: Edits, doc: str, field: str) -> bool:
    """Whether a person decided this cell, or a preview proposal set it: no rule may overwrite it."""
    return edits.provenance.get((doc, field), "").startswith(DECIDED)
