"""The ``documents`` config: one descriptive row per document, none of it a scored label.

Two columns are computed here from the text alone. ``near_dup_group`` joins documents whose words
are nearly the same, so a user can keep them out of a test set. ``document_form`` names what a
filing calls itself in its own title ("certificate of designation"), which is finer than the
subclass and can disagree with it.
"""
from __future__ import annotations

import itertools
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np

from .core import gt

Row = Mapping[str, Any]

# --- near duplicates ----------------------------------------------------------------------------

SHINGLE_WORDS = 5
_WORD = re.compile(r"[a-z0-9]+")
_MAIL_LINE = r"%s:.*(?:\n[ \t]+.*)*(?:\n|\Z)"
#: The mail header block at the top of an email, with its folded lines. Two unrelated short mails
#: between the same people share most of it, so it does not count. Nor does a ``Subject:`` line
#: right below it: 239 emails already opened with theirs when the header was restored above it.
_MAIL_HEADER = re.compile(
    rf"\A(?:{_MAIL_LINE % '(?:Date|From|To|Cc|Bcc|Subject|X-From|X-To|X-cc|X-bcc)'})+(?:\n*{_MAIL_LINE % 'Subject'})?",
    re.IGNORECASE)


def body(row: Row) -> str:
    """The document text without the mail header block of an email."""
    text = str(row["doc_text"])
    return _MAIL_HEADER.sub("", text) if row["expected"] == "correspondence" else text


def _shingles(texts: Iterable[str]) -> list[np.ndarray]:
    """Per text, the sorted ids of its distinct runs of five words.

    Ids are dense ranks built by joining a run with its next word, not hashes, so two different
    runs never share an id. A text of fewer than five words has no run.
    """
    vocab: dict[str, int] = {}
    words = [np.fromiter((vocab.setdefault(w, len(vocab)) for w in _WORD.findall(t.lower())), np.int64)
             for t in texts]
    bounds = np.cumsum([0, *map(len, words)])
    flat = np.concatenate([*words, np.zeros(0, np.int64)])
    ids = flat
    for _ in range(SHINGLE_WORDS - 1):  # runs of n words -> runs of n + 1
        n = len(flat) - len(ids) + 1
        ids = np.unique(ids[:-1] * (len(vocab) + 1) + flat[n:], return_inverse=True)[1].reshape(-1)
    return [np.unique(ids[a:max(a, b - SHINGLE_WORDS + 1)]) for a, b in itertools.pairwise(bounds)]


def near_dup_pairs(rows: Sequence[Row], threshold: float = 0.8) -> list[tuple[int, int, float]]:
    """Every pair of row positions whose shingle sets have Jaccard >= ``threshold``, exactly.

    Two sets that similar must share a shingle among the rarest ``n - ceil(threshold * n) + 1`` of
    each, so only documents that do are compared.
    """
    sets = _shingles(body(r) for r in rows)
    freq = np.bincount(np.concatenate([*sets, np.zeros(0, np.int64)]))
    by_shingle: dict[int, list[int]] = {}
    out = []
    for i, s in enumerate(sets):
        if not len(s):
            continue
        n = len(s)
        rare = s[np.lexsort((s, freq[s]))][:n - int(np.ceil(threshold * n - 1e-9)) + 1]
        rare = rare[freq[rare] > 1]
        for j in sorted({j for x in rare.tolist() for j in by_shingle.get(x, ())}):
            m = len(sets[j])
            if min(n, m) < threshold * max(n, m) - 1e-9:
                continue
            shared = len(np.intersect1d(s, sets[j], assume_unique=True))
            jaccard = shared / (n + m - shared)
            if jaccard >= threshold:
                out.append((j, i, jaccard))
        for x in rare.tolist():
            by_shingle.setdefault(x, []).append(i)
    return out


def near_dup_groups(rows: Sequence[Row], threshold: float = 0.8) -> dict[str, str]:
    """``{document_id: group id}`` for every document with a near-copy; the others are not listed.

    A group is a chain: A and C are together when both are near B, even if A and C are not near
    each other. The id is ``NDG-`` plus the hash part of the group's smallest document id, so it
    does not depend on row order.
    """
    ids = [str(r["document_id"]) for r in rows]
    root = {i: i for i in ids}

    def find(x: str) -> str:
        while root[x] != x:
            root[x] = root[root[x]]
            x = root[x]
        return x

    paired = set()
    for i, j, _ in near_dup_pairs(rows, threshold):
        a, b = sorted((find(ids[i]), find(ids[j])))
        root[b] = a
        paired |= {ids[i], ids[j]}
    return {i: "NDG-" + find(i).removeprefix("DOC-") for i in sorted(paired)}


# --- document form ------------------------------------------------------------------------------

