"""``claim_checklist`` for the insurance claims printed on a fixed form.

Five forms, 750 claims: four CMS Medicare notices (carrier, inpatient, outpatient, pde) and the
BDR auto decision letter. An item is ``"<Category>: <complete printed line>"``, and categories mean
what ``labeling/prompts/claim_checklist.md`` says.

A checklist also states which categories the document does *not* hold, so every line of a form must
be one this module knows, either as a fact or as a line that carries none. A claim with any other
line, or one the checklist scorer rejects, stays pending. So do the free-text claims (property
bundles and INSURBIAS narratives): what they exclude or limit takes reading, not a line rule.
"""
from __future__ import annotations

import re
from collections import Counter

from ..labeling.scoring import score_checklist
from ..labeling.verify import DocIndex
from .core import PENDING, Edits

RULE = "claim_checklist_layout"

TITLES = frozenset({
    "MEDICARE SUMMARY NOTICE -- PHYSICIAN/SUPPLIER CLAIM (Part B)",
    "MEDICARE SUMMARY NOTICE -- INPATIENT STAY (Part A)",
    "MEDICARE SUMMARY NOTICE -- OUTPATIENT SERVICES (Part B)",
    "MEDICARE PRESCRIPTION DRUG BENEFIT -- PHARMACY STATEMENT (Part D)",
    "AUTOMOBILE CLAIMS DECISION LETTER",
})

_USD = r"\$[\d,]+\.\d\d"

#: Printed line -> the categories it states.
#: Amount Consistency needs amounts of one service or loss that can be held against each other:
#: allowed and paid on a service line, drug cost and patient share, claimed amount and repair
#: estimate. ``Claim total paid by Medicare`` covers the whole claim, not one service, and a notice
#: never prints the billed amount its coinsurance and other-payer lines are shares of, so those
#: lines state none.
#: ``Date filed`` on a decision letter is the day the claim reached the insurer: Timely Notice.
_FACTS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = tuple((re.compile(p), c) for p, c in (
    (r"COVERAGE DETERMINATION: .+", ("Coverage Determination",)),
    (rf"(?:Beneficiary|Blood|Part B) deductible: {_USD}", ("Deductible",)),
    (rf"\d+\. HCPCS \S+ allowed {_USD} paid {_USD} \(coins {_USD}, ded {_USD}\)",
     ("Deductible", "Amount Consistency")),
    (rf"(?:Total drug cost|Patient pay amount|Claimed amount|Repair estimate): {_USD}", ("Amount Consistency",)),
    (r"Date filed: \d{4}-\d\d-\d\d", ("Timely Notice",)),
    (r"Police report filed: yes", ("Proof Of Loss",)),
    (r"- the loss is not covered under the policy terms", ("Exclusions Cited",)),
))

#: Lines that state no checklist fact. An amount printed as N/A and a report that was not filed
#: are here on purpose, and so are the denial reasons that name no exclusion and no stated maximum.
_NO_FACT = re.compile(
    r"=+"
    r"|(?:Notice ID|Fill Reference|Claim Reference|Insurer|Line of business|Insured party|Policy number|Age|Sex"
    r"|State/County \(SSA\)|Flagged chronic cond\.|Service (?:start|end) date|Claim period (?:start|end)"
    r"|(?:Admission|Discharge) date|Date of (?:service|loss)|Covered days|Facility provider number"
    r"|Performing physician NPI|(?:Attending/treating|Treating) NPIs|MS-DRG|Reported|Performed"
    r"|Principal & secondary|(?:Diagnoses|Procedures) \(ICD-9\)|Services \(HCPCS\)|Drug product \(NDC\)"
    r"|Quantity dispensed|Days supply|Assigned adjuster|Vehicle age \(years\)|Accident type|Prior claims"
    r"|Stated outcome \(verbatim\)): .+"
    rf"|(?:Claim total paid by Medicare|Primary payer paid|(?:Beneficiary|Part B) coinsurance): (?:{_USD}|N/A)"
    r"|(?:(?:Beneficiary|Blood|Part B) deductible|Total drug cost|Patient pay amount): N/A"
    r"|Police report filed: no"
    r"|BENEFICIARY / INSURED|(?:SERVICE|STAY|PRESCRIPTION|CLAIM) DETAILS|(?:DIAGNOSES|PROCEDURES) \(ICD-9-CM\)"
    r"|ITEMIZED SERVICE LINES \(\d+\)|BILLING CODES|ADJUDICATION SUMMARY|COST SHARE"
    r"|Stated denial reasons:|- no police report was filed for the incident"
    r"|- prior claim frequency of \d+ exceeds policy terms|- repair estimate exceeds the claimed amount"
    r"|This determination was issued based on the claim features recorded in|the file at the time of adjudication\."
)


def _printed_lines(text: str) -> list[str]:
    return [line for raw in text.splitlines() if (line := re.sub(r"[ \t]+", " ", raw.strip()))]


def checklist_items(text: str) -> tuple[list[tuple[str, str]], str]:
    """``(category, printed line)`` pairs in document order, or no pairs and the reason why."""
    lines = _printed_lines(text)
    if len(lines) < 2 or lines[1] not in TITLES:
        return [], "free-text claim: the checklist needs a reader"
    items: list[tuple[str, str]] = []
    for line in lines:
        if line in TITLES or _NO_FACT.fullmatch(line):
            continue
        categories = next((c for pattern, c in _FACTS if pattern.fullmatch(line)), None)
        if categories is None:
            return [], "the form prints a line its layout does not have"
        items += [(category, line) for category in categories]
    if sum(line.count("$") for category, line in items if category == "Amount Consistency") < 2:
        items = [item for item in items if item[0] != "Amount Consistency"]
    return items, ""


def label_checklists(edits: Edits) -> Counter[str]:
    """Label every fixed-form claim; mark every other insurance claim pending.

    Returns the rows ``populated`` and ``pending`` and the number of items per category.
    """
    counts: Counter[str] = Counter()
    for row in edits.rows:
        if row["expected"] != "insurance_claim":
            continue
        pairs, why = checklist_items(row["doc_text"])
        if pairs:
            items = [f"{category}: {line}" for category, line in pairs]
            score = score_checklist(items, DocIndex.build(row["doc_text"]), evidence=pairs[0][1])
            if score.passed:
                edits.set(row, "claim_checklist", items, rule=RULE,
                          reason="each item is a complete printed line of a fixed claim form",
                          spans=[(e.start, e.end) for e in score.evidence])
                counts["populated"] += 1
                counts.update(category for category, _ in pairs)
                continue
            why = "the checklist scorer refuses it: " + ", ".join(sorted({f.code for f in score.findings}))
        edits.set(row, "claim_checklist", [], PENDING, rule=RULE, reason=why or "the form states no checklist fact")
        counts["pending"] += 1
    return counts
