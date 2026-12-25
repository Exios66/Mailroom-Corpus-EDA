"""Label repairs that code can decide from the document alone, with no reader's judgement.

Each rule fixes one systematic fault found by the v9.4 conformance check. A cell that a person
decided, or that a preview proposal set, is never overwritten here (``core.decided``).
"""
from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from ..corporate_presence import (
    _CIK_KEYWORD,
    _ID_KEYWORD,
    _PHRASE,
    _TEMPLATE_MARK,
    CORPORATE_ENTITY_CORE_KEYS,
    SUBCLASS_CORE_APPLICABLE,
    SUBCLASS_INTENTS,
    SUBCLASS_RECORD_TYPES,
)
from ..labeling.gold_fixes import CMS_SUBCLASSES
from .conformance import _letters_printed
from .core import (
    ABSENT,
    NOT_APPLICABLE,
    PENDING,
    POPULATED,
    Edits,
    Row,
    as_cell,
    decided,
    gt,
    is_blank,
    presence,
)

#: v8 stored at most this many characters of a generated ``subject_matter``, then added a period.
SUBJECT_CAP = 240
#: The model behind the ``aeslc_join`` intents: the join only found the raw mail, the label is an
#: LLM's (``intent_backfill``: ``aeslc_join`` records the hydration path, not a mirror-side label).
AESLC_INTENT_MODEL = "deepseek-chat"

INSURBIAS = "feihuangfh/INSURBIAS"
_NARRATIVE_MARK = "CLAIM NARRATIVE (source text)"
#: What an INSURBIAS narrative must say before a document counts as mentioned. "The image" shows
#: the damage; it is not an estimate, and calling the authorities is not a police report.
_DOCUMENT_CUES: dict[str, re.Pattern[str]] = {k: re.compile(v, re.IGNORECASE) for k, v in {
    "damage photos": r"\b(?:the )?(?:images?|photo(?:graph)?s?|pictures?)\b",
    "repair estimate": r"\b(?:repair )?(?:estimates?|quotes?)\b",
    "police report": r"\bpolice report\b",
    "fire report": r"\bfire (?:department |brigade )?report\b",
    "medical records": r"\bmedical (?:records?|reports?)\b",
}.items()}

_MONEY = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")
#: The printed line each kept ``claimed_amount`` comes from. Eight property bundles print no
#: estimate; there the insured asks for the invoice total.
_AMOUNT_LINE = re.compile(
    r"(?m)^[ \t]*(?:Estimated Damage|Claimed amount|Claim amount|Total drug cost|Total incl\. VAT)\s*:\s*\$")


# --- corporate records ------------------------------------------------------------------------

def _corporate_subject(phrase: str, entity: str) -> str:
    text = f"{phrase} of {entity}" if entity else phrase
    return text if text.endswith(".") else text + "."


def _keywords(row: Mapping[str, Any]) -> list[str]:
    raw = gt(row).get("keywords")
    items = json.loads(raw) if isinstance(raw, str) and raw.strip().startswith("[") else raw
    return [str(k) for k in items] if isinstance(items, list) else []


def _is_corporate_template(row: Mapping[str, Any]) -> bool:
    """Whether ``subject_matter`` and ``keywords`` were generated from the subclass and the entity."""
    kws = _keywords(row)
    return bool(kws) and kws[0] in _PHRASE.values() and gt(row).get("subject_matter") == _corporate_subject(
        kws[0], kws[-1] if len(kws) > 1 else "")


