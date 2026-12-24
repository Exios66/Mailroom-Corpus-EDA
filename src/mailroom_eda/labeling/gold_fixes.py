"""Proposed corrections of gold labels that the strict review rejected (v10).

The first strict-review calibration (2026-12-17, ``docs/plans/v10-strict-label-review.md``)
rejected 31 gold labels that were wrong, not just badly quoted. Five fields account
for them; where the fault is systematic, this module finds every row it touches:

``date_filed`` on the 600 CMS DE-SynPUF claims
    The Medicare notices print no filing, receipt or processing date. The gold copies a
    service date: the service end date (carrier, outpatient), the discharge date / claim
    period end (inpatient) or the date of service (pde). Those dates already answer
    ``date_of_loss`` (service start, admission, date of service). The correction is
    ``schema_documented_absence``, and each row records which printed date the old gold
    copied, so nothing about the dates is lost.

``claimed_amount`` on the 450 carrier, inpatient and outpatient claims
    The notices print only ``Claim total paid by Medicare`` (what Medicare paid after the
    deductible and coinsurance), never a billed or submitted charge. A paid amount is not a
    claimed amount, so the correction is ``schema_documented_absence``. The pde statements
    print ``Total drug cost``, the cost of the fill, which is what the pharmacy claims: they
    stay. ``fields.yaml`` moves insurance ``claimed_amount`` from ``never_absent`` to
    ``absent_ok`` to allow it.

``insurer`` on the Part D and property claims
    The 150 Part D statements print ``Insurer: CMS Medicare Part D``; the gold says
    ``CMS Medicare`` and is corrected to the printed name. The 200 property FNOL bundles print
    no insurer, only ``Product: <insurance product>``, which the gold copied: the correction is
    ``schema_documented_absence`` (``fields.yaml`` moves insurance ``insurer`` to ``absent_ok``).

``RULINGS``
    Single rows the strict review rejected and a person ruled on (the intent of one email).

``entity_name`` on the corporate records
    The field asks for the name copied as printed. Gold that names the right entity in
    another form (EDGAR's upper-case conformed name, a dropped ``Inc.`` period, a mis-cased
    letter) is corrected to the printed form when nothing else casts doubt on it. A row is
    sent to a person instead (``needs_review``) when the document defines a different party
    (``(the "Company")``), when it lists many entities and nothing singles one out, or when
    the gold name is not printed at all.

Nothing here writes gold. ``propose`` writes the proposals with ``decided_by`` blank;
``adopt`` copies them into a labels root's ``gold-corrections.csv`` with the initials of the
person who runs it, and the ingest applies that file as overrides (``ingest._gold_corrections``).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import export

ABSENT = "schema_documented_absence"
CMS_SUBCLASSES = ("carrier", "inpatient", "outpatient", "pde")
PAID_ONLY_SUBCLASSES = ("carrier", "inpatient", "outpatient")

#: Printed date lines on the CMS notices, per subclass, in the order they are checked.
CMS_DATE_LINES = {
    "carrier": ("Service end date", "Service start date"),
    "outpatient": ("Service end date", "Service start date"),
    "inpatient": ("Discharge date", "Claim period end", "Admission date", "Claim period start"),
    "pde": ("Date of service",),
}
PAID_LINE = "Claim total paid by Medicare"

REVIEW_COLUMNS = ("document_id", "filename", "record_type", "gold", "why", "defined_parties",
                  "printed_candidates", "decision", "decided_by", "note")


@dataclass(frozen=True)
class Proposal:
    """One proposed gold correction, in ``gold-corrections.csv`` form (``decided_by`` blank)."""

    document_id: str
    filename: str
    field: str
    gold_was: str
    gold_now: str
    presence_now: str
    reason: str

    def row(self) -> dict[str, str]:
        return {"document_id": self.document_id, "filename": self.filename, "field": self.field,
                "gold_was": self.gold_was, "gold_now": self.gold_now, "presence_now": self.presence_now,
                "reason": self.reason, "decided_by": "", "decided_utc": ""}


def _gt(row: Mapping[str, Any]) -> dict[str, Any]:
    g = row.get("gt_fields") or {}
    return json.loads(g) if isinstance(g, str) else dict(g)


def _presence(gt: Mapping[str, Any]) -> dict[str, str]:
    p = gt.get("gt_presence") or {}
    return json.loads(p) if isinstance(p, str) else dict(p)


def printed_line(text: str, label: str) -> str | None:
    """The value printed after ``label:`` on its own line, or ``None``."""
    m = re.search(rf"^[ \t]*{re.escape(label)}:[ \t]*(.*?)[ \t]*$", text, re.MULTILINE)
    return m.group(1) if m else None


def _money(text: str | None) -> float | None:
    if not text:
        return None
    m = re.search(r"-?\$?\s*(-?[\d,]+(?:\.\d+)?)", text)
    return float(m.group(1).replace(",", "")) if m else None


# ---------------------------------------------------------------------------
# insurance: date_filed and claimed_amount on the CMS notices
# ---------------------------------------------------------------------------

def date_filed_fix(row: Mapping[str, Any]) -> Proposal | None:
    """``date_filed`` -> absence on a CMS notice whose gold holds a value."""
    sub = row.get("expected_subclass")
    if row.get("expected") != "insurance_claim" or sub not in CMS_SUBCLASSES:
        return None
    gt = _gt(row)
    was = str(gt.get("date_filed") or "")
    if not was:
        return None
    text = str(row.get("doc_text") or "")
    copied = [lab for lab in CMS_DATE_LINES[sub] if printed_line(text, lab) == was]
    basis = (f"the old gold copies the printed '{copied[0]}: {was}'" if copied
             else f"the old gold {was} matches no printed date line")
    return Proposal(str(row["document_id"]), str(row["filename"]), "date_filed", was, "", ABSENT,
                    f"CMS {sub} notice prints no filing, receipt or processing date; {basis}, "
                    f"which is a service date (date_of_loss holds the start of service).")


def claimed_amount_fix(row: Mapping[str, Any]) -> Proposal | None:
    """``claimed_amount`` -> absence on a CMS notice that prints only the paid total."""
    sub = row.get("expected_subclass")
    if row.get("expected") != "insurance_claim" or sub not in PAID_ONLY_SUBCLASSES:
        return None
    gt = _gt(row)
    was = str(gt.get("claimed_amount") or "")
    if not was:
        return None
    paid = printed_line(str(row.get("doc_text") or ""), PAID_LINE)
    try:
        same = paid is not None and _money(paid) == float(was)
    except ValueError:
        same = False
    basis = (f"the old gold {was} is the printed '{PAID_LINE}: {paid}'" if same
             else f"the old gold {was} is not the printed paid total ({paid!r})")
    return Proposal(str(row["document_id"]), str(row["filename"]), "claimed_amount", was, "", ABSENT,
                    f"CMS {sub} notice prints no billed or submitted charge, only what Medicare paid "
                    f"after deductible and coinsurance; {basis}, which is not a claimed amount.")


# ---------------------------------------------------------------------------
# insurance: insurer as printed
# ---------------------------------------------------------------------------

#: Lines that name the insurer on the insurance documents.
INSURER_LINES = ("Insurer", "Insurance company")


def insurer_fix(row: Mapping[str, Any]) -> Proposal | None:
    """``insurer`` copied as printed, or absence where only a product is printed.

    The Part D statements print ``Insurer: CMS Medicare Part D``; the gold dropped ``Part D``.
    The property FNOL bundles print no insurer at all, only ``Product: <insurance product>``,
    and the gold copied the product name into ``insurer``."""
    if row.get("expected") != "insurance_claim":
        return None
    gt = _gt(row)
    was = str(gt.get("insurer") or "")
    if not was:
        return None
    text = str(row.get("doc_text") or "")
    sub = row.get("expected_subclass")
    printed = next((v for lab in INSURER_LINES if (v := printed_line(text, lab))), None)
    if printed:
        if printed == was:
            return None
        return Proposal(str(row["document_id"]), str(row["filename"]), "insurer", was, printed, "populated",
                        f"insurer must be copied as printed; the {sub} document prints 'Insurer: {printed}', "
                        f"the old gold {was!r} drops part of it.")
    product = printed_line(text, "Product")
    if product != was:
        return None
    return Proposal(str(row["document_id"]), str(row["filename"]), "insurer", was, "", ABSENT,
                    f"the {sub} document names no insurer; the old gold {was!r} is the printed "
                    f"'Product: {product}', the insurance product, not the company that insures it.")


# ---------------------------------------------------------------------------
# single rulings on rows the strict review rejected
# ---------------------------------------------------------------------------

#: Corrections ruled one row at a time (document_id, field, gold_was, gold_now, reason).
RULINGS = (
    ("DOC-b45741bb56a18cd7", "intent", "meeting_invite", "update",
     ("the top message is a status reply ('He and I talked. You can stop bothering him for now.') "
      "answering whether Cliff is available; it invites no one to a meeting, only the subject "
      "'Re: Meetings next week' mentions one.")),
)


def ruling_fix(row: Mapping[str, Any]) -> list[Proposal]:
    """The ``RULINGS`` that apply to ``row`` while its gold still holds the ruled value."""
    gt = _gt(row)
    return [Proposal(str(row["document_id"]), str(row["filename"]), field, was, now, "populated", reason)
            for doc, field, was, now, reason in RULINGS
            if doc == row.get("document_id") and str(gt.get(field) or "") == was]


# ---------------------------------------------------------------------------
# corporate: entity_name as printed
# ---------------------------------------------------------------------------

_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’\-]*\.?|&")
_EXPAND = {"inc": "incorporated", "corp": "corporation", "co": "company", "ltd": "limited",
           "intl": "international", "natl": "national", "assn": "association", "&": "and",
           "cos": "companies", "bros": "brothers", "mfg": "manufacturing", "svcs": "services"}
_SUFFIX = {"incorporated", "corporation", "company", "limited", "llc", "lp", "llp", "plc", "na",
           "l", "p", "n", "a", "c", "sa", "ag", "nv", "bv", "gmbh", "ltda", "de", "cv"}
#: abbreviations whose trailing period is part of the name, not the sentence
_ABBREV = {"inc", "corp", "co", "ltd", "bros", "intl", "l", "p", "n", "a", "s", "b", "v", "c", "cos"}
_DEFINED = re.compile(
    r"\(\s*(?:the\s*|hereinafter(?:\s+(?:called|referred\s+to\s+as))?\s+(?:the\s*)?)?"
    r"[\"“”']{1,2}\**(Company|Corporation|Issuer|Registrant|Partnership|Borrower|Trust|Bank|Parent)"
    r"\**[\"“”']{1,2}\s*\)")
_INCORPORATED_AS = re.compile(
    r",?\s+an?\s+(?:[A-Z][\w.]*\s+){1,4}(?:corporation|company|limited\s+liability\s+company|"
    r"limited\s+partnership|banking\s+corporation|business\s+trust|statutory\s+trust|"
    r"general\s+partnership|exempted\s+company)\s*,?\s*$", re.IGNORECASE)


def _norm(token: str) -> str:
    t = token.lower().rstrip(".").replace("’", "'")
    t = t.removesuffix("'s") if len(t) > 3 else t
    return _EXPAND.get(t, t.replace(".", ""))


def tokens(text: str) -> list[tuple[str, int, int]]:
    """``(normalized, start, end)`` per word of ``text``."""
    return [(_norm(m.group()), m.start(), m.end()) for m in _TOKEN.finditer(text)]


def core(name: str) -> tuple[str, ...]:
    """A name's comparison key: normalized words without a leading 'the' or trailing legal suffixes."""
    ws = [w for w, _, _ in tokens(name)]
    while ws and ws[0] == "the":
        ws.pop(0)
    while ws and ws[-1] in _SUFFIX:
        ws.pop()
    return tuple(ws)