_LINK = re.compile(r"!?\[[^\]\n]*\]\([^)\s]*\)?")
_STAMP = re.compile(r"\bE ?XHIBIT\s+\(?\d[\w.()]*", re.IGNORECASE)
#: "I NDENTURE", "F IRST A MENDMENT": small capitals that text extraction split. A plain "A" is a word.
_SPLIT_CAP = re.compile(r"\b([B-Z]) (?=[A-Z]{3,}\b)|\b(A) (?=MENDMENT\b)")
#: Where a title can start, counted from the exhibit stamp. A cover seal or parties can come first.
TITLE_WINDOW = 700
#: Where the title is over: what follows talks about documents instead of naming this one. A state's
#: cover page for "all documents on file" names several, so it gives no form.
_PROSE = re.compile(r"\bdear [a-z]|reference is made|we refer to|certif(?:y|ies) (?:that|as follows)|documents on file")

_CHARTER = (r"(?:(?:certificate|articles) of (?:incorporation|formation|organization|association|limited partnership)"
            r"|memorandum and articles of association)")
_NAME = r"(?:[\w-]+ ){0,6}"

#: (form, pattern) per class, matched on lower-cased text. The match that starts first wins, and at
#: one start the first listed. An empty form marks a title of some other kind: it wins like any
#: other, so a form the opening only mentions after its own title is not taken for the title.
_FORMS: dict[str, tuple[tuple[str, str], ...]] = {
    "corporate_record": (
        ("certificate_of_designation_amendment",
         (rf"certificate of amendment (?:to|of) (?:the )?{_NAME}certificate of designations?"
         rf"|amendment (?:no\.? ?\d+ )?to (?:the )?{_NAME}certificate of designations?"
         r"|amended certification of stock designation")),
        ("certificate_of_designation", r"certificate of designations?"),
        ("certificate_of_correction", r"(?:certificate|articles) of correction"),
        ("restated_charter",
         (rf"(?:restated(?: and amended)?|composite) {_CHARTER}|articles of (?:amendment and )?restatement"
         rf"|statement to amend and restate (?:the )?{_CHARTER}|restated certificate of [\"“]"
         rf"|certificate of amendment adopting (?:the )?amended and restated {_CHARTER}")),
        ("bylaws_amendment", rf"(?:certificate of )?amendments? (?:no\.? ?\d+ )?(?:to|of) (?:the )?{_NAME}by-? ?laws"),
        ("charter_amendment", (rf"(?:certificate|articles) of amendments?\b"
                              rf"|amendment (?:no\.? ?\d+ )?(?:to|of) (?:the )?{_NAME}{_CHARTER}")),
        ("charter", _CHARTER),
        ("bylaws", r"by-? ?laws"),
        ("supplemental_indenture", r"supplemental (?:warrant )?indenture|series supplement"),
        ("indenture", r"indenture(?! trustee)"),
        ("registration_rights_joinder", r"joinder agreement(?=.{0,300}registration rights)"),
        ("registration_rights_amendment",
         (rf"amendment (?:no\.? ?\d+ )?to (?:the )?{_NAME}registration (?:and [\w-]+ )?rights"
         r"|amendment(?: and waiver)? ?,(?=.{0,200}registration rights agreement)")),
        ("registration_rights_agreement", r"registration (?:and [\w-]+ )?rights agreement"),
        ("subscription_agreement", r"subscription agreement"),
        ("purchase_option", r"purchase option"),
        ("specimen_certificate", r"specimen|units consisting of"),
        ("warrant", r"warrant(?! (?:agent|trustee|indenture))"),
        ("power_of_attorney", r"powers? of attorney"),
        ("subsidiary_list", r"subsidiar(?:y|ies)"),
        ("board_minutes", r"minutes of the"),
        ("board_resolution", r"corporate resolution|resolutions? (?:of|adopted by) the board"),
    ),
    # Only forms the contract families do not separate. An amendment has the form of what it amends.
    "contract": (
        ("joint_filing_agreement", r"joint filing (?:agreement|statement)"),
        ("employment_letter", r"confirmatory employment letter"),
        ("employment_agreement", r"employment agreement"),
        ("separation_agreement", r"separation agreement"),
        ("consulting_agreement", r"consulting (?:and (?:[\w-]+ ){1,3})?agreement"),
        ("cooperation_agreement", r"cooperation agreement"),
        ("note_purchase_agreement", r"note purchase (?:and [\w-]+ )?agreement"),
        ("asset_purchase_agreement", r"asset purchase agreement"),
        ("equity_purchase_agreement", r"(?:stock|securities|equity) purchase agreement"),
        ("investment_agreement", r"investment agreement"),
        ("funding_contract", r"material agreement (?=.{0,80}contract for funds)|contract for funds"),
        ("option_agreement", r"option agreement"),
        ("", r"\b(?!this |the |an? |such |letter |said )[\w&-]+ agreement\b"),
    ),
    "merger_agreement": (
        ("merger_agreement", r"agreement and plan of merger|plan and agreement of merger"),
        ("reorganization_agreement", r"agreement and plan of reorganization"),
        ("transaction_agreement", r"transaction agreement"),
    ),
}
#: An amendment that carries the whole restated charter as its exhibit: a heading right below
#: "Exhibit A". The charter an amendment merely amends stands in the amendment's own title.
_ATTACHED_CHARTER = re.compile(rf"(?im)^\s*exhibit [a-z0-9]+\s*\n\s*(?:\w+ ){{0,3}}restated {_CHARTER}\s*$")
_FORM_RE = {cls: tuple((form, re.compile(p)) for form, p in rules) for cls, rules in _FORMS.items()}


