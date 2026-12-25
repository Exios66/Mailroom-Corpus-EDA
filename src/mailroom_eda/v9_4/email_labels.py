"""Sender, recipients, send date and threads of the emails, read from their own printed header.

v9.3.1 put each email's header back on top of ``doc_text``: ``Date``, ``From``, ``To`` and ``Cc``
hold machine addresses, ``X-From``, ``X-To`` and ``X-cc`` hold the names a reader sees. A label
copies the ``X-`` form as printed (the address only where no name is printed) and records where it
stands. The addresses are used to check how a name list divides, because a comma both separates
people and stands inside ``Last, First``. A list the two lines do not settle stays pending.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable
from copy import deepcopy
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, NamedTuple

from .core import ABSENT, PENDING, POPULATED, Edits, Row

HEADER_NAMES = ("Date", "From", "To", "Cc", "Subject", "X-From", "X-To", "X-cc")
RULE = "email_header"

#: A recipient list the mail software does not print: its words for one, or a group name alone
#: (``"FT.com Users":,``).
SUPPRESSED = re.compile(r"undisclosed|recipient list (?:suppressed|not shown)|unlisted.recipients|\":,?$", re.IGNORECASE)
#: ``raniere.1@osu.edu <G>``: the software cut the first letter of a name into the address.
_GARBLED = re.compile(r"<[^<>]?>")

#: A quoted name, an ``<address>`` or a ``(comment)`` protects its commas; any other comma separates.
_PROTECTED_OR_SEPARATOR = re.compile(
    r"""\"[^"]*"|(?<![^\s,])'[^',]+, ?[^',]+'|<[^<>]*>|\([^()]*\)|(,)""")
#: What Notes and Exchange add after a name: ``<address>``, ``/HOU/ECT@ECT``, ``(E-mail)``.
_TAILS = (
    re.compile(r"\s*<[^<>]*>$"),
    re.compile(r"(?:/[^/@<>,]+)*\s*@ ?[A-Z]\w*(?: Communications)?$"),
    re.compile(r"\s*\\?\(E-mail(?: \d)?\\?\)$"),
    re.compile(r",$|\s+\*$"),
)
#: ``ann@x.com (Lee, Ann)``: the name stands in a comment behind the address.
_COMMENT_NAME = re.compile(r"[^\s<>()]+@[^\s<>()]+\s+\(([^()]+)\)")
#: Marks some address books print before a name (``-         *CFinch@PepcoEnergy.com``, ``:Rhonda``).
_LEAD = re.compile(r"(?:-\s+\*|:)(?=\w)")
#: The second half of ``Last, First <address>``; Exchange prints it empty for a one-part name.
_FIRST_NAME = re.compile(r"[^\"'<>@][^\"<>@]*<|</o=", re.IGNORECASE)
#: The body names an addressee where the header names none.
_SALUTATION = re.compile(r"\s*Dear\b", re.IGNORECASE)
_READABLE = re.compile(r"(?!@|/o=)[^<>\"]*[A-Za-z0-9][^<>\"]*", re.IGNORECASE)


class Name(NamedTuple):
    """A printed name with ``text == doc_text[start:start + len(text)]``."""

    start: int
    text: str

    @property
    def span(self) -> tuple[int, int]:
        return self.start, self.start + len(self.text)


class People(NamedTuple):
    """The names on one header line, or the ``problem`` that keeps the line from being read."""

    names: tuple[Name, ...] = ()
    problem: str = ""


class Header(NamedTuple):
    """The parsed header. ``lines`` maps a header name to its printed value; the body is at ``end``."""

    lines: dict[str, Name]
    end: int
    sender: People
    to: People
    cc: People
    date: str


def header_lines(text: str) -> tuple[dict[str, Name], int]:
    """The header lines opening ``text``, and the offset where the body starts.

    A ``Subject:`` line right after the block belongs to the header too: the restoration left it
    there when the old text already opened with it.
    """
    lines: dict[str, Name] = {}
    pos = 0
    for m in re.finditer(r"([\w-]+):([^\n]*)(?:\n|\Z)", text):
        if m.start() != pos or m[1] not in HEADER_NAMES or m[1] in lines:
            break
        lines[m[1]] = _stripped(m.start(2), m[2])
        pos = m.end()
    late = re.compile(r"\n*Subject:([^\n]*)").match(text, pos)
    if late and "Subject" not in lines:
        lines["Subject"] = _stripped(late.start(1), late[1])
        pos = late.end()
    return lines, pos