def legal_form(name: str) -> str:
    """A name's trailing legal suffix, normalized (``Inc.`` and ``Incorporated`` agree; ``L.P.`` is ``lp``)."""
    ws = [w for w, _, _ in tokens(name)]
    tail: list[str] = []
    while ws and ws[-1] in _SUFFIX:
        tail.insert(0, ws.pop())
    return "".join(tail)


def _joinable(text: str, a: int, b: int) -> bool:
    """Only spaces or a comma between two words of one printed name (no line break)."""
    return re.fullmatch(r"[ \t]*,?[ \t]*", text[a:b]) is not None


def _span_value(text: str, toks: Sequence[tuple[str, int, int]], i: int, j: int) -> str:
    """The printed name from word ``i`` to word ``j`` (inclusive), keeping an abbreviation's period."""
    end = toks[j][2]
    raw = text[toks[j][1]:end]
    if raw.endswith(".") and raw[:-1].lower().replace(".", "") not in _ABBREV and "." not in raw[:-1]:
        end -= 1
    return re.sub(r"\s{2,}", " ", text[toks[i][1]:end])  # a run of spaces reads as one (locate folds it)


def _suffix_word(text: str, tok: tuple[str, int, int]) -> bool:
    """A printed legal-suffix word: capitalized, and a lone letter only with its period (``L.P.``, not ``A``)."""
    raw = text[tok[1]:tok[2]]
    return tok[0] in _SUFFIX and raw[0].isupper() and (len(tok[0]) > 1 or raw.endswith("."))