def opening(text: str) -> str:
    """The start of a document from its exhibit stamp on, without markup, on one line.

    What stands before the stamp is the filing agent's description of the file, which can name
    another document than the one attached.
    """
    head = _LINK.sub(" ", text[:8000])
    head = re.sub(r"<[^>\n]{1,40}>|[*_#|=]+", " ", head)
    head = _SPLIT_CAP.sub(r"\1\2", re.sub(r"\s+", " ", head)).strip()
    stamp = _STAMP.search(head[:500])
    return head[stamp.end():].strip() if stamp else head


def _is_title(words: str) -> bool:
    """Printed as a title: three in four long words are capitalized (one may be garbled)."""
    long = re.findall(r"[A-Za-z]{4,}", words)
    return sum(w[0].isupper() or sum(c.isupper() for c in w) > 1 for w in long) >= 0.75 * len(long)


def document_form(row: Row) -> str:
    """What the document's own title calls it, or ``""`` when no rule matches.

    The class picks the rules; within it only the text counts, never the subclass. Emails and claims
    have no form: their layout already is their subclass. Articles of Amendment that attach the
    restated charter are a ``restated_charter``.
    """
    rules = _FORM_RE.get(str(row["expected"]))
    if rules is None:
        return ""
    title = opening(str(row["doc_text"]))[:TITLE_WINDOW]
    low = _PROSE.split(title.lower(), maxsplit=1)[0]
    best: tuple[int, int, str] | None = None
    for rank, (form, pattern) in enumerate(rules):
        m = next((m for m in pattern.finditer(low) if _is_title(title[m.start():m.end()])), None)
        if m and (best is None or (m.start(), rank) < best[:2]):
            best = (m.start(), rank, form)
    form = best[2] if best else ""
    if form == "charter_amendment" and _ATTACHED_CHARTER.search(re.sub(r"[*_#]+", "", str(row["doc_text"]))):
        return "restated_charter"
    return form


# --- the config ---------------------------------------------------------------------------------

#: Licence of each source, as the card's sources table states it. The value in ``metadata`` is not
#: used: it is blank for CMS and calls company-written SEC filings public domain.
LICENSES = {
    "theatticusproject/cuad": "cc-by-4.0",
    "maud": "cc-by-4.0",
    "sec_edgar": "sec-public-filing",
    "Lucius-Morningstar/enron-correspondence-dedup": "research-use",
    "cms_desynpuf": "us-public-domain",
    "gratex/GNOTHEIA-synthetic-insurance-dataset": "apache-2.0",
    "bdr-ai-org/insurance-motor-claims-decision-v1": "mit",
    "feihuangfh/INSURBIAS": "cc-by-4.0",
}


def document_records(rows: Sequence[Row], groups: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """One ``documents`` record per row, in row order. ``groups`` defaults to :func:`near_dup_groups`.

    ``near_dup_across_splits`` marks a group with rows in both train and test, the ones to leave
    out of a test score. ``chars_div_4`` is the published ``token_estimate``: characters divided by
    four, not a tokenizer's count.
    """
    groups = near_dup_groups(rows) if groups is None else groups
    splits: dict[str, set[str]] = {}
    for r in rows:
        if g := groups.get(str(r["document_id"])):
            splits.setdefault(g, set()).add(str(r["split"]))
    out = []
    for r in rows:
        group = groups.get(str(r["document_id"]), "")
        out.append({
            "document_id": r["document_id"], "filename": r["filename"], "split": r["split"],
            "expected": r["expected"], "expected_subclass": r["expected_subclass"],
            "document_form": document_form(r),
            "source_corpus": r["source_corpus"], "source_document_id": r["source_document_id"],
            "source_revision": r["source_revision"], "license": LICENSES[str(r["source_corpus"])],
            "matter_id": r["matter_id"], "near_dup_group": group,
            "near_dup_across_splits": len(splits.get(group, ())) > 1,
            "chars": len(r["doc_text"]), "body_chars": len(body(r)),
            "chars_div_4": int(gt(r)["token_estimate"]),
        })
    return out
