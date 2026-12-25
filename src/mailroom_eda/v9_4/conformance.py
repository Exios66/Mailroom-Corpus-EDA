"""Check every published label against the written definition of its field, class and subclass.

The definitions are llm-dojo-scoring's: ``sorter_guide.py`` says what each subclass means,
``corpus.py`` and ``intents.py`` close the vocabularies, and this repository's field registry
(``labeling/fields.yaml``) gives each field its type. A finished release gives no problem. The raw
dedup stage gives the known ones, which is how the rules are shown to fire
(``tests/test_v9_4_conformance.py``).

The checker reads only what a row holds, so it finds a label that contradicts its document or its
own definition. Whether an email really is a ``memo`` takes a reader: that is the proposals sheet.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from functools import cache
from typing import Any

from ..corporate_presence import _PHRASE as RECORD_PHRASES
from ..corporate_presence import SUBCLASS_INTENTS, SUBCLASS_RECORD_TYPES
from ..gt_presence import ALL_GT_FIELDS, FIELD_KEYS_BY_CLASS
from ..intent_backfill import CANONICAL_INTENTS
from ..labeling.gold_fixes import CMS_SUBCLASSES, INSURER_LINES, PAID_LINE, PAID_ONLY_SUBCLASSES, printed_line
from ..labeling.registry import class_fields, dojo_snapshot, vocabulary
from ..v9_build import EXPECTED_SUBCLASS_BY_CLASS
from .core import ABSENT, CODES, NOT_APPLICABLE, PENDING, POPULATED, Row, as_cell, gt, is_blank, presence

#: The llm-dojo-scoring commit the constants below were copied from; the parity test re-reads them.
DOJO_COMMIT = "7d69bbda9d1f2bfee1e3d78b5bca0a97dcb8df1e"

#: ``corpus.py``: the closed lists that are not in ``dojo_schemas.json``.
CORRESPONDENCE_TOPICS = (
    "announcements", "energy_market", "finance_earnings", "general_business", "hr_personnel", "it_systems",
    "legal_contracts", "marketing_clients", "regulatory", "scheduling", "travel_logistics")
CORRESPONDENCE_SENTIMENT_LABELS = ("negative", "neutral", "positive")
INSURANCE_PRODUCT_LINES = ("auto", "property", "liability", "health", "life", "workers_comp", "other")
COVERAGE_DETERMINATIONS = ("approved", "denied", "partial", "pending")
#: ``intents.py``. Contracts have no intent field.
INTENT_LABELS: dict[str, tuple[str, ...]] = {
    "correspondence": CANONICAL_INTENTS,
    "corporate_record": tuple(dict.fromkeys(SUBCLASS_INTENTS.values())),
    "insurance_claim": ("claim_filing", "coverage_determination", "loss_report", "claim_data_record", "other"),
    "merger_agreement": tuple(vocabulary("merger_intent")),
}

#: Labels v9.4 publishes for a class whose v10 field registry does not list them.
EXTRA_FIELDS: dict[str, dict[str, dict[str, str]]] = {"merger_agreement": {"agreement_date": {"type": "date"}}}

#: ``sorter_guide.py`` ``SORTER_SUBCLASS_INSTRUCTIONS``: what decides the subclass of each class.
SUBCLASS_RULES = {
    "contract": (
        "the agreement family; a title naming one family decides it; hybrids take the family "
        "the operating obligations mostly concern; copy the key into contract_subtype; other "
        "only when no family fits"),
    "merger_agreement": (
        "what each share of the target's COMMON stock converts into, from the conversion / "
        "Effect on Capital Stock section (not the table of contents); options, appraisal, "
        "financing and escrow do not change it"),
    "corporate_record": "the record the document's own title names; an exhibit stamp never decides",
    "correspondence": (
        "the FIRST of these forms whose marker appears anywhere in the text, forwards and "
        "quoted mail included, in this order; email only when none appears"),
    "insurance_claim": (
        "CMS / DE-SynPUF tables by the Medicare notice they render; other claim paperwork "
        "by line of insurance"),
}

#: ``sorter_guide.py`` ``SORTER_SUBCLASS_GUIDE``: the meaning of each subclass key.
SUBCLASS_GUIDE: dict[str, dict[str, str]] = {
    "contract": {
        "affiliate": "affiliate or referral programme",
        "agency": "agency or sales agency",
        "collaboration": "collaboration or cooperation agreement, incl. shareholder standstill settlements",
        "co_branding": "co-branding",
        "consulting": "consulting, employment agreement, executive offer or employment letter, and their termination",
        "development": "development work, milestones, steering committee",
        "distributor": "distribution",
        "endorsement": "endorsement, incl. insurance or annuity endorsement riders",
        "franchise": "franchise",
        "hosting": "hosting, platform or SaaS provision",
        "ip": "IP assignment, transfer or separation",
        "joint_venture": "joint venture; Rule 13d-1(k) Joint Filing Agreement",
        "license": "licence of IP, software, content or technology",
        "maintenance": "maintenance or support; licence plus support; capital or net-worth maintenance",
        "manufacturing": "manufacturing",
        "marketing": "marketing or remarketing",
        "non_compete_no_solicit": "stand-alone non-compete or non-solicit",
        "outsourcing": "outsourcing",
        "promotion": "promotion",
        "reseller": "reseller",
        "service": "services, master services, statement of work",
        "sponsorship": "sponsorship",
        "strategic_alliance": "strategic alliance",
        "supply": "supply or purchase, incl. asset purchase and note purchase agreements and their extensions",
        "transportation": "transportation, shipping or logistics",
        "other": "no family fits",
    },
    "merger_agreement": {
        "all_cash": "cash only, incl. a cash tender offer then merger",
        "all_stock": "acquirer shares only; cash in lieu of fractional shares is still all_stock",
        "mixed_cash_stock": "a fixed mix of cash and stock for every share",
        "mixed_cash_stock_election": "holders elect cash or stock, usually prorated",
        "other": "cash or stock plus a CVR, units, partnership interests or other consideration",
    },
    "corporate_record": {
        "articles_of_incorporation": (
            "certificate or articles of incorporation, restated charter, certificate of formation, "
            "articles of organization (the charter itself, even with its amendments appended)"),
        "bylaws": (
            "bylaws, amended and restated bylaws, or an amendment to the bylaws, "
            "even one the board adopted (never board_resolution)"),
        "charter_amendment": (
            "Certificate or Articles of Amendment of a charter, Certificate of Correction "
            "(the amending certificate, not the restated charter)"),
        "board_resolution": "board or stockholder resolution or written consent",
        "officer_certificate": (
            "officer's or secretary's certificate; Certificate of Designation(s) of preferred stock "
            "and its amendments (never rights_instrument)"),
        "powers_of_attorney": "power of attorney",
        "subsidiary_list": "list or table of subsidiaries",
        "indenture": "indenture or supplemental indenture",
        "rights_instrument": (
            "registration, investor, stockholder or preemptive rights agreement, subscription "
            "agreement, warrant, unit purchase option, specimen stock certificate"),
        "other": "none fits",
    },
    "correspondence": {
        "attorney_demand": "a demand made by or for an attorney or law firm (Esq., Law Offices, counsel for)",
        "letter": 'a letter: a salutation ("Dear ...") with a formal closing (Sincerely, Very truly yours, Regards)',
        "press_release": (
            "contains or discusses a press or news release (For Immediate Release, PR Newswire, Business Wire)"),
        "memo": "a memorandum (TO / FROM / DATE / RE lines in the body, or named memo or memorandum)",
        "demand": (
            "contains or discusses a demand (demand letter, demand for payment, past due, final notice, "
            "arbitration demand)"),
        "notice": "contains or discusses a notice (Notice of ..., Notice No., give notice, please be notified)",
        "meeting_request": "invites or asks someone to meet or confer (meeting, call, appointment, event invitation)",
        "email": "an ordinary message with none of the markers above",
    },
    "insurance_claim": {
        "carrier": (
            "CMS carrier table: MEDICARE SUMMARY NOTICE -- PHYSICIAN/SUPPLIER CLAIM (Part B), professional claims"),
        "outpatient": "CMS outpatient table: MEDICARE SUMMARY NOTICE -- OUTPATIENT SERVICES (hospital outpatient)",
        "inpatient": "CMS inpatient table: inpatient admission, discharge, DRG",
        "pde": "CMS Part D prescription drug events",
        "auto": "auto or motor-vehicle claim",
        "property": "property, homeowner, household or building claim",
        "liability": "general, professional or product liability claim",
        "health": "health or medical claim paperwork that is not a CMS table",
        "life": "life insurance or death-benefit claim",
        "workers_comp": "workers' compensation claim",
        "other": "claim paperwork of another line, or no line stated",
    },
}


@dataclass(frozen=True)
class Contradiction:
    """Two passages of llm-dojo-scoring that give one document two labels. Quotes are verbatim."""

    question: str
    followed: str  # the label v9.4 publishes: what sorter_guide.py says
    guide_quote: str
    other_file: str
    other_quotes: tuple[str, ...]


#: Open questions for the owner of llm-dojo-scoring. This release follows ``sorter_guide.py``, as
#: today's labels and llm-mailroom's sorter prompt do.
KNOWN_CONTRADICTIONS = (
    Contradiction(
        question="subclass of a restated charter",
        followed="articles_of_incorporation",
        guide_quote="(the amending certificate, not the restated charter)",
        other_file="corporate_record_schema.py",
        other_quotes=("Certificate of Amendment / Restated Charter",
                      "Filing that amends or restates an existing charter."),
    ),
    Contradiction(
        question="subclass of a certificate of designation of preferred stock",
        followed="officer_certificate",
        guide_quote="Certificate of Designation(s) of preferred stock and its amendments (never rights_instrument)",
        other_file="corporate_record_schema.py",
        other_quotes=("Rights / Warrant / Preferred / Specimen-Stock Instrument",
                      "preferred designations, registration rights, specimen certificates"),
    ),
    Contradiction(
        question="intent of a certificate of designation of preferred stock",
        followed="governance_rules",  # the intent corporate_record_schema.py pins to officer_certificate
        guide_quote="Certificate of Designation(s) of preferred stock and its amendments (never rights_instrument)",
        other_file="intents.py",
        other_quotes=("investor_rights = stockholder rights, warrants, preferred certificates, specimen stock.",),
    ),
    Contradiction(
        question="record_type of a certificate of designation of preferred stock",
        followed="other",  # the record_type corporate_record_schema.py maps officer_certificate to
        guide_quote="Certificate of Designation(s) of preferred stock and its amendments (never rights_instrument)",
        other_file="corporate_record_schema.py",
        other_quotes=("preferred designations, registration rights, specimen certificates",
                      "Kind of instrument: warrant / rights plan / preferred stock"),
    ),
)


@dataclass(frozen=True)
class Problem:
    """One label that does not fit its definition."""

    document_id: str
    field: str
    rule: str
    detail: str


@cache
def _subclass_names() -> dict[str, dict[str, str]]:
    """Class -> published subclass name -> guide key (CUAD folder names map to family keys)."""
    names = {cls: {s: s for s in subs} for cls, subs in EXPECTED_SUBCLASS_BY_CLASS.items()}
    names["contract"] = {s: f["key"] for f in dojo_snapshot()["cuad_families"] for s in f["surfaces"]}
    names["contract"]["other"] = "other"  # the guide defines it; v9.3.1 has no such row
    return names


def definitions() -> dict[str, Any]:
    """Per class, the deciding rule and the meaning of every subclass a row may carry."""
    return {"dojo_commit": DOJO_COMMIT, "classes": {
        cls: {"rule": SUBCLASS_RULES[cls], "subclasses": {s: SUBCLASS_GUIDE[cls][k] for s, k in names.items()}}
        for cls, names in _subclass_names().items()}}


# ---------------------------------------------------------------------------
# text helpers
# ---------------------------------------------------------------------------

_QUOTES = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "`": "'"})
_MARKS = re.compile(r"[*_#\\]")
_WORD = re.compile(r"\d[\d,]*(?:\.\d+)?(?![a-z0-9])|[a-z0-9]+")
_AMOUNT = r"\$\s?([\d,]*\d(?:\.\d+)?)"
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}")
_MONEY = re.compile(r"\d+\.\d{2}")


def _unmarked(text: str) -> str:
    """Text without markdown marks and with straight quotes."""
    return _MARKS.sub("", text.translate(_QUOTES))


def _fold(text: str) -> str:
    """Text as a reader compares it: no markdown marks, straight quotes, one space, no case."""
    return re.sub(r"\s+", " ", _unmarked(text)).strip().casefold()


def _printed(term: str, folded: str) -> bool:
    """Whether the folded text holds the term as whole words: "Household" does not print "House"."""
    return re.search(rf"(?<!\w){re.escape(_fold(term))}(?!\w)", folded) is not None


def _words(text: str) -> list[str]:
    """Words and numbers; ``$1,024.00``, ``1024.00`` and ``1024`` are one number."""
    return [re.sub(r"\.0+$", "", w.replace(",", "")) for w in _WORD.findall(_fold(text))]


def _name_printed(name: str, text: str) -> bool:
    """Whether ``text`` prints ``name`` with these letters, this case and this punctuation.

    The definition is "legal name as printed", and people signed corrections that change only a
    comma or only the case, so both count. Spacing, quote style and markdown marks do not: text
    extraction prints "Walker& Dunlop,Inc." and "N ANO S TRING T ECHNOLOGIES, I NC.". A name that
    ends in "Inc" is not printed where the document always writes "Inc.".
    """
    words = _unmarked(name).split()
    if not words:
        return False
    abbreviated = words[-1].casefold() in ("inc", "corp", "co", "ltd")
    end = r"(?!\w|\.)" if abbreviated else r"(?!\w)" if words[-1][-1].isalnum() else ""
    letters = r"\s*".join(map(re.escape, "".join(words)))
    return re.search(rf"(?<!\w){letters}{end}", _unmarked(text)) is not None


def _letters_printed(term: str, text: str) -> bool:
    """Whether ``text`` prints the letters of ``term`` as whole words, whatever stands between them.

    The end of a sentence or a heading may stand between two of them only where ``term`` has it too.
    """
    gap = r"(?:(?![.;:!?]\s)[\W_])*"
    letters = "".join(
        ("" if i == 0 else r"[\W_]*" if re.search(r"[.;:!?]\s", between) else gap) + c
        for i, (between, c) in enumerate(re.findall(r"([\W_]*)([^\W_])", term)))
    return bool(letters) and re.search(rf"(?i)(?<![^\W_]){letters}(?![^\W_])", text) is not None


def _amounts(pattern: str, text: str) -> set[float]:
    """The dollar amounts ``pattern`` captures in ``text``."""
    return {float(m.group(1).replace(",", "")) for m in re.finditer(pattern, text)}


def _items(value: str) -> list[str] | None:
    """The strings of a JSON list cell, or ``None`` when it is not a list of non-blank strings."""
    try:
        got = json.loads(value)
    except ValueError:
        return None
    return got if isinstance(got, list) and all(isinstance(x, str) and x.strip() for x in got) else None


Found = Iterator[tuple[str, str, str]]  # (field, rule, detail)


# ---------------------------------------------------------------------------
# every class: codes, types, vocabularies
# ---------------------------------------------------------------------------

def _codes(row: Row, cls: str, fields: Mapping[str, Any]) -> Found:
    """A value and its presence code agree, and only the class's own fields are labeled."""
    g, codes = gt(row), presence(row)
    # FIELD_KEYS_BY_CLASS lists the keys of every corporate subclass; ``fields`` only this one's.
    own = set(fields) | (set() if cls == "corporate_record" else set(FIELD_KEYS_BY_CLASS[cls]))
    for name, code in codes.items():
        blank = is_blank(g.get(name))
        if code not in CODES:
            yield name, "unknown_code", str(code)
        elif code == POPULATED and blank:
            yield name, "code_disagrees", "populated but blank"
        elif code in (ABSENT, NOT_APPLICABLE) and not blank:
            yield name, "code_disagrees", f"{code} but holds {as_cell(g[name])[:60]!r}"
        if code in CODES and code != NOT_APPLICABLE and name not in own:
            yield name, "foreign_field", f"{code}, but {cls}/{row['expected_subclass']} has no such field"
    for name in sorted((own | set(ALL_GT_FIELDS)) - set(codes)):
        if not is_blank(g.get(name)):
            yield name, "code_missing", "a value without a presence code"