def occurrences(text: str, key: tuple[str, ...]) -> list[tuple[int, str]]:
    """``(start, printed name)`` of every occurrence of ``key`` on one line, with its suffixes."""
    if not key:
        return []
    toks = tokens(text)
    k, out = len(key), []
    for i in range(len(toks) - k + 1):
        if tuple(w for w, _, _ in toks[i:i + k]) != key:
            continue
        if any(not _joinable(text, toks[n][2], toks[n + 1][1]) for n in range(i, i + k - 1)):
            continue
        j = i + k - 1
        while (j + 1 < len(toks) and _suffix_word(text, toks[j + 1])
               and _joinable(text, toks[j][2], toks[j + 1][1])):
            j += 1
        out.append((toks[i][1], _span_value(text, toks, i, j)))
    return out


def defined_parties(text: str) -> list[str]:
    """Names a document defines as its party: ``Acme, Inc., a Delaware corporation (the "Company")``."""
    found: list[str] = []
    for m in _DEFINED.finditer(text):
        before = text[max(0, m.start() - 300):m.start()]
        before = _INCORPORATED_AS.sub("", before.rstrip()).rstrip(" ,")
        toks = tokens(before)
        if not toks:
            continue
        i = len(toks) - 1
        while i > 0:
            raw = before[toks[i - 1][1]:toks[i - 1][2]]
            if not _joinable(before, toks[i - 1][2], toks[i][1]):
                break
            if "," in before[toks[i - 1][2]:toks[i][1]] and toks[i][0] not in _SUFFIX:
                break  # "..., Acme Inc." starts a new name; only "Acme, Inc." joins over a comma
            if not (raw[0].isupper() or raw[0].isdigit() or raw in ("of", "and", "&", "de", "the")):
                break
            i -= 1
        while i < len(toks) and before[toks[i][1]:toks[i][2]] in ("of", "and", "the", "&"):
            i += 1
        if i < len(toks):
            name = _span_value(before, toks, i, len(toks) - 1)
            if core(name) and name not in found:
                found.append(name)
    return found