def rederive_corporate(edits: Edits, row: Row, *, basis: str, signer: str, reason: str) -> None:
    """Bring the cells that follow from subclass and ``entity_name`` back in line with them.

    ``record_type`` and the core fields' applicability follow the subclass. So does the intent,
    unless a person or a model read the document for it; its source stays ``heuristic``, because
    this is a rule. Generated ``subject_matter`` and ``keywords`` are rebuilt; prose is left alone.
    """
    sub, g = str(row["expected_subclass"]), gt(row)
    if sub not in SUBCLASS_RECORD_TYPES:
        raise ValueError(f"{row['document_id']}: unknown corporate subclass {sub!r}")
    how = {"rule": "rederive_corporate", "reason": reason, "basis": basis, "signer": signer}
    edits.set(row, "record_type", SUBCLASS_RECORD_TYPES[sub], **how)
    if str(g.get("intent_source") or "") in ("", "heuristic"):
        edits.set(row, "intent", SUBCLASS_INTENTS[sub], presence(row).get("intent"), **how)
    for field in CORPORATE_ENTITY_CORE_KEYS:
        code = presence(row).get(field)
        if field in SUBCLASS_CORE_APPLICABLE[sub]:
            if code == NOT_APPLICABLE:
                edits.set(row, field, "", PENDING, **how)
        elif is_blank(g.get(field)) and code != NOT_APPLICABLE:
            edits.set(row, field, "", NOT_APPLICABLE, **how)
    if _is_corporate_template(row):
        entity, phrase, codes = as_cell(g.get("entity_name")).strip(), _PHRASE[sub], presence(row)
        edits.set(row, "subject_matter", _corporate_subject(phrase, entity), codes.get("subject_matter"), **how)
        edits.set(row, "keywords", [phrase, entity] if entity else [phrase], codes.get("keywords"), **how)


def clear_corporate_templates(edits: Edits) -> Counter[str]:
    """Clear every generated ``subject_matter`` and ``keywords`` to ``pending_annotation``. Run after the proposals.

    The template breaks the two definitions the scorer gives the class:

    - ``subject_matter``: "one tight grounded sentence about what this record is about". "Charter
      amendment of X." only repeats the subclass and ``entity_name``.
    - ``keywords``: "copied from the text. Do not invent topics". The subclass phrase is a class
      name, which most of these records never print; a subsidiary list asks for subsidiary names.
    """
    done: Counter[str] = Counter()
    for row in edits.rows:
        if row["expected"] != "corporate_record" or not _is_corporate_template(row):
            continue
        for field, blank in (("subject_matter", ""), ("keywords", "[]")):
            key = (str(row["document_id"]), field)
            # Text rebuilt around a proposed name is still the template: nobody proposed that text.
            if edits.provenance.get(key) == "preview:rederive_corporate" or not decided(edits, *key):
                done[field] += edits.set(row, field, blank, PENDING, rule="corporate_template",
                                         reason="made from the subclass and the entity name, not from the document")
    return +done


# --- printed lines ----------------------------------------------------------------------------

def _find_line(text: str, label: str) -> re.Match[str] | None:
    return re.search(rf"(?m)^[ \t]*{re.escape(label)}[ \t]*:[ \t]*(.*?)[ \t]*$", text)


def _line(text: str, label: str) -> str:
    """The value printed after ``label:`` on its own line, or ``""``."""
    m = _find_line(text, label)
    return m.group(1) if m else ""


def _lines(text: str, *labels: str) -> tuple[list[str], list[tuple[int, int]]]:
    """The values of several lines and their spans. A form without one of them raises."""
    found = [(label, _find_line(text, label)) for label in labels]
    if missing := [label for label, m in found if m is None or not m.group(1)]:
        raise ValueError(f"no {', '.join(missing)} line")
    return [m.group(1) for _, m in found if m], [m.span(1) for _, m in found if m]


# --- insurance claims -------------------------------------------------------------------------


def _printed_amount(text: str, amount: float) -> tuple[str, tuple[int, int]] | None:
    """The amount as printed, to two decimals, and its span. Prefer the line that states the claim."""
    hits = [m for m in _MONEY.finditer(text) if abs(float(m.group(1).replace(",", "")) - amount) <= 0.005 + 1e-9]
    if not hits:
        return None
    labelled = {m.end() - 1 for m in _AMOUNT_LINE.finditer(text)}
    best = next((m for m in hits if m.start() in labelled), hits[0])
    return f"{float(best.group(1).replace(',', '')):.2f}", best.span(1)


