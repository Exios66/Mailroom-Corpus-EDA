"""Contract and merger labels taken from CUAD and MAUD expert answers, or printed by the document.

CUAD marked where each answer stands, so a contract label is the marked text and its basis is
``expert``. MAUD answers classification questions only, so a merger's names, dates and amounts are
read from the agreement by fixed patterns, basis ``rule``. A pattern that finds nothing, or finds
two different values, leaves the field ``pending_annotation``. So does an empty CUAD category:
CUAD's silence means "not annotated", never "absent".

Every value is its evidence span with the whitespace runs folded and invisible characters dropped
(several spans are joined by one space), or the ISO date the span prints. No step here writes a cell
that a person decided.
"""
from __future__ import annotations

import json
import re
from bisect import bisect_right
from calendar import monthrange
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import date
from decimal import Decimal
from itertools import pairwise
from typing import Any, NamedTuple

from .core import PENDING, Edits, Row, decided, gt, is_blank

CONTRACT_FIELDS = ("document_name", "agreement_date", "governing_law", "renewal_terms")
MERGER_FIELDS = ("document_name", "agreement_date", "governing_law", "acquirer", "target", "merger_sub",
                 "outside_date", "parent_termination_fee", "merger_consideration")

Span = tuple[int, int]


class Found(NamedTuple):
    """A value and the ``doc_text`` offsets that print it."""

    value: Any
    spans: Sequence[Span]


#: What a reader returns: the value, or why the field stays pending (``None``: it found no answer).
Read = Found | str | None


# ---------------------------------------------------------------------------
# Text with whitespace folded, and the way back to the original offsets
# ---------------------------------------------------------------------------

_ZERO_WIDTH = re.compile(r"[\u200b-\u200d\u2060\ufeff]")


def squash(text: str) -> str:
    """``text`` with whitespace runs folded and zero-width characters dropped."""
    return re.sub(r"\s+", " ", _ZERO_WIDTH.sub("", text)).strip()


class Folded:
    """``raw`` reduced to its ``token`` matches; ``span`` maps offsets in ``text`` back to ``raw``."""

    def __init__(self, raw: str, token: str = r"\S+", joiner: str = " ") -> None:
        self.starts: list[int] = []
        self._at: list[int] = []
        words, n = [], 0
        for m in re.finditer(token, raw):
            words.append(m[0])
            self.starts.append(m.start())
            self._at.append(n)
            n += len(m[0]) + len(joiner)
        self.text = joiner.join(words)

    def _raw(self, i: int) -> int:
        k = bisect_right(self._at, i) - 1
        return self.starts[k] + i - self._at[k]

    def span(self, a: int, b: int) -> Span:
        return self._raw(a), self._raw(b - 1) + 1


# ---------------------------------------------------------------------------
# Printed dates
# ---------------------------------------------------------------------------

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_MONTH = (r"(?P<mon>Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?"
          r"|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)(?![a-z])\.?")
_DAY_WORDS = [w.replace(" ", "-") for w in re.split(r",\s*", """
    first, second, third, fourth, fifth, sixth, seventh, eighth, ninth, tenth, eleventh, twelfth, thirteenth,
    fourteenth, fifteenth, sixteenth, seventeenth, eighteenth, nineteenth, twentieth, twenty first, twenty second,
    twenty third, twenty fourth, twenty fifth, twenty sixth, twenty seventh, twenty eighth, twenty ninth, thirtieth,
    thirty first""".strip())]
#: ``1s t`` and ``18t h`` are how CUAD's PDF text prints a raised ordinal.
_DAY = r"(?<!\d)(?P<day>\d{1,2})(?:\s?(?:s\s?t|n\s?d|r\s?d|t\s?h)\b)?"
_YEAR = r"(?P<year>(?:19|20)\s?\d\d)\b"
_DATES = [re.compile(p, re.IGNORECASE) for p in (
    rf"\b{_MONTH}\s*{_DAY}[\s,]*(?:of\s)?{_YEAR}",
    rf"{_DAY}\)?\s*(?:day\s)?(?:of\s)?[\s\-]*{_MONTH}(?:\sday\sof)?[\s,]*(?:in the year\s)?{_YEAR}",
    rf"\b(?P<word>{'|'.join(sorted(_DAY_WORDS, key=len, reverse=True))})\s(?:\(\d+\w*\)\s)?day\sof\s{_MONTH}[\s,]*{_YEAR}",
    r"\b(?P<a>\d{1,2})[/\-.](?P<b>\d{1,2})[/\-.](?P<year>\d{4}|\d\d)\b",
)]


def printed_dates(text: str) -> Iterator[tuple[str, Span]]:
    """``(ISO date, span)`` of every calendar date ``text`` prints, in order of position.

    ``4/8/2020`` reads month first, as US documents do, unless only day first is a real date.
    """
    found = []
    for rx in _DATES:
        for m in rx.finditer(text):
            g = m.groupdict()
            year = int(re.sub(r"\s", "", g["year"]))
            if g.get("mon"):
                month = 1 + next(i for i, name in enumerate(_MONTHS) if name.startswith(g["mon"][:3].lower()))
                day = int(g["day"]) if g.get("day") else 1 + _DAY_WORDS.index(g["word"].lower())
            else:
                month, day = int(g["a"]), int(g["b"])
                if month > 12:
                    month, day = day, month
                year += 0 if year > 99 else 1900 if year > 50 else 2000
            if 1900 <= year < 2100 and 1 <= month <= 12 and 1 <= day <= monthrange(year, month)[1]:
                found.append((f"{year:04d}-{month:02d}-{day:02d}", m.span()))
    return iter(sorted(found, key=lambda f: f[1]))


def iso_answer(answer: str) -> str:
    """The ISO date of a CUAD ``m/d/yy`` answer; ``""`` when the answer is not one full date."""
    if not re.fullmatch(r"\d{1,2}/\d{1,2}/(?:\d\d|\d{4})", answer.strip()):
        return ""
    return next((d for d, _ in printed_dates(answer.strip())), "")


# ---------------------------------------------------------------------------
# Governing-law sentence, read from the document (EX-10 contracts and mergers)
# ---------------------------------------------------------------------------