_ORG = re.compile(r"\b((?:[A-Z][\w&'’.\-]*,?[ \t]+(?:(?:of|and|&|de)[ \t]+)?){1,7}"
                  r"(?:Inc|INC|Corp|CORP|Corporation|CORPORATION|LLC|L\.L\.C|L\.P|LP|Ltd|LTD|Limited|LIMITED)\.?)")


def printed_orgs(text: str) -> Counter[tuple[str, ...]]:
    """How often each suffix-bearing organization name is printed, by comparison key."""
    return Counter(core(m.group(1)) for m in _ORG.finditer(text) if core(m.group(1)))


def _squash(name: str) -> str:
    return re.sub(r"\s+", "", name)


def _irregular_spacing(name: str) -> bool:
    return bool(re.search(r"\s{2,}|\S&|&\S|,\S", name))


def _best(occ: Sequence[tuple[int, str]], defined: Sequence[str]) -> str:
    """The printed form to keep: a defined-party form, then one with a legal suffix, then regular
    spacing, then not all capitals, then the first."""
    def rank(o: tuple[int, str]) -> tuple[int, int, int, int, int]:
        start, name = o
        return (0 if name in defined else 1, 0 if legal_form(name) else 1, int(_irregular_spacing(name)),
                int(name.isupper()), start)
    return min(occ, key=rank)[1]