def _stripped(start: int, raw: str) -> Name:
    return Name(start + len(raw) - len(raw.lstrip()), raw.strip())


def _parts(line: Name) -> list[Name]:
    """The line cut at every comma outside a quoted name or an ``<address>``."""
    cuts = [m.start() for m in _PROTECTED_OR_SEPARATOR.finditer(line.text) if m[1]]
    starts = [0, *(c + 1 for c in cuts)]
    parts = (_stripped(line.start + a, line.text[a:b]) for a, b in zip(starts, [*cuts, None], strict=True))
    return [p for p in parts if p.text]


def _bare(part: Name) -> bool:
    return not re.search(r"[<>@\"]", part.text)


def _entries(line: Name) -> list[Name]:
    """The people on a line: its parts, with each bare ``Last`` joined to a following ``First <address>``.

    Exchange and Outlook print ``Last, First <address>``; Notes prints ``First Last`` with no
    address, or quotes the name, so a bare part before an unquoted ``name <`` is a surname.
    """
    out: list[Name] = []
    for part in _parts(line):
        if out and _bare(out[-1]) and _FIRST_NAME.match(part.text):
            start = out.pop().start
            part = Name(start, line.text[start - line.start:part.span[1] - line.start])
        out.append(part)
    return out


def _display(entry: Name) -> Name:
    """The name inside an entry, without the address, routing domain and quotes printed around it."""
    start, text = entry
    while True:
        before = text
        for tail in _TAILS:
            text = tail.sub("", text) or text
        if len(text) > 2 and (text[0] in "\"'" and text[-1] in "\"'" or text[0] == "<" and text[-1] == ">"):
            start, text = _stripped(start + 1, text[1:-1])
        if lead := _LEAD.match(text):
            start, text = start + lead.end(), text[lead.end():]
        if comment := _COMMENT_NAME.fullmatch(text):
            start, text = _stripped(start + comment.start(1), comment[1])
        if text == before:
            return Name(start, text)


def _addresses(line: Name | None) -> int:
    return sum(bool(a.strip()) for a in line.text.split(",")) if line else 0


def _people(names: Name | None, addresses: Name | None) -> People:
    """The names on an ``X-`` line, checked against its address line.

    The address line drops people whose address the mail software could not write out, so the two
    counts may differ. Then a one-word part with no address could be half of ``Last, First``, and
    the line stays unread.
    """
    if not names or not names.text:
        return People(problem="the header prints addresses but no names") if _addresses(addresses) else People()
    if SUPPRESSED.search(names.text):
        return People(problem="the header does not show the recipient list")
    if _GARBLED.search(names.text):
        return People(problem="the names on the line are garbled")
    entries = _entries(names)
    if len(entries) != _addresses(addresses) and any(_bare(e) and " " not in e.text for e in entries):
        return People(problem="the list does not show where one name ends")
    found = tuple(_display(e) for e in entries)
    if not all(_READABLE.fullmatch(n.text) for n in found):
        return People(problem="the names on the line are garbled")
    return People(found)


def _sender(line: Name | None) -> People:
    """The one name on the ``X-From`` line, whose commas never separate people."""
    if not line or not line.text:
        return People()
    name = _display(line)
    if not _READABLE.fullmatch(name.text):
        return People(problem="the header prints no sender name")
    return People((name,))


def _iso_date(line: Name | None) -> str:
    try:
        return parsedate_to_datetime(line.text).date().isoformat() if line else ""
    except ValueError:
        return ""


def parse_header(text: str) -> Header:
    """Read the header at the top of ``text``. The date is the day the ``Date:`` line prints."""
    lines, end = header_lines(text)
    return Header(lines, end, _sender(lines.get("X-From")), _people(lines.get("X-To"), lines.get("To")),
                  _people(lines.get("X-cc"), lines.get("Cc")), _iso_date(lines.get("Date")))