_PLACE = "|".join((
    "Alabama Alaska Arizona Arkansas California Colorado Connecticut Delaware Florida Georgia Hawaii Idaho Illinois "
    "Indiana Iowa Kansas Kentucky Louisiana Maine Maryland Massachusetts Michigan Minnesota Mississippi Missouri "
    "Montana Nebraska Nevada New_Hampshire New_Jersey New_Mexico New_York North_Carolina North_Dakota Ohio Oklahoma "
    "Oregon Pennsylvania Rhode_Island South_Carolina South_Dakota Tennessee Texas Utah Vermont West_Virginia "
    "Virginia Washington Wisconsin Wyoming England Switzerland Israel Ontario British_Columbia Hong_Kong Singapore "
    "Germany Japan Canada China France Ireland Netherlands Bermuda Cayman_Islands Marshall_Islands India Australia"
).replace("_", r"\s").split(" "))
_LAW_OF_PLACE = re.compile(
    rf"\blaws?\b[^.;]{{0,60}}?\b(?:of|in)\s(?:the\s)?(?:(?:state|commonwealth|province|republic)\sof\s)?(?:the\s)?"
    rf"(?P<a>{_PLACE})\b|\b(?P<b>{_PLACE})\slaws?\b", re.IGNORECASE)
_GOVERNED = re.compile(r"\b(?:govern(?:s|ed)?|construed|interpreted|enforced)\b", re.IGNORECASE)
#: No sentence starts inside "15 U.S.C. 1051", "(Lanham Act; 15 U.S.C.", "the 1980 U.N. Convention",
#: "Florida; U.S.A." or "Delaware, U.S.A. (without regard to its conflicts of law)".
_SENTENCE_START = re.compile(
    r"(?<=[.;:!?”\"_*])(?<!U\.S\.)(?<!U\.S\.C\.)(?<!U\.N\.)(?!(?<=;)\s+(?:\d+\s)?U\.S\.|(?<=U\.S\.A\.)\s+\(?(?i:without)\b)"
    r"\s+(?=[(“\"*A-Z\d])|(?<=[a-z]{3}\.)(?=[A-Z][a-z]+ )")
_SENTENCE_END = re.compile(r"\.(?=[A-Z][a-z]+ |[”\")*]*(?:\s+(?:[^a-z]|[a-z][.)]\s)|\s*$))")
#: "Governing Law; Venue. (a) " before the sentence itself.
_HEADING = re.compile(
    r"^(?:.{0,60}?\b(?i:governing laws?|laws? governing|applicable law|choice of law)\b(?:[;,]?\s(?:and\s)?[A-Z][\w ,;]{0,60}?)?"
    r"|[A-Z][A-Za-z ]{2,40}\.)[^A-Za-z]{0,12}(?:\([a-z]\)\s*)?(?=(?:This|THIS|The|THE|All|ALL|Any|Except|Each)\b)")
_ENUMERATOR = re.compile(r"^(?:\(?(?:[a-zA-Z]|[ivxIVX]+|\d{1,3}(?:\.\d+)*)[.)]\s*|\d+(?:\.\d+)*\s+|[*_#\s\uf0b7•]+)+")
_SELF = re.compile(
    r"\bthis (?:[\w&-]+ ){0,5}?(?:agreement|letter|note|amendment|supplement|loi|release|plan|contract)\b"
    r"|\bthe agreement\b", re.IGNORECASE)
_NOT_THE_CLAUSE = re.compile(
    r"^WHEREAS\b|\bcontinue to be governed\b|\b(?:debt|financing|lenders?|commitment letter|origination)\b", re.IGNORECASE)
#: A page number ("74" or "-74-") and rule printed in the middle of a sentence by the filing's page break.
_PAGE_BREAK = re.compile(r"\s(?:-?\d{1,3}-?\s)?_{5,}\s(?:\d{1,2}/\d{1,2}/\d\d,.{0,20}?\shttps?://\S+\s\d+/\d+\s)?")


def _law_sentences(text: str) -> Iterator[tuple[str, int, int]]:
    """``(place, start, end)`` of each sentence that says this document follows a place's law."""
    seen = set()
    for m in _GOVERNED.finditer(text):
        lo = max(0, m.start() - 2500)
        start = max([b.end() for b in _SENTENCE_START.finditer(text, lo, m.start())], default=lo)
        end = _SENTENCE_END.search(text, m.end(), m.end() + 2500)
        if end is None or start == lo > 0 or start in seen:
            continue
        seen.add(start)
        for trim in (_ENUMERATOR, _HEADING, _ENUMERATOR):
            if head := trim.match(text[start:end.end()]):
                start += head.end()
        sentence = text[start:end.end()]
        place, this = _LAW_OF_PLACE.search(sentence), _SELF.search(sentence)
        verb = _GOVERNED.search(sentence)
        if not (place and this and verb) or abs(place.start() - verb.start()) > 300:
            continue
        if not (_NOT_THE_CLAUSE.search(sentence) and this.start() > 20):
            yield squash(place["a"] or place["b"]).title(), start, end.end()


def governing_law_sentence(raw: str, *, one_place: bool) -> Found | None:
    """The first sentence that names the law governing the document, without its heading.

    With ``one_place`` a second sentence naming another place voids the answer: an EX-10 exhibit
    can hold two agreements. A merger agreement comes first in its file, so its exhibits do not
    count. A page break inside the sentence splits the evidence into two spans.
    """
    folded = Folded(raw)
    hits = list(_law_sentences(folded.text))
    if not hits or (one_place and len({place for place, *_ in hits}) > 1):
        return None
    _, start, end = hits[0]
    spans, at = [], start
    for brk in _PAGE_BREAK.finditer(folded.text, start, end):
        spans.append(folded.span(at, brk.start()))
        at = brk.end()
    spans.append(folded.span(at, end))
    return Found(printed(raw, spans), spans)


def printed(raw: str, spans: Iterable[Span]) -> str:
    """The value several spans print: each folded, joined by one space."""
    return " ".join(squash(raw[a:b]) for a, b in spans)


# ---------------------------------------------------------------------------
# Merger agreements: title, parties, dates and fee, read from the document
# ---------------------------------------------------------------------------

_TITLE = re.compile(
    r"\b(?:(?:second |first )?amended and restated |master )?(?:agreement and plan of (?:merger|reorganization|acquisition)"
    r"(?:(?:,| and) (?:reorganization|liquidation|merger))*|plan and agreement of merger|agreement of merger"
    r"|transaction agreement|merger agreement|business combination agreement|agreement and plan of [a-z]+)\b",
    re.IGNORECASE)
_LISTS_PARTIES = re.compile(r"\b(?:by and (?:among|between)|among|between)\b:?", re.IGNORECASE)
_FIRST_PARTY = re.compile(
    r"^.{3,260}?(?:corporation|company|partnership|trust|bank|association|soci[eé]t[eé]|aktiengesellschaft|gmbh|\bse\b)"
    r"[^()]{0,200}\((?:the )?[“\"]", re.IGNORECASE)