def _is_printed(phrase: str, text: str) -> bool:
    """Whether the text holds the phrase as whole words: "Household" does not print "House"."""
    words = r"\s+".join(map(re.escape, phrase.split()))
    return re.search(rf"(?<!\w){words}(?!\w)", text, re.IGNORECASE) is not None


class _Repair:
    """One row under repair: writes unless the cell was signed, proposed or kept, and counts by rule."""

    def __init__(self, edits: Edits, row: Row, done: Counter[str]) -> None:
        self.edits, self.row, self.done = edits, row, done
        self.text, self.g = str(row["doc_text"]), gt(row)

    def set(self, field: str, value: Any, rule: str, reason: str, code: str | None = None,
            spans: Sequence[tuple[int, int]] = ()) -> bool:
        if decided(self.edits, str(self.row["document_id"]), field) or not self.edits.set(
                self.row, field, value, code, rule=rule, reason=reason, spans=spans):
            return False
        self.done[rule] += 1
        return True

    def subject(self) -> str:
        return str(self.g.get("subject_matter") or "")


def _repair_insurbias(r: _Repair) -> None:
    listed = json.loads(r.g.get("supporting_documents") or "[]")
    start = r.text.find(_NARRATIVE_MARK) + len(_NARRATIVE_MARK)
    if start < len(_NARRATIVE_MARK):
        raise ValueError(f"{r.row['document_id']}: no claim narrative")
    found = {d: m for d in listed if (m := _DOCUMENT_CUES[d].search(r.text, start))}
    if len(found) < len(listed):
        r.set("supporting_documents", list(found), "insurbias_documents",
              "the narrative mentions no such document", POPULATED if found else ABSENT,
              [m.span() for m in found.values()])
    told = r.text[start:]
    span = (start + len(told) - len(told.lstrip()), len(r.text.rstrip()))
    r.set("damages_description", " ".join(told.split()), "insurbias_narrative",
          "the label stopped after the first sentence of the narrative", spans=[span])
    (insured, policy, insurer, loss, amount), spans = _lines(
        r.text, "Insured party", "Policy number", "Insurance company", "Date of loss (recorded)", "Claim amount")
    r.set("subject_matter", f"Auto insurance claim narrative by {insured} under policy {policy} with insurer "
          f"{insurer}, for a loss on {loss}, with a claim amount of {amount}.", "insurbias_subject",
          "the label named the insurer as if it were the claimant", spans=spans)


#: The printed first and last day of the service each Medicare notice reports.
_SERVICE_DAYS = {"carrier": ("Service start date", "Service end date"),
                 "outpatient": ("Service start date", "Service end date"),
                 "inpatient": ("Claim period start", "Claim period end")}


def _repair_service_days(r: _Repair) -> None:
    """A subject that dates the service gives both days when the notice prints two."""
    first, last = (_line(r.text, label) for label in _SERVICE_DAYS[str(r.row["expected_subclass"])])
    new = r.subject().replace(f" for service on {first} ", f" for service from {first} to {last} ")
    if first != last and new != r.subject():
        r.set("subject_matter", new, "service_days", "the notice prints a later last day of service")


def _repair_condition_role(r: _Repair) -> None:
    """A condition from the flag line is a flagged condition, not a diagnosis of this claim."""
    m = re.search(r"\bdiagnoses including (.+?)(?=,| and |\.)", r.subject())
    if m and m.group(1).casefold() in _line(r.text, "Flagged chronic cond.").casefold():
        r.set("subject_matter", r.subject().replace("diagnoses including", "flagged chronic conditions including"),
              "flagged_conditions", "the notice flags the conditions; its diagnoses are ICD-9 codes")


def _repair_printed_words(r: _Repair) -> None:
    """The insured's name in the right order, and the determination in the words of the form."""
    last, _, first = _line(r.text, "Insured party").title().partition(", ")
    turned, name = f"{last} {first}", f"{first} {last}"
    if first and turned in r.subject():
        r.set("subject_matter", r.subject().replace(turned, name), "insured_name_order", "the form prints LAST, FIRST")
        r.set("keywords", [name if k == turned else k for k in _keywords(r.row)], "insured_name_order",
              "the form prints LAST, FIRST")
    kws = _keywords(r.row)
    if "covered determination approved" in kws:
        r.set("keywords", ["coverage determination approved" if k == "covered determination approved" else k
                           for k in kws], "determination_keyword", "the form prints COVERAGE DETERMINATION: APPROVED")