def _types(row: Row, cls: str, fields: Mapping[str, Any]) -> Found:
    """Each cell is a string of its field's type; a closed field holds a word of its list."""
    closed = {"claim_type": INSURANCE_PRODUCT_LINES, "coverage_determination": COVERAGE_DETERMINATIONS,
              "content_topic": CORRESPONDENCE_TOPICS, "sentiment_label": CORRESPONDENCE_SENTIMENT_LABELS,
              "intent": INTENT_LABELS.get(cls)}
    for name in sorted(set(fields) | set(ALL_GT_FIELDS)):
        value = gt(row).get(name, "")
        if not isinstance(value, str):
            yield name, "not_a_string", type(value).__name__
        if is_blank(value):
            continue
        cell, spec = as_cell(value), fields.get(name, {})
        type_ = spec.get("type", "")
        vocab = tuple(vocabulary(spec["vocabulary"])) if spec.get("vocabulary") else closed.get(name)
        if type_ == "date":
            try:
                ok = _ISO.fullmatch(cell) and date.fromisoformat(cell)
            except ValueError:
                ok = False
            if not ok:
                yield name, "date_format", cell
        elif type_ == "money" and not _MONEY.fullmatch(cell):
            yield name, "money_format", cell
        elif type_.startswith("entity_list"):
            items = _items(cell)
            if items is None:
                yield name, "not_a_list", cell[:80]
            elif vocab:
                part = 0 if spec.get("vocabulary_part") == "head" else -1
                yield from ((name, "outside_vocabulary", x[:80]) for x in items if x.split(": ")[part] not in vocab)
        elif vocab is not None and cell not in vocab:
            yield name, "outside_vocabulary", cell[:80]
        elif name.endswith("_clause_labels") and not isinstance(_json(cell), dict):
            yield name, "not_a_map", cell[:80]