_PREAMBLE_END = re.compile(
    r"\b(?:RECITALS?|Recitals?|W ?I ?T ?N ?E ?S ?S|Witnesseth|WHEREAS|Whereas|PRELIMINARY|BACKGROUND|Background"
    r"|INTRODUCTION)\b")
_ALIAS = re.compile(r"\((?:the |such [^()“\"]{0,30})?[“\"]\s?([^”\"]{2,60}?),?[”\"][^()]{0,300}\)")
_CONNECTIVE = re.compile(r"^(?:[\s,;\u037e.:&]|(?:and|by|among|between|\(?[ivx\d]{1,4}\)|\([a-z]\))\s)*", re.IGNORECASE)
_NAME_END = re.compile(
    r",?\s+(?:an?|organized|incorporated|formed|the|existing|duly|with|f/k/a|formerly|solely|as|whose|on|acting"
    r"|having|registered|for)\s|\s\((?![A-Z][A-Za-z ]+\),?\s(?:Inc|LLC|Ltd|Corp|Limited))")
_NAME = re.compile(r"^[A-Zs\d][^;“”]{2,88}$")
_NOT_A_NAME = re.compile(r"\w- \w|\b(?:wholly|subsidiary of|agreement|dated|this|will|merge)\b", re.IGNORECASE)
_ACQUIRER = re.compile(r"^(?:Parent|Buyer|Acquir[oe]r)$", re.IGNORECASE)
_MERGER_SUB = re.compile(r"merger ?sub|merger ?co\b|^(?:acquisition )?sub(?:sidiary)?(?: [IV\d]+)?$|^acquisition sub",
                         re.IGNORECASE)


def _preamble(text: str) -> Span | None:
    """Where the opening paragraph lists the parties with their defined names."""
    for m in _LISTS_PARTIES.finditer(text, 0, 150_000):
        window = text[m.end():m.end() + 3500]
        if _FIRST_PARTY.search(window):
            stop = _PREAMBLE_END.search(window)
            return m.end(), m.end() + (stop.start() if stop else 1800)
    return None


def _parties(folded: Folded, at: Span) -> list[tuple[str, Found | None]]:
    """``(defined name, printed name)`` per party; ``None`` where the name does not read cleanly."""
    text, out, pos = folded.text, [], at[0]
    for m in _ALIAS.finditer(text, *at):
        start = pos + _CONNECTIVE.match(text[pos:m.start()]).end()
        segment = text[start:m.start()]
        stop = _NAME_END.search(segment)
        name = (segment[:stop.start()] if stop else segment).rstrip(" ,")
        pos = m.end()
        ok = _NAME.match(name) and not _NOT_A_NAME.search(name)
        out.append((m[1].strip(), Found(name, [folded.span(start, start + len(name))]) if ok else None))
    return out


def merger_parties(named: Sequence[tuple[str, Found | None]]) -> dict[str, Found]:
    """``acquirer``, ``target`` and ``merger_sub`` by the role the agreement itself defines.

    Agreements that define parties by short names only ("Webster") give no role and stay pending.
    In a tender offer the "Purchaser" beside a "Parent" is the merger subsidiary.
    """
    roles = {
        "acquirer": [f for a, f in named if _ACQUIRER.match(a)],
        "target": [f for a, f in named if re.fullmatch(r"(?:the )?(?:Company|Target)", a, re.IGNORECASE)],
    }
    has_parent = any(a.lower() == "parent" for a, _ in named)
    subs = [f for a, f in named if _MERGER_SUB.search(a) or (has_parent and a.lower() == "purchaser")]
    out = {role: found[0] for role, found in roles.items() if len(found) == 1 and found[0]}
    if subs and all(subs):
        out["merger_sub"] = Found([f.value for f in subs], [s for f in subs for s in f.spans])
    return out


_INTRODUCES_DATE = re.compile(
    r"\b(?:dated(?: as of)?|(?:made|entered into)(?: and entered into)?,?(?: as of| on)?|as of)[\s,:]*(?:this |the |on )?$",
    re.IGNORECASE)
_OUTSIDE_DATE = re.compile(
    r"[“\"]\s?(?:(?:Initial|Original)\s)?(?:Outside|End|Termination|Drop[- ]?Dead|Expiration|Walk-?Away)\sDate\s?,?[”\"]",
    re.IGNORECASE)
_MEANS = re.compile(r"[\s,)]*(?:means|shall mean|shall be|is)\b", re.IGNORECASE)
#: From a deadline to the name it is given: "June 14, 2021 (the", never "extended to June 14, 2021, and ... the".
_NAMED_NEXT = re.compile(
    r"\)?(?:[^().;]{0,40}|,? or such (?:other|later) date[^().;]{0,90}|\s\(or such (?:other|later) date[^()]{0,90}\)\s)"
    r"\((?![^()]*\bso extended\b)(?:[^()]|\([^()]*\)){0,230}$", re.IGNORECASE)
_CLAUSE_CUT = re.compile(r";|(?<=[a-z\d)])\. (?=[A-Z(“])")
_PARENT_FEE = re.compile(
    r"[“\"]\s?(?:the )?(?:Reverse|Parent|Buyer|Acquir[oe]r)\s(?:Termination|Break-?up)\s(?:Fee|Payment|Amount)\s?,?[”\"]",
    re.IGNORECASE)
_MONEY = re.compile(r"\$\s?(\d{1,3}(?:,\d{3})*(?:\.\d+)?)(?:\s(million|billion))?")
_SCALE = {None: 1, "million": 10**6, "billion": 10**9}
_NOT_ONE_AMOUNT = re.compile(r"\b(?:lesser|greater|plus|minus|less|if|in the event of such)\b", re.IGNORECASE)


#: The opening of an amendment that the filing prints after the agreement it amends.
_AMENDMENT = re.compile(
    r"\bamendment(?: no\. ?\d+)? to (?:the )?(?:agreement and plan of [a-z]+|merger agreement|transaction agreement)\b"
    r".{0,400}?\(this [“\"]amendment[”\"]\)", re.IGNORECASE)
_DATE_AMENDED = re.compile(
    r"\b(?:Outside|End|Termination|Expiration) Date (?:is|shall be) (?:hereby )?(?:amended|extended|changed) to\b")
AMENDED = "an amendment printed after the agreement replaces it"
#: Another payment the acquirer can owe when the deal fails: "Regulatory Termination Fee",
#: "Parent China Regulatory Termination Fee", "Parent No Vote Payment".
_OTHER_FEE = re.compile(
    r"[“\"]\s?(?:the )?(?P<name>[A-Z][\w-]*(?: [A-Z][\w-]*)*?) (?:Termination|Break-?up|No Vote) (?:Fee|Payment|Amount)"
    r"\s?,?[”\"]")