def _repair_carrier(r: _Repair) -> None:
    """A payment is the printed total Medicare paid, not the first service line's allowed amount."""
    paid = _line(r.text, "Claim total paid by Medicare")
    paid = paid if paid.startswith("$") else ""  # some notices print N/A
    why = "the label gave the allowed amount of service line 1; the notice prints the total paid"
    m = re.search(r" with payment of (\$[\d,]+\.\d\d)", r.subject())
    if m and m.group(1) != paid:
        new = r.subject().replace(m.group(0), f" with payment of {paid}" if paid else "")
        r.set("subject_matter", new, "carrier_paid_subject", why)
    kws = _keywords(r.row)
    new_kws = [f"{paid} paid" if re.fullmatch(r"\$[\d,]+\.\d\d paid", k) else k for k in kws]
    new_kws = [k for k in new_kws if k != " paid"]
    if new_kws != kws:
        r.set("keywords", new_kws, "carrier_paid_keyword", why)


def _repair_pde(r: _Repair) -> None:
    m = re.fullmatch(r"Medicare Summary Notice for (.+) showing approved claim for service on (\S+) "
                     r"with payment of \$[\d,.]+\.", r.subject())
    if m:
        why = "the document is a Part D pharmacy statement; it prints a drug cost, not a payment"
        cost, ndc = _line(r.text, "Total drug cost"), _line(r.text, "Drug product (NDC)")
        r.set("subject_matter", f"Medicare Part D pharmacy statement for {m.group(1)} showing an approved "
              f"prescription fill on {m.group(2)} with total drug cost of {cost}.", "pde_form", why)
        r.set("keywords", ["PHARMACY STATEMENT", "Part D", "approved", m.group(1), ndc, m.group(2)],
              "pde_form_keywords", why)
    flagged = [c.strip() for c in _line(r.text, "Flagged chronic cond.").split(",")]
    one = "(?:" + "|".join(re.escape(c) for c in flagged if c) + ")"
    listed = rf"{one}(?:(?:, and |, | and ){one})*"
    new = re.sub(rf"(?: for|, covering) {listed}(?=[.,]| with )", "", r.subject())
    new = re.sub(rf" for {listed} drug fill", " for a drug fill", new)
    if new != r.subject():
        r.set("subject_matter", new, "pde_condition_link",
              "the statement flags the conditions; it does not say the drug treats them")


def _repair_property(r: _Repair) -> None:
    if not _line(r.text, "Estimated Damage"):
        total = _line(r.text, "Total incl. VAT")
        new = r.subject().replace("with estimated damage of", "with an invoice total of")
        if total and new != r.subject():
            r.set("subject_matter", new, "property_invoice_total",
                  "the bundle prints no damage estimate; the amount is the invoice total")
    kws = _keywords(r.row)
    printed = [k for k in kws if _is_printed(k, r.text)]
    if printed != kws and r.set("keywords", printed, "property_keywords", "a keyword must be printed in the document"):
        r.done["property_keywords_removed"] += len(kws) - len(printed)


def _repair_providers(r: _Repair, npi_label: str) -> None:
    """Every provider the notice prints, and on an outpatient notice how many service codes it lists."""
    (facility, npis), spans = _lines(r.text, "Facility provider number", npi_label)
    items = [f"facility provider {facility}", *(f"provider NPI {n}" for n in re.findall(r"\d+", npis))]
    services = _line(r.text, "Services (HCPCS)")
    if services and services != "none reported":
        items.append(f"HCPCS detail ({len(services.split(','))} codes)")
        spans += _lines(r.text, "Services (HCPCS)")[1]
    r.set("supporting_documents", items, "provider_lines", "the label listed at most two provider NPIs", spans=spans)