def _json(cell: str) -> Any:
    try:
        return json.loads(cell)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# sentences
# ---------------------------------------------------------------------------

#: The v9.3 labeler cut a subject at 240 characters and closed it with a period.
SUBJECT_CAP = 240
_FRAME = re.compile(r"(?i)^\s*(?:Correspondence concerning\b|\w+ agreement \(SEC EDGAR)|\(SEC EDGAR exhibit")
_HOLE = re.compile(r"\b(?:on|for|of|to|from|by|with|in)(?: {2,}| [,.;]| None\b)|\bNone\b(?! of\b)|\bN/A\b|\{\w*\}")


def _sentences(row: Row) -> Found:
    """A subject is a finished sentence about the document, not a filled-in form."""
    text = str(row["doc_text"])
    for name in ("subject_matter", "damages_description"):
        value = as_cell(gt(row).get(name)).strip()
        if not value:
            continue
        if hole := _HOLE.search(value):
            yield name, "empty_slot", value[max(0, hole.start() - 30):hole.end() + 20]
        if name != "subject_matter":
            continue
        if _FRAME.search(value):
            yield name, "template_frame", value[:80]
        if not re.search(r"[.!?][\"')\]]*$", value) or (len(value) == SUBJECT_CAP + 1 and _cut(value, text)):
            yield name, "unfinished", value[-60:]


