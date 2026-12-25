"""Apply the label corrections a person signed, and the proposals waiting for a signature.

Both sheets name the value they replace (``gold_was``). If the row holds anything else, the reader
judged a different label, so the whole sheet is refused and nothing is written. Every check runs
before the first edit.

A person decides a proposal with one of three words. ``accept`` writes ``gold_now``. ``amend``
writes ``amended_value`` instead, which may be the published value, to confirm it. ``reject`` keeps
the published value. The word ``ABSENT`` as ``amended_value`` says that the document states no value.
A label that breaks its definition never ships, so a decision that leaves one is refused by name
(:func:`broken_decisions`).
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from itertools import product
from pathlib import Path

from ..config import ROOT
from ..gt_presence import V9_4_FIELDS_BY_CLASS
from ..labeling.registry import class_fields
from .conformance import INTENT_LABELS, _subclass_names, check_row
from .core import ABSENT, NOT_APPLICABLE, PENDING, POPULATED, Edits, Row, as_cell, gt, is_blank, presence
from .expert_labels import printed_dates

AUDITS = ROOT / "docs" / "reports" / "audits"
CORRECTIONS_CSV = AUDITS / "v9_4_signed_corrections.csv"
PROPOSALS_CSV = AUDITS / "v9_4_label_proposals.csv"

#: What a proposal says. ``check`` is computed from these columns, so an edit to one is noticed.
PROPOSED = ("document_id", "filename", "split", "doc_class", "field", "gold_was", "gold_now", "presence_now",
            "scope", "certainty", "reason", "evidence", "second_reading")
#: What the person who decides fills in.
SIGNING = ("decision", "amended_value", "decided_by", "decided_utc")
COLUMNS = (*PROPOSED, *SIGNING, "check")
#: :func:`digest` of the committed proposals: no row may go missing or be added while it is signed.
PROPOSALS_DIGEST = "61c5219eb320eba636b245cb4b5519ccb11866dcdaf04f100ea35e336c6ccd04"

SCOPE = "v9.4"
SUBCLASS = "expected_subclass"
#: ``intent_source`` of an unsigned intent in a preview build. It is not in the release vocabulary,
#: so a preview row can never pass for a signed one.
PREVIEW_SOURCE = "preview_unsigned"
#: Fields that must be copied as the document prints them.
AS_PRINTED = ("entity_name", "insurer")
#: The conformance rules a value fails by its own form, whatever the other cells hold.
FORM_RULES = ("date_format", "money_format", "not_a_list", "not_a_map", "outside_vocabulary", "unknown_subclass")
#: The conformance rules that compare a label with another one of the same document.
CROSS_RULES = ("not_the_subclass_value", "template_label", "foreign_field", "not_the_source_table", "not_denied")
#: What the rules expect, in words for the person who amends a value.
FORM_HINTS = {"date_format": "write YYYY-MM-DD", "money_format": "write an amount such as 25000000.00",
              "not_a_list": 'write a list such as ["first", "second"]'}
#: ``amended_value`` for "the document states no value"; some fields always have one (:func:`_never_absent`).
ABSENT_WORD = "ABSENT"
#: What each decision does with the cell. A blank decision leaves it open.
OUTCOMES = {"accept": "signed", "amend": "signed", "reject": "rejected"}

Record = Mapping[str, str]


class SheetError(ValueError):
    """Something the person who fills in the sheet must put right; the message names the rows."""


def _read(path: Path, columns: Sequence[str] = ()) -> list[dict[str, str]]:
    """The rows of a sheet, with or without a byte order mark. ``columns``: its exact header, if checked."""
    how = "save the sheet as CSV UTF-8, comma separated, with its header row unchanged"
    try:
        with path.open(encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh, strict=True)
            header, rows = list(reader.fieldnames or ()), list(reader)
    except (UnicodeDecodeError, csv.Error) as e:
        raise SheetError(f"{path.name}: {e}; {how}") from None
    if columns and header != list(columns):
        raise SheetError(f"{path.name}: expected the columns {', '.join(columns)}; found {', '.join(header)}; {how}")
    if uneven := [i for i, r in enumerate(rows, 1) if None in r or None in r.values()]:
        raise SheetError(f"{path.name}: rows {uneven[:10]} do not have one value per column; {how}")
    return [r for r in rows if any(r.values())]  # a spreadsheet may add empty rows at the end


def row_check(record: Record) -> str:
    """The checksum of what a proposal says; the decision columns are not part of it."""
    said = json.dumps([record[c] for c in PROPOSED], ensure_ascii=False)
    return "c-" + hashlib.sha256(said.encode("utf-8")).hexdigest()[:12]


def digest(records: Iterable[Record]) -> str:
    """One sha256 for a whole sheet, whatever its row order and whoever has signed it."""
    return hashlib.sha256("\n".join(sorted(map(row_check, records))).encode("utf-8")).hexdigest()


def write_sheet(records: Iterable[Record], path: Path) -> None:
    """Write a proposal sheet with its ``check`` column filled in."""
    with path.open("w", encoding="utf-8", newline="") as fh:
        out = csv.writer(fh, quoting=csv.QUOTE_ALL, lineterminator="\n")
        out.writerow(COLUMNS)
        out.writerows([*(r[c] for c in COLUMNS[:-1]), row_check(r)] for r in records)


def decisions_digest(records: Iterable[Record]) -> str:
    """One sha256 for what has been decided, so that a build made before a later decision is noticed."""
    said = sorted(json.dumps([r[c] for c in ("document_id", "field", *SIGNING)]) for r in records)
    return hashlib.sha256("\n".join(said).encode("utf-8")).hexdigest()


def _says_absent(record: Record) -> bool:
    return record.get("decision") == "amend" and record["amended_value"].upper() == ABSENT_WORD


def final_value(record: Record) -> str:
    """What an accepted or amended record writes."""
    if _says_absent(record):
        return ""
    return record["amended_value"] if record.get("decision") == "amend" else record["gold_now"]


def final_code(record: Record) -> str:
    """The presence code that goes with :func:`final_value`."""
    if _says_absent(record):
        return ABSENT
    return POPULATED if record.get("decision") == "amend" else record["presence_now"]


def _find(text: str, quote: str, *, whole: bool = False) -> list[tuple[int, int]]:
    """The span of ``quote`` in ``text``, whatever the line breaks and spacing; ``[]`` if it is not there.

    ``whole``: as whole words, so "Acme Corporation" does not print "Acme Corp". Extracted small
    capitals such as "A CME C ORP." print "ACME CORP.".
    """
    patterns = [r"\s+".join(map(re.escape, quote.split()))]
    if not patterns[0]:
        return []
    if whole:  # an underscore beside the quote is markdown, not part of a word
        end = r"(?![^\W_])" if quote.rstrip()[-1].isalnum() else ""
        spaced = r"\s*".join(map(re.escape, "".join(quote.split())))
        patterns = [rf"(?<![^\W_]){p}{end}" for p in (patterns[0], spaced)]
    m = next(filter(None, (re.search(p, text) for p in patterns)), None)
    return [m.span()] if m else []


def _current(row: Row, field: str) -> str:
    return as_cell(row.get(field) if field == SUBCLASS else gt(row).get(field))


def _name(record: Record) -> str:
    return f"{record['document_id']}/{record['field']}"


def _cell_problems(records: Sequence[Record], edits: Edits) -> list[str]:
    """Records that do not name one existing cell each and the value it holds."""
    seen = Counter(map(_name, records))
    out = [f"{name}: {n} records for one cell" for name, n in seen.items() if n > 1]
    for r in records:
        row = edits.by_id.get(r["document_id"])
        if row is None:
            out.append(f"{_name(r)}: no such document")
            continue
        out += [f"{_name(r)}: {key} is {r[key]!r}, the row has {row[col]!r}"
                for key, col in (("filename", "filename"), ("split", "split"), ("doc_class", "expected"))
                if key in r and r[key] != row[col]]
        if (now := _current(row, r["field"])) != r["gold_was"]:
            out.append(f"{_name(r)}: gold_was {r['gold_was']!r} but the row has {now!r}")
    return out


def _form_problems(row: Row, field: str, value: str) -> list[str]:
    """Why ``value`` cannot be a value of ``field``: not a date, not a word of its closed list, ..."""
    trial = {**row, SUBCLASS: value} if field == SUBCLASS else {**row, "gt_fields": {**gt(row), field: value}}
    words = {SUBCLASS: _subclass_names().get(str(row["expected"]), {}), "intent": INTENT_LABELS.get(row["expected"], ())}
    hints = FORM_HINTS | dict.fromkeys(("unknown_subclass", "outside_vocabulary"),
                                       f"use one of: {', '.join(words[field])}" if words.get(field) else "")
    return [f"{value!r} breaks {p.rule}" + (f"; {hints[p.rule]}" if hints.get(p.rule) else "")
            for p in check_row(trial) if p.field == field and p.rule in FORM_RULES]


_UNITS = {"": 1, "thousand": 10**3, "million": 10**6, "billion": 10**9}


def _prints_date(text: str, day: date) -> bool:
    if day.isoformat() in text or day.isoformat() in {d for d, _ in printed_dates(text)}:
        return True
    # A form no pattern reads, such as "this 5 th day of the month of May, in the year 2014".
    month, near = rf"\b{day:%b}[a-z]*\b", r"[\s\S]{0,40}?"
    number = rf"(?<!\d)0?{day.day}(?!\d)"
    return bool(re.search(rf"(?i){number}{near}{month}{near}{day.year}|{month}{near}{number}{near}{day.year}",
                          " ".join(text.split())))


def _amended_but_unprinted(row: Row, field: str, value: str) -> bool:
    """Whether a value a person typed for a field v9.4 adds is nowhere in the document: most likely a slip.

    A date counts in any form :func:`expert_labels.printed_dates` reads, or as the month and the day
    or year close together. An amount counts in full or with the unit printed after it. Summaries
    are not checked: they are the signer's own words.
    """
    cls, text = str(row["expected"]), str(row["doc_text"])
    kind = class_fields(cls).get(field, {}).get("type", "label")
    if kind == "date":
        return not _prints_date(text, date.fromisoformat(value))
    if field not in V9_4_FIELDS_BY_CLASS.get(cls, ()) or field in ("merger_consideration", "claim_checklist"):
        return False
    if kind == "money":
        return Decimal(value) not in {Decimal(n.replace(",", "")) * _UNITS[unit.lower()] for n, unit in re.findall(
            r"(\d[\d,]*(?:\.\d+)?)(?:\s*(thousand|million|billion)\b)?", text, re.IGNORECASE)}
    return not all(_find(text, v, whole=True) for v in (json.loads(value) if kind.startswith("entity_list") else [value]))


def _never_absent(cls: str, field: str) -> bool:
    return field in (SUBCLASS, "intent") or class_fields(cls).get(field, {}).get("absence") == "never_absent"


def _value_problems(records: Sequence[Record], edits: Edits) -> list[str]:
    """Records whose value cannot be written to the row they name."""
    out = []
    for r in records:
        name, field, new, code = _name(r), r["field"], final_value(r), final_code(r)
        row = edits.by_id.get(r["document_id"])
        if row is None:
            continue  # reported by _cell_problems
        if code not in ("", POPULATED, ABSENT, PENDING, NOT_APPLICABLE):
            out.append(f"{name}: unknown presence code {code!r}")
        elif _says_absent(r) and _never_absent(str(row["expected"]), field):
            out.append(f"{name}: {ABSENT_WORD} does not fit; every document has one")
        elif is_blank(new) != (code in (ABSENT, PENDING, NOT_APPLICABLE)):
            out.append(f"{name}: value {new!r} does not fit presence {code!r}")
        elif field in AS_PRINTED and new and not _find(str(row["doc_text"]), new, whole=True):
            out.append(f"{name}: {new!r} is not printed in the document")
        elif not is_blank(new):
            wrong = _form_problems(row, field, new)
            if not wrong and r.get("decision") == "amend" and _amended_but_unprinted(row, field, new):
                wrong = [f"{new!r} is not printed in the document"]
            out += [f"{name}: {p}" for p in wrong]
    return out


def _spans(row: Row, record: Record) -> list[tuple[int, int]]:
    """Where the document shows the new value: the value itself, or the quote that supports it.

    The quote supports the proposed value, so an amended one has only itself. A class word such as
    ``notice`` is not evidence where the text happens to use the word.
    """
    field, new, text = record["field"], final_value(record), str(row["doc_text"])
    if field in AS_PRINTED:
        return _find(text, new, whole=True)
    if record.get("decision") != "amend":
        return _find(text, record.get("evidence", "")) if new else []
    kind = class_fields(str(row["expected"])).get(field, {}).get("type", "label")
    return [] if kind == "label" else _find(text, new, whole=True)


def _write(edits: Edits, row: Row, r: Record, *, rule: str, basis: str, signer: str) -> None:
    """Write one checked record, and in the same step everything whose truth depends on it."""
    field, new = r["field"], final_value(r)
    reason = r["reason"] if new == r["gold_now"] else f"the signer's own value; proposed was {r['gold_now']!r}"
    how = {"rule": rule, "reason": reason, "basis": basis, "signer": signer}
    signed = basis == "signed"
    if field == SUBCLASS:
        if edits.set_top(row, SUBCLASS, new, **how) and row["expected"] == "correspondence":
            # It named the marker behind the old subclass. The quote is the marker behind the proposed one.
            edits.set_meta(row, "label_evidence", r.get("evidence", "") if new == r["gold_now"] else "", **how)
    else:
        edits.set(row, field, new, final_code(r) or None, spans=_spans(row, r), **how)
    if signed:  # also where the person confirmed the value the cell already had
        edits.provenance[(r["document_id"], field)] = f"signed:{signer}"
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
        raise SheetError(f"{sheet}: {len(problems)} refused, nothing applied:\n  " + "\n  ".join(problems))


def apply_corrections(edits: Edits, path: Path = CORRECTIONS_CSV) -> dict[str, int]:
    """Apply every signed correction; return the number applied per field. Any fault raises."""
    records = _read(path)
    _refuse(path.name, _cell_problems(records, edits) + _value_problems(records, edits) + [
        f"{_name(r)}: not signed" for r in records if not r["decided_by"].strip()])
    for r in records:
        _write(edits, edits.by_id[r["document_id"]], r, rule="signed_correction", basis="signed",
               signer=r["decided_by"].strip())
    return dict(sorted(Counter(r["field"] for r in records).items()))


def load_proposals(path: Path = PROPOSALS_CSV, digest: str | None = None) -> list[dict[str, str]]:
    """The proposal sheet, its decision columns trimmed. Raise unless every row says what was proposed.

    A spreadsheet program that rewrote an amount or a date (6000000.00 to 6000000) is forgiven where
    the row's checksum proves the original.

    ``digest`` is the :func:`digest` the sheet must have: ``PROPOSALS_DIGEST`` for the committed
    sheet, and not checked for another one unless given.
    """
    rows = _read(path, COLUMNS)
    for r in rows:
        r.update(next((was for was in _reformatted(r) if row_check({**r, **was}) == r["check"]), {}))
    if altered := [_name(r) for r in rows if row_check(r) != r["check"]]:
        raise SheetError(f"{path.name}: {len(altered)} rows changed outside the columns {', '.join(SIGNING)}; "
                         "restore them, and give another value with 'amend':\n  " + "\n  ".join(altered))
    _refuse_other_rows(path, rows, digest or (PROPOSALS_DIGEST if path == PROPOSALS_CSV else None))
    for r in rows:
        r.update({c: r[c].strip() for c in SIGNING})
        r["decision"] = r["decision"].lower()
        if class_fields(r["doc_class"]).get(r["field"], {}).get("type") == "money":
            r["amended_value"] = _amount(r["amended_value"])
    return rows


def _amount(value: str) -> str:
    """``$25,000,000`` or ``25000000`` as ``25000000.00``; anything else as it is."""
    plain = re.fullmatch(r"\$?\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d{1,2})?", value)
    return f"{Decimal(plain[1].replace(',', '') + (plain[2] or '')):.2f}" if plain else value


def _reformatted(record: Record) -> Iterator[dict[str, str]]:
    """What the two value cells may have held before a spreadsheet program rewrote them."""
    def before(cell: str) -> list[str]:
        out = [cell, _amount(cell)]
        if m := re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", cell):
            out += [f"{m[3]}-{int(a):02d}-{int(b):02d}" for a, b in ((m[1], m[2]), (m[2], m[1]))]
        return out

    for was, now in product(before(record["gold_was"]), before(record["gold_now"])):
        yield {"gold_was": was, "gold_now": now}


def _refuse_other_rows(path: Path, rows: Sequence[Record], want: str | None) -> None:
    if want and digest(rows) != want:
        raise SheetError(f"{path.name}: rows are missing or were added ({len(rows)} rows found); restore the "
                         "committed sheet and copy the decisions into it")


def _signing_problems(record: Record) -> list[str]:
    """What is wrong with the decision columns of one record."""
    decision, value, who = record["decision"], record.get("amended_value", ""), record["decided_by"]
    when = record.get("decided_utc", "")
    out = []
    if record["scope"] != SCOPE:
        out.append(f"scope {record['scope']!r} is not {SCOPE}")
    if decision not in ("", *OUTCOMES):
        out.append(f"unknown decision {decision!r}; use accept, amend or reject")
    if bool(decision) != bool(who):
        out.append(f"half signed (decision {decision!r}, decided_by {who!r})")
    if when and not decision and not who:
        out.append(f"half signed (decided_utc {when!r} without a decision)")
    if decision == "amend" and is_blank(value):
        out.append("amend needs an amended_value")
    if decision != "amend" and value:
        out.append(f"amended_value {value!r} without the decision 'amend'")
    if when and not _is_date(when):
        out.append(f"decided_utc {when!r} is not an ISO date or time such as 2026-12-25")
    return out


def _is_date(value: str) -> bool:
    try:
        return bool(datetime.fromisoformat(value))
    except ValueError:
        return False


def proposal_problems(rows: Sequence[Record], edits: Edits) -> list[str]:
    """Every reason the sheet cannot be applied. The new value of a rejected row is not checked."""
    signing = [f"{_name(r)}: {p}" for r in rows for p in _signing_problems(r)]
    return signing + _cell_problems(rows, edits) + _value_problems(
        [r for r in rows if r["decision"] != "reject"], edits)


def open_proposals(proposals: Sequence[Record]) -> int:
    """Proposals no person has decided. A release needs 0."""
    return sum(not (r["decision"] and r["decided_by"]) for r in proposals)


def apply_proposals(edits: Edits, proposals: Sequence[Record], *, preview: bool = False) -> dict[str, int]:
    """Apply the accepted and amended proposals and, in a preview, the undecided ones. Any fault raises.

    A proposal may replace a value an earlier correction signed: it was judged against that value.
    A rejected one marks its cell ``kept``, so that no rule changes it. One rule still does: an
    ``intent`` a heuristic guessed becomes ``pending_annotation``, because the scorer takes no such
    intent as truth and a reject only says that the proposed one is not better. A person who read
    the document and confirms the published intent enters it with ``amend``.

    Return how many were ``signed``, ``preview``, ``rejected`` and left ``open``.
    """
    _refuse(PROPOSALS_CSV.name, proposal_problems(proposals, edits))
    done = dict.fromkeys(("signed", "preview", "rejected", "open"), 0)
    for r in proposals:
        if r["decision"] == "reject":
            _keep(edits, r)
    for r in proposals:
        outcome = OUTCOMES.get(r["decision"], "preview" if preview else "open")
        done[outcome] += 1
        if outcome in ("signed", "preview"):
            _write(edits, edits.by_id[r["document_id"]], r, rule="label_proposal", basis=outcome,
                   signer=r["decided_by"])
    return done


def _keep(edits: Edits, r: Record) -> None:
    """Mark a cell whose proposal was rejected, unless it is signed already or does not exist yet.

    v9.4 adds some fields. Rejecting a proposal for one keeps no value: its label rule still runs.
    """
    key = (r["document_id"], r["field"])
    exists = r["field"] == SUBCLASS or r["field"] in presence(edits.by_id[r["document_id"]])
    if exists and not edits.provenance.get(key, "").startswith("signed:"):
        edits.provenance[key] = f"kept:{r['decided_by']}"


def broken_decisions(proposals: Sequence[Record], rows: Iterable[Row]) -> list[str]:
    """Each rejected or amended proposal whose cell, as it now stands, breaks a definition.

    A rule that compares two labels (``CROSS_RULES``) is applied to an amended value only once every
    proposal for the same document is decided.
    """
    by_id, out = {str(r["document_id"]): r for r in rows}, []
    waiting = {r["document_id"] for r in proposals if not r["decision"]}
    for r in proposals:
        if r["decision"] == "reject":
            why, then = "rejected, but the value it keeps", "accept the proposal, or amend it"
        elif r["decision"] == "amend":
            why, then = "the amended value", "give another value, or accept the proposal"
        else:
            continue
        out += [f"{_name(r)}: {why} breaks {p.rule} ({p.detail}); {then}"
                for p in check_row(by_id[r["document_id"]]) if p.field == r["field"]
                and not (r["decision"] == "amend" and r["document_id"] in waiting and p.rule in CROSS_RULES)]
    return out