_ACQUIRER_PAYS = re.compile(r"^(?:Reverse|Parent|Buyer|Acquir[oe]r)\b|\b(?:Regulatory|Antitrust)\b")
_FEE_CHANGES = re.compile(
    r"\b(?:Reverse|Parent|Buyer|Acquir[oe]r) (?:Termination|Break-?up) (?:Fee|Payment|Amount)"
    r" (?:will|shall) be deemed to be\b[^.;]{0,60}\$")
NOT_ONE_FEE = "the fee is a formula, a condition or more than one amount"
SECOND_FEE = "the acquirer can owe a second amount"


def _amendments(text: str, after: int) -> Iterator[str]:
    """What the document prints from each merger-agreement amendment that starts behind ``after``."""
    return (text[m.start():] for m in _AMENDMENT.finditer(text, after))


def _replaced(amendment: str, printed_value: str) -> bool:
    """Whether the amendment replaces these words: ``by replacing "$24,000,000" with "$40,245,000"``."""
    return bool(re.search(rf"\b(?:replac|delet)\w*[^.;]{{0,80}}?[“\"]{re.escape(printed_value)}", amendment))


def _dates(folded: Folded, a: int, b: int) -> list[tuple[str, int, int]]:
    return [(iso, a + i, a + j) for iso, (i, j) in printed_dates(folded.text[a:b])]


def merger_agreement_date(folded: Folded, at: Span | None) -> Found | None:
    """The date in the paragraph that introduces the parties; the cover page must not contradict it."""
    text = folded.text

    def introduced(a: int, b: int) -> list[tuple[str, int, int]]:
        return [d for d in _dates(folded, a, b) if _INTRODUCES_DATE.search(text, max(0, d[1] - 40), d[1])]

    cover = introduced(0, 2500)
    opening = introduced(max(0, at[0] - 450), at[1]) if at else []
    if not (cover or opening) or (cover and opening and cover[0][0] != opening[0][0]):
        return None
    iso, a, b = (opening or cover)[0]
    return Found(iso, [folded.span(a, b)])


def outside_date(folded: Folded, signed: str) -> Read:
    """The first deadline the agreement names "Outside Date", "End Date" or the like, as a calendar date.

    That is the initial date; a later extended one has the same name. "Nine months after the date
    hereof" prints no date and stays pending. So does a date that a later amendment in the document
    replaces.
    """
    text = folded.text
    first = _named_deadline(folded, signed)
    if first is None:
        return None
    iso, a, b = first
    for amendment in _amendments(text, b):
        restated = _named_deadline(Folded(amendment), signed) if _OUTSIDE_DATE.search(amendment) else first
        if _replaced(amendment, text[a:b]) or _DATE_AMENDED.search(amendment) or not restated or restated[0] != iso:
            return AMENDED
    return Found(iso, [folded.span(a, b)])


def _named_deadline(folded: Folded, signed: str) -> tuple[str, int, int] | None:
    """``(ISO date, start, end)`` of the first named deadline after the signing date."""
    text = folded.text
    for m in _OUTSIDE_DATE.finditer(text):
        lo = max(0, m.start() - 330)
        cuts = [c.end() for c in _CLAUSE_CUT.finditer(text, lo, m.start())]
        dates = [d for d in _dates(folded, cuts[-1] if cuts else lo, m.start())
                 if _NAMED_NEXT.match(text[d[2]:m.start()])]
        if not dates and (means := _MEANS.match(text, m.end(), m.end() + 30)):
            dates = _dates(folded, means.end(), means.end() + 60)[:1]
        if dates and dates[-1][0] > signed:
            return dates[-1]
    return None


def _second_fee(text: str, parties: Iterable[str]) -> bool:
    """Whether the agreement names another amount the acquirer owes, or a day on which its fee changes.

    ``parties`` are the names the opening paragraph defines. A party other than the company that has
    a fee of its own ("Marvell Termination Fee") is the acquirer.
    """
    own = {p.lower() for p in parties} - {"company", "the company", "target"}
    names = [m["name"] for m in _OTHER_FEE.finditer(text) if not _PARENT_FEE.match(m[0])]
    return bool(_FEE_CHANGES.search(text)) or any(
        "Company" not in n and (_ACQUIRER_PAYS.search(n) or n.lower() in own) for n in names)


def parent_termination_fee(folded: Folded, parties: Iterable[str] = ()) -> Read:
    """The one amount the acquirer owes when the deal fails, in dollars and cents.

    Two amounts, a formula ("the lesser of") or a condition leave it pending. So does an amount that
    a later amendment in the document replaces.
    """
    text, found = folded.text, []
    for m in _PARENT_FEE.finditer(text):
        if means := _MEANS.match(text, m.end(), m.end() + 30):
            a = means.end()
            cut = _CLAUSE_CUT.search(text, a, a + 400)
            b = cut.start() if cut else a + 400
        else:
            a, b = max(0, m.start() - 420), m.start()
            cuts = [c.end() for c in _CLAUSE_CUT.finditer(text, a, b)]
            a = cuts[-1] if cuts else a
        amounts = list(_MONEY.finditer(text, a, b))
        if not (means and amounts or any(_NAMED_NEXT.match(text[x.end():b]) for x in amounts)):
            continue
        near = text[a:b] if means else text[max(a, amounts[0].start() - 60):amounts[-1].end()]
        if len(amounts) > 1 or _NOT_ONE_AMOUNT.search(near):
            return NOT_ONE_FEE
        found.append(amounts[0])
    if not found:
        return None
    amounts = {Decimal(x[1].replace(",", "")) * _SCALE[x[2]] for x in found}
    if any(_replaced(amendment, found[0][0]) for amendment in _amendments(text, found[0].end())):
        return AMENDED
    if len(amounts) > 1:
        return NOT_ONE_FEE
    if _second_fee(text, parties):
        return SECOND_FEE
    return Found(f"{amounts.pop():.2f}", [folded.span(*found[0].span())])


def merger_title(folded: Folded) -> Found | None:
    m = _TITLE.search(folded.text, 0, 9000)
    return Found(m[0], [folded.span(*m.span())]) if m else None


# ---------------------------------------------------------------------------
# CUAD: the text its annotators marked
# ---------------------------------------------------------------------------