def _repair_inpatient(r: _Repair) -> None:
    (admitted, discharged, start, end, days, drg, codes), spans = _lines(
        r.text, "Admission date", "Discharge date", "Claim period start", "Claim period end", "Covered days",
        "MS-DRG", "Principal & secondary")
    period = "" if (start, end) == (admitted, discharged) else f", claim period from {start} to {end}"
    r.set("damages_description", f"Inpatient hospital stay from {admitted} to {discharged}{period} ({days} covered "
          f"{'day' if days == '1' else 'days'}), MS-DRG {drg}. Principal and secondary diagnoses (ICD-9): {codes}.",
          "inpatient_damages", "the label stopped at five codes and called them all principal diagnoses", spans=spans)
    _repair_providers(r, "Attending/treating NPIs")


def _repair_outpatient(r: _Repair) -> None:
    (start, end, diagnoses, services), spans = _lines(
        r.text, "Service start date", "Service end date", "Diagnoses (ICD-9)", "Services (HCPCS)")
    if start == "N/A" and r.g.get("date_of_loss") == "N/A":
        r.set("date_of_loss", "", "outpatient_date_of_loss", "the notice prints 'Service start date: N/A'", ABSENT)
    days = (", service dates not reported" if start == "N/A" else f" on {start}" if start == end
            else f" from {start} to {end}")
    r.set("damages_description", f"Outpatient facility services{days}; diagnoses (ICD-9): {diagnoses}; "
          f"services (HCPCS): {services}.", "outpatient_damages",
          "the label did not give every code, day and blank as the notice prints them", spans=spans)
    _repair_providers(r, "Treating NPIs")


def _repair_amount(r: _Repair) -> None:
    raw = r.g.get("claimed_amount")
    if is_blank(raw):
        return
    hit = _printed_amount(r.text, float(as_cell(raw)))
    if hit is None:  # never invent a value: the caller sees the count, the checker sees the cell
        r.done["claimed_amount_not_printed"] += 1
        return
    r.set("claimed_amount", hit[0], "claimed_amount_format", "money is the printed amount, two decimals",
          spans=[hit[1]])


def _trim_cut_subject(r: _Repair) -> None:
    """End a sentence that the character cap cut at its last whole clause."""
    s = r.subject()
    if len(s) == SUBJECT_CAP + 1 and s.endswith("."):
        end = max(s.rfind(", "), s.rfind("; "))
        if end > 0:
            r.set("subject_matter", s[:end] + ".", "subject_cut",
                  f"the stored sentence was cut at {SUBJECT_CAP} characters")


def _repair_corporate_keywords(r: _Repair) -> None:
    """Drop the topic words the record does not print. Generated lists are cleared as a whole later."""
    kws = _keywords(r.row)
    printed = [k for k in kws if _letters_printed(k, r.text)]
    if printed and printed != kws and not _is_corporate_template(r.row) and r.set(
            "keywords", printed, "corporate_keywords", "a keyword must be copied from the text"):
        r.done["corporate_keywords_removed"] += len(kws) - len(printed)


def repair_insurance(edits: Edits) -> Counter[str]:
    """Repair the insurance labels, the corporate keywords read from the text, and cut sentences of any class.

    Counts are changed cells per rule, plus ``property_keywords_removed`` and
    ``corporate_keywords_removed`` (single keywords) and ``claimed_amount_not_printed`` (kept
    amounts the text does not print: left as they are).
    """
    done: Counter[str] = Counter()
    by_subclass = {"carrier": _repair_carrier, "pde": _repair_pde, "property": _repair_property,
                   "inpatient": _repair_inpatient, "outpatient": _repair_outpatient}
    for row in edits.rows:
        r = _Repair(edits, row, done)
        _trim_cut_subject(r)
        if row["expected"] == "corporate_record":
            _repair_corporate_keywords(r)
        if row["expected"] != "insurance_claim":
            continue
        sub = str(row["expected_subclass"])
        if row["source_corpus"] == INSURBIAS:
            _repair_insurbias(r)
        elif fix := by_subclass.get(sub):
            fix(r)
        if sub in _SERVICE_DAYS:
            _repair_service_days(r)
        if sub in CMS_SUBCLASSES:
            _repair_condition_role(r)
            _repair_printed_words(r)
        _repair_amount(r)
    return +done