def _cut(subject: str, text: str) -> bool:
    """Whether a subject of the capped length stops inside a word or a name.

    The cap can also fall on the true end, so the document decides: it prints "determination" but
    no "determinatio", and "Business" only as part of "Business Combination".
    """
    last = re.escape(re.findall(r"\w+", subject)[-1])
    after = re.findall(rf"\b{last}\b(\s+[A-Z])?", text)
    return all(after) if after else bool(re.search(rf"(?i)\b{last}\w", text))


# ---------------------------------------------------------------------------
# one class each
# ---------------------------------------------------------------------------

def _corporate(row: Row) -> Found:
    """``record_type`` and ``intent`` follow the subclass; the entity and the keywords are printed.

    A subject or keyword list built from the record phrase and the entity ("Charter amendment of
    Acme Inc.") only repeats two other labels, so it is not a label.
    """
    g, sub, codes, text = gt(row), str(row["expected_subclass"]), presence(row), str(row["doc_text"])
    if sub not in RECORD_PHRASES:
        return  # reported as an unknown subclass
    for name, want in (("record_type", SUBCLASS_RECORD_TYPES[sub]), ("intent", SUBCLASS_INTENTS[sub])):
        if (got := as_cell(g.get(name))) != want:
            yield name, "not_the_subclass_value", f"{got!r}, but {sub} pins {want!r}"
    entity = as_cell(g.get("entity_name")).strip()
    if entity and not _name_printed(entity, text):
        yield "entity_name", "not_printed", entity
    words = _items(as_cell(g.get("keywords"))) or []
    if codes.get("subject_matter") == POPULATED:
        subject, phrases = as_cell(g.get("subject_matter")).strip(), RECORD_PHRASES.values()
        names = ["", *(f" of {name}" for name in (entity, *words[-1:]) if name)]
        if subject.rstrip(".") in {(p + name).rstrip(".") for p in phrases for name in names}:
            yield "subject_matter", "template_label", subject
    if codes.get("keywords") == POPULATED:
        if words and len(words) <= 2 and words[0] in RECORD_PHRASES.values():
            yield "keywords", "template_label", str(words)
        else:
            yield from (("keywords", "not_printed", k) for k in words if not _letters_printed(k, text))