def _unique(names: Iterable[Name]) -> list[Name]:
    """Each name once, as first printed. Two that differ only in case are one."""
    seen: dict[str, Name] = {}
    for n in names:
        seen.setdefault(n.text.casefold(), n)
    return list(seen.values())


def label_headers(edits: Edits) -> Counter[str]:
    """Label every email's sender, recipient, additional recipients and send date.

    The recipient is the first name on the To line; the additional recipients are the other names on
    the To and Cc lines, each once, in printed order. An empty To line is an absence, unless the body
    opens with a salutation: the definition also accepts that name, so the recipient stays pending.
    A line that cannot be read leaves every field it feeds pending. Returns a count per
    ``field:presence code``.
    """
    counts: Counter[str] = Counter()

    def put(row: Row, field: str, names: list[Name], problem: str, value: Any) -> None:
        code = PENDING if problem else POPULATED if names else ABSENT
        reason = problem or ("printed in the email header" if names else "the email header names nobody here")
        edits.set(row, field, value, code, rule=RULE, reason=reason, spans=[n.span for n in names])
        counts[f"{field}:{code}"] += 1

    for row in edits.rows:
        if row["expected"] != "correspondence":
            continue
        text = str(row["doc_text"])
        h = parse_header(text)
        greets = not h.to.names and _SALUTATION.match(text, h.end)
        unread = h.to.problem or ("the To line is empty but the body greets someone" if greets else "")
        for name, line, problem in (("sender", h.sender, h.sender.problem), ("recipient", h.to, unread)):
            put(row, name, list(line.names[:1]), problem, line.names[0].text if line.names else "")
        problem = h.to.problem or h.cc.problem
        others = [] if problem else [n for n in _unique([*h.to.names, *h.cc.names]) if n not in h.to.names[:1]]
        put(row, "additional_recipients", others, problem, [n.text for n in others])
        code = POPULATED if h.date else PENDING
        edits.set(row, "communication_date", h.date, code, rule=RULE,
                  reason="the day the Date line prints" if h.date else "the Date line is not a date",
                  spans=[h.lines["Date"].span] if h.date else [])
        counts[f"communication_date:{code}"] += 1
    return counts


THREADS_JSON = Path(__file__).with_name("thread_groups.json")
THREAD_RULE = "email_thread"
_REPLY = re.compile(r"\s*(?:re|fwd?)\s*:", re.IGNORECASE)
#: The matter columns a thread fills; every other email leaves them empty.
_NO_THREAD: dict[str, Any] = {
    "matter_id": "", "matter_construction": "", "group_id": "", "group_role": "", "relationships": [],
    "related_document_ids": [], "thread_position": "", "thread_size": "", "thread_evidence": "",
}


def _letters(text: str) -> str:
    """The text without case, spaces, ``>`` marks and punctuation, so a quoted copy compares equal."""
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _link_holds(kind: str, child: Row, parent: Row) -> bool:
    """Whether the text of ``child`` shows the evidence the thread list claims for it."""
    from ..matter import normalize_subject

    heads = [parse_header(str(r["doc_text"])) for r in (child, parent)]
    new, old = (_letters(str(r["doc_text"])[h.end:]) for r, h in zip((child, parent), heads, strict=True))
    if kind == "reply_prefix":
        subjects = [h.lines["Subject"].text for h in heads]
        return bool(_REPLY.match(subjects[0])) and normalize_subject(subjects[0]) == normalize_subject(subjects[1])
    if kind == "quoted_parent":  # its opening words, after the words of the new email
        return new.find(old[:120]) > 0
    if kind == "same_message":
        return old in new and heads[0].sender.names[0].text == heads[1].sender.names[0].text
    if kind == "shared_parent":  # both end with the same forwarded message
        return new[-1000:] == old[-1000:]
    raise ValueError(f"unknown thread evidence {kind!r}")


def _sent(row: Row) -> Any:
    return parsedate_to_datetime(header_lines(str(row["doc_text"]))[0]["Date"].text)