# --- labels the scorer refuses ----------------------------------------------------------------
# A port of ``stale_hub_labels`` (llm-dojo-scoring ``schemas/label_policy.py``) and of the parts of
# ``schemas/correspondence_gt_audit.py`` it calls. ``tests/test_v9_4_repairs.py`` compares both.

_TOPICS = frozenset({
    "announcements", "energy_market", "finance_earnings", "general_business", "hr_personnel", "it_systems",
    "legal_contracts", "marketing_clients", "regulatory", "scheduling", "travel_logistics"})
_SUBJECT_FRAME = re.compile(
    r"^\s*(?:an?\s+)?(?:correspondence|email|e-mail|message|communication)\s+"
    r"(?:concerning|regarding|about|re:?|on)\s+([a-z_]+(?:[ ]+[a-z_]+)*)\s*(?=$|\.|:)", re.IGNORECASE)
_SNAKE = re.compile(r"\b[a-z]+(?:_[a-z]+)+\b")
_MONTH, _DAY = r"(?:0?[1-9]|1[0-2])", r"(?:0?[1-9]|[12]\d|3[01])"
_TIME = (r"\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:\s*[ap]\.?m\.?)?"
         r"(?:\s*(?:z|utc|gmt|[+-]\d{2}:?\d{2}))?")
_TIMESTAMP = re.compile(
    rf"^(?:(?:19|20)\d{{2}}[-/.]{_MONTH}[-/.]{_DAY}[ t]{_TIME}"
    rf"|\d{{1,2}}[-/]\d{{1,2}}[-/](?:\d{{4}}|\d{{2}})[ t]{_TIME}"
    rf"|\d{{1,2}}\.\d{{1,2}}\.\d{{4}}[ t]{_TIME}"
    r"|(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?:[01]\d|2[0-3])[0-5]\d(?:[0-5]\d)?)$",
    re.IGNORECASE)
_HIDDEN_FOLDERS = frozenset({"_sent_mail", "_americas"})
#: Mail folders that make a path a mailbox path. Folder names that are also ordinary words
#: (``ferc``, ``personal``, ``meetings``, ``misc``, ``enron_power``) do not: ``FERC/ISO`` is content.
_PATH_FOLDERS = _HIDDEN_FOLDERS | {
    "inbox", "sent", "sent_items", "sent_mail", "deleted_items", "all_documents", "discussion_threads",
    "notes_inbox", "calendar", "contacts", "drafts", "outbox", "ect_admin", "e_mail_bin", "to_do",
    "private_folders"}


def _token(value: str) -> str:
    return re.sub(r"\s+", "_", value.strip().lower())


def _is_empty(value: Any) -> bool:
    """The scorer's ``is_empty_value``: blanks, empty containers and null words such as ``N/A``."""
    cell = as_cell(value).strip()
    return is_blank(cell) or cell.lower() in ("null", "none", "n/a", "n.a.", "nan")


def _is_templated_subject(text: str) -> bool:
    m = _SUBJECT_FRAME.match(text)
    return bool(m and _token(m.group(1)) in _TOPICS) or any(t in _TOPICS for t in _SNAKE.findall(text.lower()))


def _is_mail_metadata(keyword: str) -> bool:
    """A topic key, a date with a time, a hidden folder or a mailbox path: never a content keyword."""
    text = keyword.strip()
    parts = re.split(r"[\\/]+", text)
    return (_token(text) in _TOPICS | _HIDDEN_FOLDERS or bool(_TIMESTAMP.match(text))
            or (len(parts) > 1 and any(_token(p) in _PATH_FOLDERS for p in parts)))