def _merger(row: Row) -> Found:
    got = as_cell(gt(row).get("merger_consideration"))
    if got and got != row["expected_subclass"]:
        yield "merger_consideration", "not_the_subclass_value", f"{got!r}, subclass {row['expected_subclass']!r}"


#: Words a keyword may add to what a Medicare statement prints: they name or join printed values.
_GLUE = frozenset({
    "and", "claim", "code", "codes", "coinsurance", "condition", "conditions", "covered", "date", "dates",
    "diagnosis", "etc", "for", "insurance", "of", "payment", "procedure", "quantity", "the", "to", "with", "zero"})


#: Where the claim texts say which providers, codes and conditions a Medicare claim has.
_NPI_LINE = re.compile(r"(?m)^[^\n:]*\bNPIs?:(.*)$")
_CODE_LINE = re.compile(
    r"(?m)^[ \t]*(?:Reported|Principal & secondary|Diagnoses \(ICD-9\)|Services \(HCPCS\)):(.*)$")
_CODE = re.compile(r"\b\w*\d\w*\b")
_NOT_A_CODE = re.compile(rf"{_ISO.pattern}|MS-DRG \w+|ICD-9")
_CONDITION_LINE = "Flagged chronic cond."
_NARRATIVE_MARK = "CLAIM NARRATIVE (source text)"