#: A blank or a redaction mark. A value that holds one does not say what the parties agreed.
_REDACTED = re.compile(r"\[[\s*•●._…]*\]|\*\s?\*|(?<!\S)\*(?!\S)|_{2,}|\bredacted\b", re.IGNORECASE)
_LAW = re.compile(r"\blaws?\b|\blegislation\b", re.IGNORECASE)
_STATES_LAW = re.compile(r"\b(?:govern|constru|interpret|subject|accordance|controlled|appl(?:y|ies)\b)", re.IGNORECASE)
#: How a clause can name a place that the expert's answer spells differently.
_SAME_PLACE = {"peoplesrepublicofchina": ("prc", "china"), "england": ("english",), "switzerland": ("swiss",),
               "italy": ("italian",)}


_SIGNATURE = re.compile(r"\bs/|\\s\\|\btitle\b|\bsignature\b|-{8,}", re.IGNORECASE)
#: The page footer "Source: IBIO, INC., 8-K, 3/13/2020" prints the day of the SEC filing.
_FILED = re.compile(r"\bSource:.{0,150}?\d{1,2}/\d{1,2}/\d{4}", re.DOTALL)

#: Expert marks that were read against the document and do not answer the field.
REFUSED: dict[tuple[str, str], str] = {
    ("DOC-149b7222595e711b", "document_name"): "the title of an exhibit; the document is the endorsement agreement",
    ("DOC-e26b1d09695fbc94", "document_name"): "an exhibit letter, not a title",
    ("DOC-e69313c4bb90489c", "document_name"): "the heading of the second part, General Conditions",
    ("DOC-de4b2c50ee34d69c", "document_name"): "the headline of a press release about the agreement",
    ("DOC-e3f6015e5645a811", "document_name"): "a defined term; the title is Amendment 1 to Development Agreement",
    ("DOC-6d218964d407becd", "document_name"): "a name used in the body; the title says Reseller Agreement",
    ("DOC-f4652c0522ecdfb9", "document_name"): "starts inside the party's name, Watchit Media",
    ("DOC-36e20574734f5f6d", "agreement_date"): "the date of a signatory's power of attorney",
    ("DOC-b1f4f7eaa602b6a9", "agreement_date"): "the day the term commences",
    ("DOC-95e6370b97f1ab3e", "agreement_date"): "the effective date; the dated-as-of date is left blank",
    ("DOC-7037a114701d153a", "agreement_date"): "the effective date; the signatures are dated 1998-12-16",
    ("DOC-1f6e86d837280146", "agreement_date"): "the effective date; the parties executed it as of 1999-06-30",
    ("DOC-d230628e4ad99af0", "agreement_date"): "an endorsement's effective date; it is not dated or signed",
    ("DOC-de4b2c50ee34d69c", "agreement_date"): "the dateline of a press release about the agreement",
    ("DOC-9aea430e69313e2b", "agreement_date"): "the day the form was last updated",
    ("DOC-6b67382dcf833c5b", "agreement_date"): "signed on two dates, 2018-12-11 and 2020-01-10",
    ("DOC-0cd76becd72bd8ec", "governing_law"): "different clauses name Delaware and Illinois",
    ("DOC-79c78825d5767dc4", "governing_law"): "the law of the arbitration only",
    ("DOC-d752cdcdcbe803e8", "governing_law"): "the law the joint venture is formed under",
    ("DOC-29f09728179ec9b8", "renewal_terms"): "how the agreement ends, not how it renews",
    ("DOC-34904aee099a62c7", "renewal_terms"): "the length of the licence, not its renewal",
    ("DOC-b90a72cd70752da5", "renewal_terms"): "the term, not its renewal",
    ("DOC-4fb6419e37bff201", "renewal_terms"): "runs until terminated; nothing renews",
}

#: Expert marks that were read against the document and stand in the wrong place or stop too early:
#: the first and the last words of the passage that answers the field.
REMARKED: dict[tuple[str, str], tuple[str, str]] = {
    # CUAD marked the day the licence commences, and the day the agreement comes into force.
    ("DOC-34904aee099a62c7", "agreement_date"): ("is entered into as of November 15, 2012", "2012"),
    ("DOC-a41ac47e80ec56c9", "agreement_date"): ("Date: January 1, 2013", "2013"),
    # The mark stops at "if:", before the conditions of the right to renew.
    ("DOC-ec43cb18797f07d0", "renewal_terms"): ("Upon the expiration of the initial term",
                                                "then current qualification and training requirements."),
}


def _whole_words(raw: str, start: int, end: int) -> Span:
    """The span with cut words completed at both ends, and white space trimmed."""
    while start < end and raw[start].isspace():
        start += 1
    while end > start and raw[end - 1].isspace():
        end -= 1
    while start and raw[start - 1].isalnum() and raw[start].isalnum():
        start -= 1
    while end < len(raw) and raw[end - 1].isalnum() and raw[end].isalnum():
        end += 1
    return start, end


def _passage(raw: str, first: str, last: str) -> list[Span]:
    """The span from the words ``first`` through the next words ``last``, whatever the spacing."""
    start, end = (re.compile(r"\s+".join(map(re.escape, words.split()))) for words in (first, last))
    a = start.search(raw)
    b = end.search(raw, a.start()) if a else None
    return [(a.start(), b.end())] if a and b else []


#: The footer "Page 55 of 80" on a line of its own.
_PAGE_FOOTER = re.compile(r"\s*\n\s*Page \d{1,3} of \d{1,3}\s*\n\s*")


def _without_footers(raw: str, span: Span) -> list[Span]:
    """The span in pieces that leave out the page footers inside it."""
    spans, at = [], span[0]
    for m in _PAGE_FOOTER.finditer(raw, *span):
        spans.append((at, m.start()))
        at = m.end()
    return [*spans, (at, span[1])]


def _marked(row: Row, category: str) -> list[Span]:
    """The spans CUAD marked for ``category``, in document order, without repeats inside another."""
    raw, out = str(row["doc_text"]), []
    clauses = json.loads(gt(row)["cuad_clause_labels"])
    for s in sorted(clauses.get(category, []), key=lambda s: (s["start"], -len(s["text"]))):
        span = _whole_words(raw, s["start"], s["start"] + len(s["text"]))
        if span[1] > span[0] and not (out and span[1] <= out[-1][1]):
            out.append(span)
    return out


def _document_name(raw: str, spans: Sequence[Span], answer: str) -> Found | None:
    """The marked title. Marks with only white space between them are one title printed on two lines.

    Marks that stand apart are different titles; the one the expert listed first counts.
    """
    titles: list[list[Span]] = []
    for span in spans:
        if titles and not raw[titles[-1][-1][1]:span[0]].strip():
            titles[-1].append(span)
        else:
            titles.append([span])
    first = _letters(answer.split("\n")[0])
    best = next((t for t in titles if first and _letters(printed(raw, t)).startswith(first[:40])),
                titles[0] if titles else None)
    if best is None:
        return None
    *head, (a, b) = best
    tail = _TITLE_TAIL.search(raw[a:b])
    if tail:
        b = a + tail.start()
    return Found(printed(raw, [*head, (a, b)]), [*head, (a, b)])