#: more distinct printed organizations than this, with no defined party, is a list of entities
MANY_ENTITIES = 12


def entity_name_check(row: Mapping[str, Any]) -> tuple[Proposal | None, dict[str, str] | None]:
    """(correction, review item) for one corporate record's ``entity_name``; either may be None."""
    if row.get("expected") != "corporate_record":
        return None, None
    gt = _gt(row)
    gold = str(gt.get("entity_name") or "")
    if not gold:
        return None, None
    text = str(row.get("doc_text") or "")
    key = core(gold)
    defined = defined_parties(text)
    defined_keys = {core(d) for d in defined}
    orgs = printed_orgs(text)
    occ = occurrences(text, key)

    def review(why: str) -> tuple[None, dict[str, str]]:
        top = [" ".join(k) for k, _ in orgs.most_common(8)]
        return None, {"document_id": str(row["document_id"]), "filename": str(row["filename"]),
                      "record_type": str(gt.get("record_type") or ""), "gold": gold, "why": why,
                      "defined_parties": " | ".join(defined), "printed_candidates": " | ".join(top),
                      "decision": "", "decided_by": "", "note": ""}

    if not occ:
        return review("gold name is not printed in the document (in any case or abbreviation)")
    if defined_keys and key not in defined_keys:
        return review("the document defines a different party: " + "; ".join(defined))
    if not defined_keys and len(orgs) > MANY_ENTITIES and orgs.most_common(1)[0][0] != key:
        return review(f"the document prints {len(orgs)} organizations and nothing singles this one out")
    if any(_squash(name) == _squash(gold) for _, name in occ):
        return None, None  # printed as the gold has it (spacing aside: HTML conversion moves spaces)
    now = _best(occ, defined)
    if legal_form(gold) and legal_form(now) != legal_form(gold):
        return review(f"printed as {now!r}, with a different or no legal suffix")
    how = ("case" if now.lower() == gold.lower() else
           "punctuation" if re.sub(r"[^\w]", "", now).lower() == re.sub(r"[^\w]", "", gold).lower()
           else "wording")
    basis = "defined as the document's party" if now in defined else "as printed"
    return Proposal(str(row["document_id"]), str(row["filename"]), "entity_name", gold, now, "populated",
                    f"entity_name must be copied as printed; the document prints {now!r} ({basis}), "
                    f"the old gold {gold!r} differs in {how}."), None


# ---------------------------------------------------------------------------
# all rows, files, CLI
# ---------------------------------------------------------------------------

def propose(rows: Iterable[Mapping[str, Any]]) -> tuple[list[Proposal], list[dict[str, str]]]:
    """Every proposed correction and every row that needs a person, in document order."""
    fixes: list[Proposal] = []
    review: list[dict[str, str]] = []
    for r in sorted(rows, key=lambda r: str(r["document_id"])):
        for fn in (date_filed_fix, claimed_amount_fix, insurer_fix):
            p = fn(r)
            if p is not None:
                fixes.append(p)
        fixes.extend(ruling_fix(r))
        p, item = entity_name_check(r)
        if p is not None:
            fixes.append(p)
        if item is not None:
            review.append(item)
    return fixes, review


def summary(fixes: Sequence[Proposal], review: Sequence[Mapping[str, str]]) -> dict[str, Any]:
    by_field = Counter(p.field for p in fixes)
    return {"corrections": len(fixes), "by_field": dict(sorted(by_field.items())),
            "absences": sum(p.presence_now == ABSENT for p in fixes),
            "date_filed_copied": dict(Counter(
                (p.reason.split("printed '")[1].split(":")[0] if "printed '" in p.reason else "no printed line")
                for p in fixes if p.field == "date_filed")),
            "claimed_amount_was_paid_total": sum("is the printed" in p.reason for p in fixes
                                                 if p.field == "claimed_amount"),
            "insurer_absent": sum(p.presence_now == ABSENT for p in fixes if p.field == "insurer"),
            "rulings": sum(p.field == "intent" for p in fixes),
            "entity_name_by_kind": dict(Counter(p.reason.rsplit("differs in ", 1)[1].rstrip(".")
                                                for p in fixes if p.field == "entity_name")),
            "needs_review": len(review),
            "needs_review_by_why": dict(Counter(re.split(r"[:'\d]", i["why"])[0].strip() for i in review))}