def _medicare_lists(cell: Mapping[str, str], codes: Mapping[str, str], text: str) -> Found:
    """The lists of a Medicare claim are whole, and a flagged condition is not called a diagnosis.

    The providers belong in ``supporting_documents``, and the codes of the diagnosis and HCPCS lines
    in ``damages_description``. A carrier notice itemizes its services instead, and has no such line
    for them. The diagnosis line prints ICD-9 codes only; the condition names are the beneficiary's
    chronic-condition flags, whatever this claim is for.
    """
    npis = [n for line in _NPI_LINE.findall(text) for n in _CODE.findall(line)]
    left_out = [n for n in npis if n not in cell["supporting_documents"]]
    if left_out and codes.get("supporting_documents") != PENDING:
        yield "supporting_documents", "incomplete", f"printed NPIs left out: {left_out}"
    printed = Counter(c for line in _CODE_LINE.findall(text) for c in _CODE.findall(line))
    said = Counter(_CODE.findall(_NOT_A_CODE.sub("", cell["damages_description"])))
    left_out = sorted((printed - said).elements())
    if left_out and codes.get("damages_description") != PENDING:
        yield "damages_description", "incomplete", f"printed codes left out: {left_out}"
    names = [n.strip() for n in re.split(r"[,/]", printed_line(text, _CONDITION_LINE) or "") if n.strip()]
    subject = _fold(cell["subject_matter"])
    if wrong := [n for n in names if re.search(
            rf"diagnos(?:(?!condition)[^.;])*(?<!\w){re.escape(_fold(n))}(?!\w)", subject)]:
        yield "subject_matter", "condition_as_diagnosis", f"only flagged as chronic conditions: {wrong}"