def _letters(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


#: What an annotator dragged along after a title: ``(the "A``, a comma, ``is``.
_TITLE_TAIL = re.compile(r"(?:[\s,;:.]*\([^()]{0,14}|[\s,;:]+(?:is|dated|d|by)?|[\s“\"]+)$")


def _cuad_agreement_date(raw: str, spans: Sequence[Span], answer: str) -> Read:
    """The expert's date, where the marked text prints the same date.

    CUAD took the later of two signature dates when the agreement states no date of its own. Which
    one dates the agreement is a judgement, so those stay pending.
    """
    iso = iso_answer(answer)
    hits = [(a + i, a + j) for a, b in spans for d, (i, j) in printed_dates(raw[a:b]) if d == iso]
    if not hits:
        return "the marked text does not print the date the expert answered" if iso and spans else None
    a, b = hits[0]
    around, day = _FILED.sub("", raw[max(0, a - 250):b + 250]), date.fromisoformat(iso)
    near = (date.fromisoformat(d) for d, _ in printed_dates(around))
    if (_SIGNATURE.search(around) and not _INTRODUCES_DATE.search(squash(raw[max(0, a - 250):a]) + " ")
            and any(0 < abs((d - day).days) <= 45 for d in near)):
        return "signed on different dates, and no date of its own"
    return Found(iso, [(a, b)])


def _joined_at_page_breaks(raw: str, spans: Sequence[Span]) -> list[list[Span]]:
    """Marks grouped into clauses: a mark that stops in mid sentence goes on after the page break."""
    clauses: list[list[Span]] = []
    for span in spans:
        if clauses and span[0] - clauses[-1][-1][1] < 300 and raw[clauses[-1][-1][1] - 1] not in ".;":
            clauses[-1].append(span)
        else:
            clauses.append([span])
    return clauses


def _cuad_governing_law(raw: str, spans: Sequence[Span], answer: str) -> Read:
    """The first marked sentence that says which law governs, without the forum sentences beside it.

    A few words ("Governing Law; Venue.") are a heading. The sentence must name the place the expert
    answered.
    """
    for clause in _joined_at_page_breaks(raw, spans):
        parts = clause
        if len(clause) == 1:
            a, b = clause[0]
            cuts = [a, *(a + m.end() for m in _SENTENCE_START.finditer(raw[a:b])), b]
            parts = [_whole_words(raw, i, j) for i, j in pairwise(cuts)
                     if _LAW.search(raw[i:j]) and _STATES_LAW.search(raw[i:j]) and len(raw[i:j].split()) > 6][:1]
        value = printed(raw, parts)
        if not (_LAW.search(value) and _STATES_LAW.search(value)):
            continue
        *head, (a, b) = parts
        b = _full_stop(raw, b)
        for trim in (_ENUMERATOR, _HEADING, _ENUMERATOR):
            if not head and (lead := trim.match(raw[a:b])):
                a += lead.end()
        spans = [s for part in (*head, (a, b)) for s in _without_footers(raw, part)]
        value, place = printed(raw, spans), _letters(re.split(r"[,;\n]", answer)[0])
        named = place and any(p in _letters(value) for p in (place, *_SAME_PLACE.get(place, ())))
        return Found(value, spans) if named else "the marked sentence does not name the place the expert answered"
    return None


def _cuad_renewal(raw: str, spans: Sequence[Span], answer: str) -> Found | None:
    """The marked renewal clause itself: CUAD's own answer is a paraphrase ("successive 1 year")."""
    if not (spans and answer.strip()):
        return None
    *head, (a, b) = spans
    spans = [s for part in (*head, (a, _full_stop(raw, b))) for s in _without_footers(raw, part)]
    return Found(printed(raw, spans), spans)


def _full_stop(raw: str, end: int) -> int:
    """``end`` moved past the full stop a mark left out."""
    return end + (raw[end - 1] != "." and raw[end:end + 1] == ".")


_CUAD_FIELDS = {
    "document_name": ("Document Name", "Document Name-Answer", _document_name),
    "agreement_date": ("Agreement Date", "Agreement Date-Answer", _cuad_agreement_date),
    "governing_law": ("Governing Law", "Governing Law-Answer", _cuad_governing_law),
    "renewal_terms": ("Renewal Term", "Renewal Term-Answer", _cuad_renewal),
}


# ---------------------------------------------------------------------------
# Writing the labels
# ---------------------------------------------------------------------------

def _publish(edits: Edits, row: Row, field: str, found: Read, done: Counter[str], *, rule: str, reason: str,
             basis: str = "rule", signer: str = "") -> None:
    """Write ``found``, or ``pending_annotation`` with the reason why. A cell a person decided stays as it is.

    A value that holds a blank or a redaction is not published.
    """
    if decided(edits, str(row["document_id"]), field):
        return
    if isinstance(found, Found):
        if not _REDACTED.search(" ".join(found.value) if isinstance(found.value, list) else found.value):
            edits.set(row, field, found.value, rule=rule, reason=reason, basis=basis, signer=signer, spans=found.spans)
            done[field] += 1
            return
        found = "the answer holds a blank or a redaction"
    if is_blank(gt(row).get(field)):
        edits.set(row, field, "", PENDING, rule=rule, reason=found or "no answer that the document supports")


def _is_cuad(row: Row) -> bool:
    return row["expected"] == "contract" and "cuad" in str(row["source_corpus"]).lower()


def _file_key(filename: str) -> str:
    return _letters(re.sub(r"\.pdf'?$", "", filename, flags=re.IGNORECASE))


def label_contracts(edits: Edits, master: Iterable[Mapping[str, str]]) -> Counter[str]:
    """Label the CUAD contracts from CUAD's ``master_clauses.csv``; return the values written per field."""
    answers = {_file_key(m["Filename"]): m for m in master}
    done: Counter[str] = Counter()
    for row in filter(_is_cuad, edits.rows):
        expert = answers.get(_file_key(str(row["filename"])))
        if expert is None:
            raise ValueError(f"{row['document_id']}: {row['filename']} is not in the CUAD master clauses")
        for field, (category, column, read) in _CUAD_FIELDS.items():
            raw, cell = str(row["doc_text"]), (str(row["document_id"]), field)
            marks = _passage(raw, *REMARKED[cell]) if cell in REMARKED else _marked(row, category)
            found = read(raw, marks, expert[column])
            if cell in REFUSED:
                found = f"the expert mark was refused: {REFUSED[cell]}"
            _publish(edits, row, field, found, done, rule="cuad_expert_answer", basis="expert",
                     reason=f"CUAD {category}")
    return done


def label_ex10(edits: Edits) -> Counter[str]:
    """Label ``governing_law`` of the EDGAR EX-10 contracts, which have no expert answers."""
    done: Counter[str] = Counter()
    for row in edits.rows:
        if row["expected"] != "contract" or _is_cuad(row):
            continue
        for field in CONTRACT_FIELDS:
            found: Read = "not attempted: EX-10 exhibits have no expert answers"
            if field == "governing_law":
                found = governing_law_sentence(str(row["doc_text"]), one_place=True)
            _publish(edits, row, field, found, done, rule="printed_in_document",
                     reason="the one sentence naming the governing law")
    return done


# ---------------------------------------------------------------------------
# MAUD: consideration, and the answers as one table
# ---------------------------------------------------------------------------

_CONSIDERATION = {"All Cash": "all_cash", "All Stock": "all_stock", "Mixed Cash/Stock": "mixed_cash_stock",
                  "Mixed Cash/Stock: Election": "mixed_cash_stock_election"}
_CONSIDERATION_QUESTION = "Type of Consideration-Answer"


class _Letters(Folded):
    """The text as lower-case letters and digits only, so an excerpt matches whatever its layout.

    ``body`` is where the opening paragraph starts, behind the cover and the table of contents.
    """

    def __init__(self, raw: str) -> None:
        super().__init__(raw, r"[A-Za-z0-9]+", "")
        self.text = self.text.lower()
        folded = Folded(raw)
        at = _preamble(folded.text)
        self.body = len(_letters(raw[:folded.span(at[0], at[0] + 1)[0]])) if at else 0


#: MAUD's own marks inside an excerpt: text it left out, and the page it came from.
_EXCERPT_CUT = re.compile(r"<omitted>|\(\s*Pages?\s*[\divxlc,\-–\s]+(?:and\s*\d+\s*)?\)|\[\s*\*+\s*\]", re.IGNORECASE)
_SHORTEST_PIECE = 20
#: A piece this long is no heading.
_UNMISTAKABLE = 120


def _place(text: str, piece: str, lo: int, hi: int) -> Span | None:
    """Where ``piece`` stands in ``text[lo:hi]``: exactly, or by its head and tail around small differences."""
    at = text.find(piece, lo, hi)
    if at >= 0:
        return at, at + len(piece)
    if len(piece) < 120:
        return None
    head = text.find(piece[:50], lo, hi)
    tail = text.find(piece[-50:], head, hi) if head >= 0 else -1
    if tail < 0 or not 0.9 * len(piece) <= tail + 50 - head <= len(piece) + max(0.1 * len(piece), 250):
        return None
    return head, tail + 50


def _excerpt_spans(letters: _Letters, excerpt: str) -> tuple[list[Span], bool]:
    """``(spans, every piece was found)`` of an excerpt.

    The longest piece is placed first and the others before or after it. A short piece counts only
    behind the table of contents, which prints every heading too. MAUD repeats some pieces, so spans that
    overlap are merged.
    """
    pieces = [p for part in _EXCERPT_CUT.split(excerpt) if len(p := _letters(part)) >= _SHORTEST_PIECE]
    if not pieces:
        return [], False
    text, n = letters.text, len(letters.text)
    k = max(range(len(pieces)), key=lambda i: len(pieces[i]))
    anchor = _place(text, pieces[k], 0, n)
    if anchor is None:
        return [], False

    def anywhere(piece: str) -> Span | None:
        return _place(text, piece, 0 if len(piece) >= _UNMISTAKABLE else letters.body, n)

    out: list[Span | None] = [anchor]
    pos, edge = anchor[1], anchor[0]
    for piece in pieces[k + 1:]:
        out.append(hit := _place(text, piece, pos, n) or anywhere(piece))
        pos = hit[1] if hit else pos
    for piece in reversed(pieces[:k]):
        last = text.rfind(piece, letters.body, edge)
        out.insert(0, hit := (last, last + len(piece)) if last >= 0 else anywhere(piece))
        edge = hit[0] if hit else edge
    spans: list[Span] = []
    for a, b in sorted(letters.span(*h) for h in out if h):
        if spans and a < spans[-1][1]:
            spans[-1] = spans[-1][0], max(b, spans[-1][1])
        else:
            spans.append((a, b))
    return spans, all(out)


def _maud_records(rows: Iterable[Row], maud: Iterable[Mapping[str, str]]) -> dict[str, list[Mapping[str, str]]]:
    """MAUD's ``main`` record of each question, per merger agreement.

    The ``abridged`` and ``rare_answers`` records repeat the same questions for model training.
    """
    contracts = {str(r["metadata"]["contract"]): str(r["document_id"]) for r in rows if r["expected"] == "merger_agreement"}
    out: dict[str, dict[tuple[str, ...], Mapping[str, str]]] = {doc: {} for doc in contracts.values()}
    for m in maud:
        if m["data_type"] == "main" and (doc := contracts.get(m["contract_name"])):
            key = (m["text_type"], m["question"], m["subquestion"])
            if out[doc].setdefault(key, m)["answer"] != m["answer"]:
                raise ValueError(f"{doc}: two MAUD answers for {key}")
    return {doc: [found[k] for k in sorted(found)] for doc, found in out.items()}


def maud_answer_rows(rows: Sequence[Row], maud: Iterable[Mapping[str, str]]) -> list[dict[str, Any]]:
    """One row per MAUD question answered for a merger agreement, with the excerpt's place in ``doc_text``.

    An excerpt can join sentences from distant sections: ``excerpt_spans`` lists the pieces that were found
    and ``excerpt_start`` and ``excerpt_end`` enclose them. ``excerpt_found`` is true only when every piece
    was. An answer whose excerpt lies in text the document has lost is still the expert's answer about that
    agreement, so it stays, with ``excerpt_found`` false.
    """
    records, out = _maud_records(rows, maud), []
    for row in rows:
        doc = str(row["document_id"])
        if not records.get(doc):
            continue
        letters, placed = _Letters(str(row["doc_text"])), {}
        for m in records[doc]:
            excerpt = m["text"]
            if excerpt not in placed:
                placed[excerpt] = _excerpt_spans(letters, excerpt)
            spans, whole = placed[excerpt]
            out.append({
                "document_id": doc, "filename": row["filename"], "split": row["split"],
                "contract_name": m["contract_name"], "category": m["category"], "text_type": m["text_type"],
                "maud_question": m["question"], "subquestion": "" if m["subquestion"] == "<NONE>" else m["subquestion"],
                "answer": m["answer"], "excerpt": excerpt,
                "excerpt_start": spans[0][0] if spans else -1, "excerpt_end": spans[-1][1] if spans else -1,
                "excerpt_found": whole, "excerpt_spans": [{"start": a, "end": b} for a, b in spans],
            })
    return out


def cuad_clause_rows(rows: Sequence[Row]) -> list[dict[str, Any]]:
    """One row per text CUAD marked, exactly as marked. ``cut_word`` flags a mark that starts or ends inside a word."""
    out = []
    for row in filter(_is_cuad, rows):
        raw = str(row["doc_text"])
        for category, marks in sorted(json.loads(gt(row)["cuad_clause_labels"]).items()):
            for m in sorted(marks, key=lambda m: (m["start"], len(m["text"]))):
                start, end = m["start"], m["start"] + len(m["text"])
                if raw[start:end] != m["text"]:
                    raise ValueError(f"{row['document_id']}/{category}: the mark at {start} is not the document's text")
                whole = _whole_words(raw, start, end)
                out.append({"document_id": row["document_id"], "filename": row["filename"], "split": row["split"],
                            "category": category, "start": start, "end": end, "text": m["text"],
                            "cut_word": whole[0] < start or whole[1] > end})
    return out


def _consideration(edits: Edits, row: Row, answers: Sequence[Mapping[str, str]], proposal: Mapping[str, str] | None,
                   ) -> tuple[Read, str, str]:
    """``(found, basis, signer)`` of ``merger_consideration``.

    A subclass that a person signed (or a preview proposes) decides it. Otherwise the MAUD expert must
    agree with the published subclass, and no undecided proposal may dispute that subclass.
    """
    doc, raw, subclass = str(row["document_id"]), str(row["doc_text"]), str(row["expected_subclass"])
    basis, _, signer = edits.provenance.get((doc, "expected_subclass"), "").partition(":")
    if basis in ("signed", "preview"):
        quote = _letters(proposal["evidence"]) if proposal else ""
        letters = _Letters(raw)
        at = _place(letters.text, quote, 0, len(letters.text)) if quote else None
        found: Read = Found(subclass, [letters.span(*at)]) if at else "the quote is not in the document"
        if subclass not in _CONSIDERATION.values():
            found = f"the subclass {subclass!r} is no type of consideration that MAUD has"
        return found, basis, signer if basis == "signed" else ""
    expert = next((m for m in answers if m["question"] == _CONSIDERATION_QUESTION), None)
    if proposal and not proposal["decided_by"]:
        return "an undecided proposal disputes the subclass", "expert", ""
    if expert is None:
        return "MAUD has no answer on the type of consideration", "expert", ""
    if _CONSIDERATION.get(expert["answer"]) != subclass:
        return "the expert answer differs from the subclass", "expert", ""
    spans, _ = _excerpt_spans(_Letters(raw), expert["text"])
    return Found(subclass, spans) if spans else "the expert's excerpt is not in the document", "expert", ""


def _correct_clause_map(edits: Edits, row: Row, records: Iterable[Mapping[str, str]]) -> bool:
    """Set each ``maud_clause_labels`` entry that MAUD's ``main`` record contradicts to the main answer.

    The map holds one answer per clause type and does not say to which question. An entry is wrong
    only if no main record of that type gives its answer, and a question to which another record gives
    it has a different main answer. Wording that no record holds is the map's own and stays.
    """
    clauses, wrong = json.loads(gt(row).get("maud_clause_labels") or "{}"), []
    for kind, entry in clauses.items():
        asked = [m for m in records if m["text_type"] == kind]
        main = {(m["question"], m["subquestion"]): m for m in asked if m["data_type"] == "main"}
        if entry["answer"] in {m["answer"] for m in main.values()}:
            continue
        right = {q: main[q] for m in asked if m["answer"] == entry["answer"]
                 and (q := (m["question"], m["subquestion"])) in main}
        if len(right) == 1:
            [m] = right.values()
            entry |= {"answer": m["answer"], "label_idx": m["label"], "excerpt_chars": len(m["text"])}
            wrong.append(kind)
    return bool(wrong) and edits.set(
        row, "maud_clause_labels", clauses, rule="maud_main_record", basis="expert",
        reason=f"MAUD's main record answers otherwise: {', '.join(wrong)}")


def label_mergers(edits: Edits, maud: Iterable[Mapping[str, str]], proposals: Iterable[Mapping[str, str]],
                  ) -> Counter[str]:
    """Label the merger agreements; return the values written per field.

    ``proposals`` is the loaded proposal sheet. Run this after it is applied: ``merger_consideration``
    follows a subclass it sets.
    """
    maud = list(maud)
    mergers = [r for r in edits.rows if r["expected"] == "merger_agreement"]
    answers, every = _maud_records(mergers, maud), defaultdict(list)
    for m in maud:
        every[m["contract_name"]].append(m)
    subclass_rows = {p["document_id"]: p for p in proposals if p["field"] == "expected_subclass"}
    done: Counter[str] = Counter()
    for row in mergers:
        doc, raw = str(row["document_id"]), str(row["doc_text"])
        folded = Folded(raw)
        at = _preamble(folded.text)
        named = _parties(folded, at) if at else []
        signed = merger_agreement_date(folded, at)
        found: dict[str, Read] = {
            "document_name": merger_title(folded),
            "agreement_date": signed,
            "governing_law": governing_law_sentence(raw, one_place=False),
            "outside_date": outside_date(folded, signed.value) if signed else None,
            "parent_termination_fee": parent_termination_fee(folded, [alias for alias, _ in named]),
            **merger_parties(named),
        }
        for field in MERGER_FIELDS[:-1]:
            _publish(edits, row, field, found.get(field), done, rule="printed_in_document",
                     reason=f"{field} as the agreement prints it")
        consideration, basis, signer = _consideration(edits, row, answers[doc], subclass_rows.get(doc))
        _publish(edits, row, "merger_consideration", consideration, done, basis=basis, signer=signer,
                 rule="maud_expert_answer" if basis == "expert" else "subclass_decision",
                 reason="MAUD type of consideration, equal to the subclass" if basis == "expert"
                 else "follows the subclass decided on the proposal sheet")
        done["maud_clause_labels"] += _correct_clause_map(edits, row, every[str(row["metadata"]["contract"])])
    return done