def write(out_dir: Path, fixes: Sequence[Proposal], review: Sequence[Mapping[str, str]], stage: str) -> dict[str, Any]:
    """``v10_gold_corrections.csv``, ``v10_gold_corrections_review.csv`` and ``.json`` in ``out_dir``."""
    from .operate import GOLD_CORRECTION_COLUMNS

    out_dir.mkdir(parents=True, exist_ok=True)
    export.write_csv(out_dir / "v10_gold_corrections.csv", GOLD_CORRECTION_COLUMNS, [p.row() for p in fixes])
    export.write_csv(out_dir / "v10_gold_corrections_review.csv", REVIEW_COLUMNS, list(review))
    s = {"stage": stage, **summary(fixes, review)}
    (out_dir / "v10_gold_corrections.json").write_text(json.dumps(s, indent=2, sort_keys=True) + "\n",
                                                        encoding="utf-8")
    return s


def adopt(proposed: Path, labels_root: Path, initials: str, fields: Sequence[str] = (),
          new_file: bool = False) -> int:
    """Copy proposals into ``<labels_root>/gold-corrections.csv`` signed with ``initials``.

    Run by the person whose initials these are, after reading the proposals. Rows already in
    the file (same filename and field) are left as they are; returns how many were added.
    The accepted corrections live in the private staging repo, so a missing file usually means
    the labels root was not restored: creating one needs ``new_file`` (a later checkpoint would
    otherwise replace the staged file with this one).
    """
    from .operate import GOLD_CORRECTION_COLUMNS, GOLD_CORRECTIONS

    if not re.fullmatch(r"[A-Z]{2,4}", initials or ""):
        raise SystemExit("--initials must be your own 2-4 capital letters")
    path = Path(labels_root) / GOLD_CORRECTIONS
    if not path.exists() and not new_file:
        raise SystemExit(f"{path} does not exist. Restore the labels root from staging first "
                         "(review_portal --restore-revision <sha>), or pass --new-file to start one.")
    have = export.read_csv(path) if path.exists() else []
    seen = {(c["filename"], c["field"]) for c in have}
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    added = []
    for p in export.read_csv(proposed):
        if fields and p["field"] not in fields:
            continue
        if (p["filename"], p["field"]) in seen:
            continue
        added.append({**{c: p.get(c, "") for c in GOLD_CORRECTION_COLUMNS}, "decided_by": initials,
                      "decided_utc": now})
    if added:
        export.write_csv(path, GOLD_CORRECTION_COLUMNS,
                         [{c: r.get(c, "") for c in GOLD_CORRECTION_COLUMNS} for r in [*have, *added]])
    return len(added)


def main(argv: Sequence[str] | None = None) -> int:
    from .runner import load_stage

    ap = argparse.ArgumentParser(prog="python -m mailroom_eda.labeling.gold_fixes", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("propose", help="derive the proposals from a stage (no gold is written)")
    p.add_argument("--stage", type=Path, required=True)
    p.add_argument("--out", type=Path, default=Path("docs/reports/audits"))
    a = sub.add_parser("adopt", help="sign proposals into a labels root's gold-corrections.csv")
    a.add_argument("--proposed", type=Path, default=Path("docs/reports/audits/v10_gold_corrections.csv"))
    a.add_argument("--labels-root", type=Path, default=Path("docs/reports/audits/v10_labels"))
    a.add_argument("--initials", required=True, help="your own initials")
    a.add_argument("--field", action="append", default=[], help="adopt only this field (repeatable)")
    a.add_argument("--new-file", action="store_true", help="create gold-corrections.csv if it is missing")
    args = ap.parse_args(argv)
    if args.cmd == "propose":
        fixes, review = propose(load_stage(args.stage))
        print(json.dumps(write(args.out, fixes, review, str(args.stage)), indent=2, sort_keys=True))
        return 0
    n = adopt(args.proposed, args.labels_root, args.initials, args.field, args.new_file)
    print(f"added {n} corrections signed {args.initials} to {args.labels_root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