def _insurance(row: Row) -> Found:
    """Each fact is printed on the claim, and each amount is the one it is said to be."""
    g, sub, text = gt(row), str(row["expected_subclass"]), str(row["doc_text"])
    folded = _fold(text)
    cell = {name: as_cell(g.get(name)).strip() for name in FIELD_KEYS_BY_CLASS["insurance_claim"]}

    line = "health" if sub in CMS_SUBCLASSES else sub
    if cell["claim_type"] != line:
        yield "claim_type", "not_the_source_table", f"{cell['claim_type']!r}, but {sub} is a {line} claim"
    if sub in CMS_SUBCLASSES and cell["intent"] != "claim_data_record":
        yield "intent", "not_the_source_table", f"{cell['intent']!r} on a CMS table row"
    if cell["coverage_determination"] != "denied" and not is_blank(cell["denial_reasons"]):
        yield "denial_reasons", "not_denied", f"claim is {cell['coverage_determination']!r}"

    for name in ("claim_number", "policy_number", "insured_party", "adjuster"):
        if cell[name] and not _printed(cell[name], folded):
            yield name, "not_printed", cell[name]
    # Checked on its own line, or in running text where no line names one. "Product: X Property
    # Household Insurance" is not an insurer.
    printed = [p for label in INSURER_LINES if (p := printed_line(text, label))]
    elsewhere = "" if printed else "\n".join(x for x in text.split("\n") if "product" not in x.casefold())
    if cell["insurer"] and cell["insurer"] not in printed and not _name_printed(cell["insurer"], elsewhere):
        yield "insurer", "not_printed", f"{cell['insurer']!r}, insurer lines {printed}"

    # A Medicare notice prints service dates and the paid total, never a filing date or a charge.
    if sub in CMS_SUBCLASSES and cell["date_filed"]:
        yield "date_filed", "not_printed", f"{cell['date_filed']} is a service date"
    if amount := cell["claimed_amount"]:
        if sub in PAID_ONLY_SUBCLASSES:
            yield "claimed_amount", "not_printed", f"{amount} is what Medicare paid"
        elif _MONEY.fullmatch(amount) and float(amount) not in _amounts(_AMOUNT, text):
            yield "claimed_amount", "not_printed", amount

    keywords = _items(cell["keywords"]) or []
    printed_words = set(_words(text)) | _GLUE
    for k in keywords:
        # Property keywords are source terms, so the whole term must stand in the bundle. The other
        # lists join a label to its value ("NDC 00085061304"), so each word must.
        ok = _printed(k, folded) if sub == "property" else set(_words(k)) <= printed_words
        if not ok:
            yield "keywords", "not_printed", k
    for name, values in (("subject_matter", [cell["subject_matter"]]), ("keywords", keywords)):
        for value in values:
            yield from ((name, "wrong_amount", d) for d in _wrong_amounts(value, sub, text))
    if sub in CMS_SUBCLASSES:
        yield from _medicare_lists(cell, presence(row), text)
    if _NARRATIVE_MARK in text and (loss := _fold(cell["damages_description"])):
        told = _fold(text.split(_NARRATIVE_MARK, 1)[1])
        if loss != told and loss in told:
            yield "damages_description", "incomplete", f"{len(loss)} of the narrative's {len(told)} characters"
    if "medicare summary notice" in _fold(cell["subject_matter"]) and "medicare summary notice" not in folded:
        yield "subject_matter", "wrong_notice", "the document is not a Medicare Summary Notice"