def refused_fields(row: Mapping[str, Any]) -> list[str]:
    """The filled labels of this row that the official scorer drops because they are not truth.

    ``intent`` from a heuristic (any class); a corporate ``subject_matter`` or ``keywords`` with
    EDGAR provenance; a templated email ``subject_matter`` or ``keywords`` with mailbox metadata.
    """
    g, cls = gt(row), str(row["expected"])
    subject, out = as_cell(g.get("subject_matter")).strip(), []
    if not _is_empty(g.get("intent")) and str(g.get("intent_source") or "").strip().lower() == "heuristic":
        out.append("intent")
    if cls == "corporate_record":
        if not _is_empty(subject) and _TEMPLATE_MARK in subject:
            out.append("subject_matter")
        if any(_ID_KEYWORD.match(k.strip()) or _CIK_KEYWORD.search(k) for k in _keywords(row)):
            out.append("keywords")
    elif cls == "correspondence":
        if not _is_empty(subject) and _is_templated_subject(subject):
            out.append("subject_matter")
        if any(_is_mail_metadata(k) for k in _keywords(row)):
            out.append("keywords")
    return out


def recode_refused(edits: Edits) -> Counter[str]:
    """Publish no refused label as gold: each becomes ``pending_annotation``.

    A heuristic intent keeps its value, for reference, even where a person rejected a proposal for
    it: confirming it takes an amendment. Template text says nothing, so it is cleared. A contract
    has no intent, subject or keywords: what stands there is cleared and ``not_applicable``. Run
    this last: it reads whatever state the earlier steps left.
    """
    done: Counter[str] = Counter()
    for row in edits.rows:
        g, cls = gt(row), str(row["expected"])
        if cls == "contract":
            for field in ("intent", "subject_matter", "keywords"):
                if not is_blank(g.get(field)):
                    done[f"contract:{field}"] += edits.set(
                        row, field, "", NOT_APPLICABLE, rule="contract_field_cleared",
                        reason="the contract class has no such field")
            for field in ("intent_source", "intent_status", "intent_confidence"):
                if g.get(field):
                    edits.set_meta(row, field, "", rule="contract_field_cleared",
                                   reason="provenance of a cleared intent")
        for field in refused_fields(row):
            keep, blank = field == "intent", "[]" if field == "keywords" else ""
            if not keep and decided(edits, str(row["document_id"]), field):
                continue
            done[f"{cls}:{field}"] += edits.set(
                row, field, g[field] if keep else blank, PENDING, rule="refused_by_scorer",
                reason="heuristic intent" if keep else "template or provenance text, not a label")
    return +done


#: Evidence for ``hr_personnel`` that is one word of a contract, a trade or a service being ended.
_WEAK_TOPIC_EVIDENCE = "1 marker hit(s): termination"


def recode_topics(edits: Edits) -> Counter[str]:
    """A ``content_topic`` whose only evidence is the word "termination" becomes ``pending_annotation``.

    The word list reads it as a staff matter; the emails are nearly all about a contract, a trade or
    a service. The value stays, for reference, and no new topic is guessed.
    """
    done: Counter[str] = Counter()
    for row in edits.rows:
        g = gt(row)
        if (g.get("topic_evidence") == _WEAK_TOPIC_EVIDENCE and not is_blank(g.get("content_topic"))
                and not decided(edits, str(row["document_id"]), "content_topic")):
            done["content_topic"] += edits.set(
                row, "content_topic", g["content_topic"], PENDING, rule="topic_single_marker",
                reason="the only marker is the word 'termination', which says nothing about staff")
    return +done


def fix_provenance(edits: Edits) -> Counter[str]:
    """Credit each label to what made it: no person reviewed the template insurance rows."""
    done: Counter[str] = Counter()
    for row in edits.rows:
        if row["annotation_method"] == "synthetic" and row["annotation_reviewer"] == "human":
            done["reviewer_cleared"] += edits.set_top(
                row, "annotation_reviewer", "", rule="template_reviewer",
                reason="a program wrote these labels; no person reviewed them")
        if gt(row).get("intent_source") == "aeslc_join" and not row["annotation_model"]:
            done["aeslc_model_named"] += edits.set_top(
                row, "annotation_model", AESLC_INTENT_MODEL, rule="aeslc_labeler",
                reason="the join found the raw mail; this model wrote the intent")
    return +done