def _thread_columns(rows: list[Row], evidence: list[list[str]]) -> list[dict[str, Any]]:
    """The matter columns of one thread, in the ids and meanings of ``mailroom_eda.matter``.

    An email carries ``responds_to`` only when it is not the first and shows a ``Re:``/``Fw:`` prefix
    or quotes an earlier email of the thread; ``thread_evidence`` says which.
    """
    from ..matter import _stable_hash, normalize_subject

    subject = normalize_subject(header_lines(str(rows[0]["doc_text"]))[0]["Subject"].text)
    kind, key = ("SUBJ", subject) if subject else ("QUOTE", str(rows[0]["document_id"]))
    custodian = str(rows[0]["filename"]).split("/")[0]
    ids = [str(r["document_id"]) for r in rows]
    return [{
        "matter_id": f"MATTER-{kind}-{custodian}-{_stable_hash(key, 12)}",
        "matter_construction": "heuristic_reconstructed",
        "group_id": f"GROUP-{kind}-{_stable_hash(key, 10)}",
        "group_role": "correspondence",
        "relationships": ["responds_to"] if {"reply_prefix", "quoted_parent"} & set(kinds) else [],
        "related_document_ids": ids[:i] + ids[i + 1:],
        "thread_position": i,
        "thread_size": len(rows),
        "thread_evidence": "+".join(kinds) or "thread_start",
    } for i, kinds in enumerate(evidence)]


def apply_threads(edits: Edits, path: Path = THREADS_JSON) -> dict[str, int]:
    """Publish the listed email threads and empty the matter columns of the listed false one.

    Each listed link is checked against the two texts, and the emails of a thread must stand in the
    order they were sent; a link that does not hold stops the build. A row that carries a thread the
    list does not mention stops it too, so no published thread is dropped without a reason.
    """
    listing = json.loads(path.read_text(encoding="utf-8"))
    columns: dict[str, dict[str, Any]] = {}
    reasons: dict[str, str] = {}
    for group in listing["threads"]:
        emails = group["emails"]
        rows = [edits.by_id[e["document_id"]] for e in emails]
        if len(rows) < 2:
            raise ValueError(f"{group['about']}: fewer than two emails")
        if [_sent(r) for r in rows] != sorted(_sent(r) for r in rows):
            raise ValueError(f"{group['about']}: the emails are not in the order they were sent")
        for i, e in enumerate(emails):
            earlier = {str(r["document_id"]): r for r in rows[:i]}
            if bool(e["evidence"]) != (i > 0):
                raise ValueError(f"{e['document_id']}: every email after the first needs evidence")
            for kind in e["evidence"]:
                if not _link_holds(kind, rows[i], earlier[e.get("parent", emails[0]["document_id"])]):
                    raise ValueError(f"{e['document_id']}: the text does not show {kind}")
        for row, cols in zip(rows, _thread_columns(rows, [e["evidence"] for e in emails]), strict=True):
            if row["document_id"] in columns:
                raise ValueError(f"{row['document_id']} is in two threads")
            columns[str(row["document_id"])] = cols
            reasons[str(row["document_id"])] = f"email thread: {group['about']}"
    for false in listing["removed"]:
        for doc_id in false["document_ids"]:
            columns[doc_id], reasons[doc_id] = deepcopy(_NO_THREAD), false["reason"]

    for row in edits.rows:
        if row["expected"] == "correspondence" and row["matter_id"] and row["document_id"] not in columns:
            raise ValueError(f"{row['document_id']}: its published thread is not in {path.name}")
    for doc_id, cols in columns.items():
        row = edits.by_id[doc_id]
        for column, value in cols.items():
            edits.set_top(row, column, value, rule=THREAD_RULE, reason=reasons[doc_id])
        for mirror in ("relationships", "related_document_ids"):
            edits.set_meta(row, mirror, cols[mirror], rule=THREAD_RULE, reason=reasons[doc_id])
    listed = [c for c in columns.values() if c["matter_id"]]
    return {"threads": len(listing["threads"]), "rows": len(listed),
            "responds_to": sum(bool(c["relationships"]) for c in listed),
            "removed": len(columns) - len(listed)}