_PAID = re.compile(rf"(?i)(?P<total>payment of {_AMOUNT}|^{_AMOUNT} paid$)"
                   rf"|\bpa(?:id|ying)(?: of)? {_AMOUNT}|{_AMOUNT} (?:total )?paid\b")


def _wrong_amounts(value: str, sub: str, text: str) -> list[str]:
    """Phrases that give an amount a role the document does not give it.

    "Payment of $X", and a keyword that is only "$X paid", is the claim total. Any other "paid $X"
    may also be a service line's.
    "Estimated damage of $X" needs a printed estimate: an invoice total is not one.
    """
    out = []
    if sub in CMS_SUBCLASSES:
        total = _amounts(rf"{PAID_LINE}:\s*{_AMOUNT}", text)
        paid = total | _amounts(rf"(?i)paid:?[ \t]*{_AMOUNT}", text)
        for m in _PAID.finditer(value):
            allowed = total if m["total"] else paid
            if not _amounts(_AMOUNT, m.group()) <= allowed:
                out.append(f"{m.group()!r}, printed as paid: {sorted(allowed)}")
    if sub == "property":
        claimed = _amounts(rf"(?i)estimated damage of {_AMOUNT}", value)
        out += [f"estimated damage of ${a:,.2f}, but no estimate prints it"
                for a in claimed - _amounts(rf"(?i)estimat[^\n$]*{_AMOUNT}", text)]
    return out


# ---------------------------------------------------------------------------

_BY_CLASS: dict[str, Callable[[Row], Found]] = {
    "corporate_record": _corporate, "merger_agreement": _merger, "insurance_claim": _insurance}


def _refused(row: Row) -> Found:
    """No cell coded ``populated`` is one the official scorer throws away."""
    from .repairs import refused_fields

    codes = presence(row)
    for name in refused_fields(row):
        if codes.get(name) == POPULATED:
            yield name, "scorer_refuses", as_cell(gt(row).get(name))[:80]


def check_row(row: Row) -> list[Problem]:
    """Every problem of one ``ground_truth`` row (with its ``doc_text``), in field order."""
    doc, cls, sub = str(row["document_id"]), str(row["expected"]), str(row["expected_subclass"])
    names = _subclass_names()
    if cls not in names:
        return [Problem(doc, "expected", "unknown_class", cls)]
    known = sub in names[cls]
    fields = class_fields(cls, sub if known else None) | EXTRA_FIELDS.get(cls, {})
    found = [] if known else [("expected_subclass", "unknown_subclass", sub)]
    for part in (_codes(row, cls, fields), _types(row, cls, fields), _sentences(row), _refused(row)):
        found += part
    if cls in _BY_CLASS:
        found += _BY_CLASS[cls](row)
    return sorted({Problem(doc, *f) for f in found}, key=lambda p: (p.field, p.rule, p.detail))


def check_rows(rows: Iterable[Row]) -> list[Problem]:
    """:func:`check_row` over all rows, by document id. Empty on a finished release."""
    return sorted((p for r in rows for p in check_row(r)), key=lambda p: (p.document_id, p.field, p.rule, p.detail))
