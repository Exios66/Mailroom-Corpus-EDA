"""The dataset card and the changelog entry of v9.4, with every count taken from the data.

:func:`card_facts` counts; :func:`render_card` and :func:`render_changelog` only print what it
returned. A count typed into the text below would go stale at the next build, so none may be: a test
renders the card from two sets of facts and fails on any number that stays the same. A source, an
annotation method, an intent source or a config the card has no line for raises, so nothing is left
out in silence.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import yaml

from ..config import REPO_ID
from ..release_sections import CONTRACT_FIELDS, IDENTITY_FIELDS, MATTER_LISTS, MATTER_SCALARS
from .conformance import INTENT_LABELS, check_row
from .core import (
    ABSENT,
    NOT_APPLICABLE,
    PENDING,
    POPULATED,
    Change,
    Edits,
    Row,
    as_cell,
    gt,
    is_blank,
    presence,
)
from .expert_labels import printed_dates

Facts = Mapping[str, Any]

TAG, BASE_TAG = "v9.4", "v9.3.1"
HUB = f"https://huggingface.co/datasets/{REPO_ID}"
REPO = "https://github.com/Exios66/Mailroom-Corpus-EDA"
PROPOSALS = "docs/reports/audits/v9_4_label_proposals.csv"
SUBCLASS = "expected_subclass"
SPLITS = ("train", "test")
#: A subclass with fewer test rows than this gets no score worth reporting.
FEW = 10
#: What the word-count baseline reads of each document, and what the label readers read of a contract.
OPENING = 1500

#: Every config on the card, in card order: what it holds.
CONFIGS: dict[str, str] = {
    "default": "`filename`, `doc_text`, `prompt`, `metadata`, as in earlier releases. `filename` and `metadata` "
               "give answers away: see [Bias and limitations](#bias-and-limitations)",
    "blind": "`document_id` and `doc_text` only. Use this one as model input",
    "ground_truth": "class, subclass, `gt_fields` (JSON), identity and hashes, routing, grouping and provenance",
    "documents": "one descriptive row per document: source, license, split, near-copies, size, form. "
                 "It names the class, so it is no model input",
    "gt_contract": "contract labels as typed columns, with presence code, provenance and evidence per field",
    "gt_merger_agreement": "merger agreement labels, same layout",
    "gt_correspondence": "email labels, same layout",
    "gt_insurance_claim": "insurance claim labels, same layout",
    "gt_corporate_record": "corporate record labels, same layout",
    "cuad_clauses": "one row per clause span, exactly as CUAD's experts marked it",
    "maud_answers": "one row per answer given by MAUD's experts, with MAUD's own question and excerpt",
    "bundles": "document families built around documents of this corpus (see [Test plumbing](#test-plumbing))",
    "streams": "one interleaved ingress stream over those families, with unrelated documents mixed in",
    "fixtures": "made-up recovery and adversarial cases: calibration, arbiter and failure stages",
}

_CC_BY = "[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)"

#: (class, source_corpus) -> name, license, reference.
SOURCES: dict[tuple[str, str], tuple[str, str, str]] = {
    ("contract", "theatticusproject/cuad"): (
        "CUAD v1 ([`theatticusproject/cuad`](https://huggingface.co/datasets/theatticusproject/cuad))",
        _CC_BY, "Hendrycks et al., 2021, [arXiv:2103.06268](https://arxiv.org/abs/2103.06268)"),
    ("contract", "sec_edgar"): (
        "SEC EDGAR EX-10 exhibits", "public SEC filings, written by companies",
        "the filing, from [EDGAR](https://www.sec.gov/edgar)"),
    ("merger_agreement", "maud"): (
        "MAUD v1 ([`theatticusproject/maud`](https://huggingface.co/datasets/theatticusproject/maud))",
        _CC_BY, "Wang et al., 2023, [arXiv:2301.00876](https://arxiv.org/abs/2301.00876)"),
    ("corporate_record", "sec_edgar"): (
        "SEC EDGAR S-1 and 8-K exhibits", "public SEC filings, written by companies",
        "the filing, from [EDGAR](https://www.sec.gov/edgar)"),
    ("correspondence", "Lucius-Morningstar/enron-correspondence-dedup"): (
        ("Enron email ([`enron-correspondence-dedup`]"
        "(https://huggingface.co/datasets/Lucius-Morningstar/enron-correspondence-dedup))"),
        "research use; real people", "Klimt and Yang, 2004, [CMU Enron Email Dataset](https://www.cs.cmu.edu/~enron/)"),
    ("insurance_claim", "cms_desynpuf"): (
        "CMS DE-SynPUF (synthetic Medicare claims)", "US public domain",
        "[CMS](https://www.cms.gov/data-research/statistics-trends-and-reports/medicare-claims-synthetic-public-use-files)"),
    ("insurance_claim", "gratex/GNOTHEIA-synthetic-insurance-dataset"): (
        "GNOTHEIA (synthetic property claims)", "[Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0)",
        "[Hub](https://huggingface.co/datasets/gratex/GNOTHEIA-synthetic-insurance-dataset)"),
    ("insurance_claim", "bdr-ai-org/insurance-motor-claims-decision-v1"): (
        "BDR (motor claim decisions)", "[MIT](https://opensource.org/license/mit)",
        "[Hub](https://huggingface.co/datasets/bdr-ai-org/insurance-motor-claims-decision-v1)"),
    ("insurance_claim", "feihuangfh/INSURBIAS"): (
        "INSURBIAS (claim narratives)", _CC_BY, "[Hub](https://huggingface.co/datasets/feihuangfh/INSURBIAS)"),
}

METHODS = {
    "synthetic": "the document was generated or rendered by a program, and its labels came with it",
    "source_native": "the class and clause labels are the source corpus's own expert labels (CUAD, MAUD), except merger "
                     "subclasses marked *fallback* in the coverage tables",
    "heuristic": "rules over the document or its metadata",
    "llm_zero_shot": "a language model chose the email's intent, without examples",
    "verified_join": "the email body matched a public Enron copy exactly, **but a language model chose the intent**. "
                     "Not a gold label",
    "human_annotated": "a person labeled the email's intent, or signed a proposed one",
}

#: Who or what a published label value comes from.
ORIGINS = {
    "expert": "assigned by the experts of CUAD or MAUD",
    "person": "assigned by a person, as the row's annotation record says",
    "signed": "proposed by a rule or a language model, and accepted or replaced by a person, partly in one batch approval",
    "model": "assigned by a language model; not reviewed",
    "rule": "computed by code from the document or its metadata",
    "fallback": "a merger subclass `other`, because the import held no answer. Not a label: leave it out of the score",
    "builder": "copied from the source's structured record, or written by the program that built the document",
    "unsigned": "proposed by a language model and signed by nobody (preview builds only)",
}
_BASIS_ORIGIN = {"expert": "expert", "signed": "signed", "rule": "rule", "preview": "unsigned"}
_INTENT_ORIGIN = {"manual": "person", "llm_zero_shot": "model", "aeslc_join": "model", "heuristic": "rule",
                  "preview_unsigned": "unsigned"}

#: What a field that v9.4 labels for the first time holds, and how ``gt_fields`` writes it.
NEW_FIELDS = {
    "document_name": ("the title the document gives itself", "text as printed"),
    "agreement_date": ("the \"dated as of\" or \"made as of\" date, or the day the parties sign as of", "`YYYY-MM-DD`"),
    "governing_law": ("the sentence that says which law governs. **A whole sentence, not a state name**", "text as printed"),
    "renewal_terms": ("the clause that says how the contract renews or is extended", "text as printed"),
    "acquirer": (("the company the agreement defines as parent, buyer or acquirer or, where it uses other names, the "
                  "one that takes over the target"), "name as printed"),
    "target": (("the company the agreement defines as the company or target or, where it uses other names, the one that "
                "is taken over"), "name as printed"),
    "merger_sub": ("the merger subsidiaries. There is none where the two companies merge directly", "JSON list of names"),
    "outside_date": (("the first date on which a party may walk away. A deadline printed only as a period, such as "
                      "months after signing, is left unlabeled, not absent"), "`YYYY-MM-DD`"),
    "parent_termination_fee": (("the one termination fee the buyer owes if the deal fails. Unlabeled where the agreement "
                                "names more than one. A payment for expenses is not a termination fee"), "dollars and cents, without sign or comma"),
    "merger_consideration": ("what the target's common stock converts into; equal to the subclass", "a subclass name"),
    "sender": ("who the email's header says sent it", "name as printed; the address where no name is"),
    "recipient": ("the first name on the `To` line", "name as printed; the address where no name is"),
    "additional_recipients": ("everyone else on the `To` and `Cc` lines", "JSON list of names"),
    "communication_date": ("the day in the email's own header", "`YYYY-MM-DD`"),
    "claim_checklist": ("the printed lines that answer each checklist category", "JSON list of `category: printed line`"),
}

_PHONE = re.compile(r"(?<!\d)\(?\d{3}\)?[-. /]{1,2}\d{3}[-. ]\d{4}(?!\d)")
_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PASSWORD = re.compile(r"\b(?:password|pin)(?: is|:)\s*\S+", re.IGNORECASE)
#: Lines the corpus builder wrote into insurance documents. Each states a label.
_BUILDER_LINES = re.compile(r"CLAIM RECORD EXTRACT|Line of business: property|Stated outcome \(verbatim\)")
_WORD = re.compile(r"[a-z]{2,}")


# --- counting -----------------------------------------------------------------------------------

def _known(kind: str, seen: Iterable[Any], known: Iterable[Any]) -> None:
    if extra := sorted(set(seen) - set(known), key=str):
        raise ValueError(f"the v9.4 card has no line for {kind} {extra}")


def _jsonl(path: Path) -> list[Row]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]


def _config_facts(stage: Path) -> dict[str, dict[str, Any]]:
    """Rows per split and columns of every config staged as parquet."""
    out: dict[str, dict[str, Any]] = {}
    for root in sorted(p for p in (stage / "parquet").glob("*") if p.is_dir()):
        _known("config", [root.name], CONFIGS)
        shards = {s: sorted((root / s).glob("*.parquet")) for s in SPLITS}
        if not all(shards.values()):
            raise ValueError(f"config {root.name} lacks a train or test shard")
        out[root.name] = {**{s: sum(pq.read_metadata(f).num_rows for f in fs) for s, fs in shards.items()},
                          "columns": pq.read_schema(shards["train"][0]).names}
    return out


def _refuse_false_claims(rows: Sequence[Row], stage: Path) -> None:
    """Raise when a sentence of the card or changelog that holds no count would be untrue."""
    bad = {
        "an aeslc_join intent names no labeling model":
            any(gt(r).get("intent_source") == "aeslc_join" and not r["annotation_model"] for r in rows),
        "a synthetic row names a human reviewer":
            any(r["annotation_method"] == "synthetic" and r["annotation_reviewer"] for r in rows),
        "a label holds the placeholder nan": any("nan" in gt(r).values() for r in rows),
        "a heuristic intent is coded populated":
            any(gt(r).get("intent_source") == "heuristic" and presence(r).get("intent") == POPULATED for r in rows),
        "a contract holds an intent, subject or keywords":
            any(not is_blank(gt(r).get(k)) for r in rows if r["expected"] == "contract"
                for k in ("intent", "subject_matter", "keywords")),
        "a corporate record_type does not follow from the subclass":
            len({(r[SUBCLASS], gt(r).get("record_type")) for r in rows if r["expected"] == "corporate_record"})
            > len({r[SUBCLASS] for r in rows if r["expected"] == "corporate_record"}),
        "a bundle or stream names related documents by filename":
            any(not d.startswith("DOC-") for name in ("bundles", "streams") for r in _jsonl(stage / f"{name}.jsonl")
                for d in r.get("related_document_ids") or ()),
        "a fixture has no document_id or is not marked synthetic":
            any(not r.get("document_id") or r["annotation_method"] != "synthetic"
                for r in _jsonl(stage / "fixtures.jsonl")),
    }
    if false := [k for k, v in bad.items() if v]:
        raise ValueError(f"the card would not be true: {'; '.join(false)}")


def _origin(row: Row, field: str, edits: Edits) -> str:
    """Who or what the current value of ``field`` comes from."""
    how = edits.provenance.get((str(row["document_id"]), field), "").split(":", 1)[0]
    if how == "kept" and row["source_corpus"] == "maud" and field == SUBCLASS:
        return "signed"  # a person confirmed it against the agreement
    if how not in ("", "kept"):
        return _BASIS_ORIGIN[how]
    if row["source_corpus"] == "maud" and field == SUBCLASS:
        # ``merger_consideration`` is the same answer: who decided it decided the subclass.
        same = edits.provenance.get((str(row["document_id"]), "merger_consideration"), "").split(":", 1)[0]
        if same in ("signed", "preview") and gt(row)["merger_consideration"] == row[SUBCLASS]:
            return _BASIS_ORIGIN[same]
        # "other" was what a row got where the imported answers lacked this question.
        return "expert" if "Type of Consideration" in as_cell(gt(row).get("maud_clause_labels")) else "fallback"
    if row["source_corpus"] in ("theatticusproject/cuad", "maud"):
        return "expert"
    if row["expected"] == "insurance_claim":
        return "builder"
    if row["expected"] == "correspondence" and field == "intent":
        return _INTENT_ORIGIN[gt(row)["intent_source"]]
    if field in ("subject_matter", "keywords") and row["annotation_method"] == "human_annotated":
        return "person"
    return "rule"


def _is_label(c: Change) -> bool:
    return c.field == SUBCLASS if c.top else bool(c.old_presence or c.new_presence)


def _kind(c: Change) -> str:
    if c.old == c.new or (is_blank(c.old) and is_blank(c.new)):
        return "recoded"
    return "filled" if is_blank(c.old) else "cleared" if is_blank(c.new) else "changed"


def _coverage(edits: Edits, changes: Sequence[Change]) -> dict[str, dict[str, Any]]:
    """Per class and field: labeled cells in the base and now, blanks by reason, and origins."""
    rows_of = Counter(str(r["expected"]) for r in edits.rows)
    out: dict[str, dict[str, Any]] = {c: {} for c in sorted(rows_of)}

    def cell(cls: str, field: str) -> dict[str, Any]:
        return out[cls].setdefault(field, {"before": 0, "now": 0, "test": 0, "absent": 0, "other": 0, "origins": {}})

    for row in edits.rows:
        cls = str(row["expected"])
        codes = {SUBCLASS: POPULATED if row[SUBCLASS] else "", **presence(row)}
        for field, code in codes.items():
            f = cell(cls, field)
            f["absent"] += code == ABSENT
            f["other"] += code == NOT_APPLICABLE
            if code == POPULATED:
                f["now"] += 1
                f["test"] += row["split"] == "test"
                o = _origin(row, field, edits)
                f["origins"][o] = f["origins"].get(o, 0) + 1
    for cls, fields in out.items():
        for field, f in fields.items():
            f["before"] = f["now"]
            f["unlabeled"] = rows_of[cls] - f["now"] - f["absent"] - f.pop("other")
            f["origins"] = {o: f["origins"][o] for o in ORIGINS if o in f["origins"]}
    for c in changes:
        if _is_label(c) and not c.top:
            cell(c.doc_class, c.field)["before"] += (c.old_presence == POPULATED) - (c.new_presence == POPULATED)
    return {cls: {k: f for k, f in sorted(fields.items(), key=lambda kv: (kv[0] != SUBCLASS, kv[0]))
                  if f["before"] or f["now"] or f["absent"] or f["unlabeled"]} for cls, fields in out.items()}


def _change_facts(changes: Sequence[Change]) -> dict[str, Any]:
    labels = [c for c in changes if _is_label(c)]
    fields: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    for c in labels:
        fields[c.doc_class][c.field][_kind(c)] += 1
    kinds = ("filled", "changed", "cleared", "recoded")
    total = Counter(_kind(c) for c in labels)
    return {"labels": len(labels), "documents": len({c.document_id for c in labels}),
            "test": sum(c.split == "test" for c in labels), "other": len(changes) - len(labels),
            **{k: total[k] for k in kinds},
            "basis": dict(sorted(Counter(c.basis for c in labels).items())),
            "fields": {cls: {f: {k: n[k] for k in kinds} for f, n in sorted(by.items())}
                       for cls, by in sorted(fields.items())}}


def _naive_bayes(train: Sequence[tuple[list[str], str]], test: Sequence[tuple[list[str], str]]) -> int:
    """Test documents a word-count classifier gets right. Ties go to the first label by name."""
    docs = Counter(y for _, y in train)
    words: dict[str, Counter] = defaultdict(Counter)
    for ws, y in train:
        words[y].update(ws)
    size = len(set().union(*words.values())) + 1
    total = {y: sum(c.values()) + size for y, c in words.items()}

    def score(ws: Counter, y: str) -> float:
        return math.log(docs[y]) + sum(n * math.log((words[y][w] + 1) / total[y]) for w, n in sorted(ws.items()))

    return sum(max(sorted(docs), key=lambda y, ws=Counter(ws): score(ws, y)) == want for ws, want in test)


def _baselines(rows: Sequence[Row]) -> dict[str, Any]:
    """What guessing gets right on the test split: from the commonest answer, and from word counts."""
    items = [(r, _WORD.findall(str(r["doc_text"])[:OPENING].lower())) for r in rows]

    def run(pick: Sequence[tuple[Row, list[str]]], column: str) -> dict[str, int]:
        train = [(ws, str(r[column])) for r, ws in pick if r["split"] == "train"]
        test = [(ws, str(r[column])) for r, ws in pick if r["split"] == "test"]
        ranked = sorted(Counter(y for _, y in train).items(), key=lambda kv: (-kv[1], kv[0]))
        common = ranked[0][0] if ranked else None
        return {"test": len(test), "common": sum(y == common for _, y in test),
                "words": _naive_bayes(train, test) if train else 0}

    out = {"class": run(items, "expected")}
    for cls in sorted({str(r["expected"]) for r in rows}):
        out[cls] = run([i for i in items if i[0]["expected"] == cls], SUBCLASS)
    return out


def _strata(rows: Sequence[Row]) -> list[dict[str, Any]]:
    n = Counter((str(r["expected"]), str(r[SUBCLASS]), str(r["split"])) for r in rows)
    return [{"cls": c, "subclass": s, **{x: n[c, s, x] for x in SPLITS}} for c, s in sorted({k[:2] for k in n})]


def _limits(rows: Sequence[Row], near_dups: Mapping[str, str]) -> dict[str, int]:
    """Counts behind the limitations and the personal-data note. Counts only, never an id."""
    emails = [r for r in rows if r["expected"] == "correspondence"]
    mail = [str(r["doc_text"]) for r in emails]
    corp = [r for r in rows if r["expected"] == "corporate_record"]
    claims = [r for r in rows if r["expected"] == "insurance_claim"]
    outcomes: dict[str, set[str]] = defaultdict(set)
    for r in claims:
        outcomes[r["source_corpus"]].add(as_cell(gt(r).get("coverage_determination")))
    in_train = {near_dups[r["document_id"]] for r in rows if r["split"] == "train" and r["document_id"] in near_dups}

    def fold(text: Any) -> str:
        return " ".join(str(text).split()).casefold()

    def coded(row: Row, field: str) -> bool:
        return presence(row).get(field) == POPULATED

    return {
        "emails": len(mail),
        "emails_phone": sum(bool(_PHONE.search(t)) for t in mail),
        "emails_address": sum(bool(_ADDRESS.search(t)) for t in mail),
        "emails_password": sum(bool(_PASSWORD.search(t)) for t in mail),
        "emails_other_day": sum(coded(r, "communication_date")
                                and str(r["metadata"]["date"])[:10] != gt(r)["communication_date"] for r in emails),
        "entity_not_printed": sum((p.field, p.rule) == ("entity_name", "not_printed")
                                  for r in corp for p in check_row(r)),
        "claims_described": sum(coded(r, "damages_description")
                                and fold(gt(r)["damages_description"]) not in fold(r["doc_text"]) for r in claims),
        "corporate": len(corp),
        "corporate_prose": sum(coded(r, "subject_matter") for r in corp),
        "claims": len(claims),
        "claims_builder_lines": sum(bool(_BUILDER_LINES.search(str(r["doc_text"]))) for r in claims),
        "claims_one_intent": sum(coded(r, "intent") and gt(r).get("intent_source") == "manual" for r in claims),
        "claims_vague_day": sum(_vague_loss_day(r) for r in claims),
        "intents_flagged": sum(gt(r).get("intent_status") == "flagged_review" for r in emails),
        "claims_one_outcome": sum(len(outcomes[r["source_corpus"]]) == 1 for r in claims),
        "near_dup_rows": sum(r["document_id"] in near_dups for r in rows),
        "near_dup_test": sum(r["split"] == "test" and near_dups.get(r["document_id"]) in in_train for r in rows),
        "unclaused_contracts": sum(presence(r).get("cuad_clause_labels") == PENDING for r in rows),
        "matter_rows": sum(bool(r["matter_id"]) for r in rows),
        "matters": len({r["matter_id"] for r in rows} - {""}),
        "review_rows": sum("true" in (r["review_expected"], r["retry_expected"]) for r in rows),
        "prompts": sum(bool(r["prompt"]) for r in rows),
    }


def _vague_loss_day(row: Row) -> bool:
    """Whether the claim form's own "Date of Loss" line does not print the day the label gives."""
    line = re.search(r"(?m)^\s*(?:\W*)Date of Loss\W*:(.*)$", str(row["doc_text"]))
    day = as_cell(gt(row).get("date_of_loss"))
    return (row[SUBCLASS] == "property" and bool(line and day) and day not in line[1]
            and day not in {d for d, _ in printed_dates(line[1])})


def _marks(stage: Path) -> dict[str, int]:
    """How many of CUAD's spans overlap an earlier one of the same document and category."""
    seen: dict[tuple[str, str], int] = {}
    n = overlap = 0
    for f in sorted((stage / "parquet" / "cuad_clauses").glob("*/*.parquet")):
        if "category" not in pq.read_schema(f).names:
            continue
        spans = pq.read_table(f, columns=["document_id", "category", "start", "end"]).to_pylist()
        for r in sorted(spans, key=lambda r: (r["document_id"], r["category"], r["start"], r["end"])):
            key = (r["document_id"], r["category"])
            overlap += r["start"] < seen.get(key, 0)
            seen[key] = max(r["end"], seen.get(key, 0))
            n += 1
    return {"spans": n, "overlap": overlap}


def _constant_columns(stage: Path) -> list[str]:
    """The ``ground_truth`` columns that hold one value on every row."""
    tables = [pq.read_table(f) for f in sorted((stage / "parquet" / "ground_truth").glob("*/*.parquet"))]
    return sorted(c for c in tables[0].column_names
                  if len({str(v) for t in tables for v in t[c].to_pylist()}) == 1)


def _excerpts(stage: Path) -> dict[str, int]:
    """How many of MAUD's answers lack an excerpt that stands whole in the document text.

    ``cut`` counts the agreements that miss most of theirs.
    """
    found: dict[str, list[bool]] = defaultdict(list)
    for f in sorted((stage / "parquet" / "maud_answers").glob("*/*.parquet")):
        for r in pq.read_table(f, columns=["document_id", "excerpt_found"]).to_pylist():
            found[r["document_id"]].append(r["excerpt_found"])
    return {"answers": sum(map(len, found.values())), "missing": sum(v.count(False) for v in found.values()),
            "cut": sum(2 * v.count(False) > len(v) for v in found.values())}


def _plumbing(stage: Path) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for name in ("bundles", "streams"):
        rows = _jsonl(stage / f"{name}.jsonl")
        out[name] = {
            "rows": len(rows), "made_up": sum(r.get("synthetic") == "true" for r in rows),
            "matters": len({r.get("matter_id") for r in rows} - {None, ""}),
            "distractors": sum(r.get("stream_role") == "distractor" for r in rows),
            "printed": sum(any(r.get(k) and str(r[k]) in r["doc_text"] for k in ("matter_id", "group_id"))
                           for r in rows)}
    rows = _jsonl(stage / "fixtures.jsonl")
    out["fixtures"] = {"rows": len(rows), "review": sum(r["review_expected"] == "true" for r in rows),
                       "retry": sum(r["retry_expected"] == "true" for r in rows)}
    return out


def _proposal_facts(proposals: Sequence[Mapping[str, str]], rows: Iterable[Row]) -> dict[str, Any]:
    """An undecided proposal lacks a decision or the name of who decided.

    ``open_published`` counts those whose cell still holds the published value, ``confirmed`` the
    amendments that enter exactly that value.
    """
    by_id = {r["document_id"]: r for r in rows}

    def published(p: Mapping[str, str]) -> bool:
        row, field = by_id.get(p["document_id"]), p["field"]
        if row is None or is_blank(p.get("gold_was")):
            return False
        now = row[SUBCLASS] if field == SUBCLASS else gt(row).get(field)
        return as_cell(now) == p["gold_was"] and (field == SUBCLASS or presence(row).get(field) == POPULATED)

    waiting = [p for p in proposals if not (p["decision"].strip() and p["decided_by"].strip())]
    done = Counter(p["decision"].strip().lower() for p in proposals if p not in waiting)
    by = Counter((p["doc_class"], p["field"]) for p in waiting)
    return {"open": len(waiting), "open_test": sum(p["split"] == "test" for p in waiting),
            "open_published": sum(map(published, waiting)),
            "confirmed": sum(p["decision"].strip().lower() == "amend" and p.get("amended_value") == p.get("gold_was")
                             for p in proposals if p not in waiting),
            "accepted": done["accept"], "amended": done["amend"], "rejected": done["reject"],
            "open_fields": [{"cls": c, "field": f, "n": n} for (c, f), n in sorted(by.items())]}


def card_facts(edits: Edits, stage: Path, *, preview: bool | None = None,
               proposals: Sequence[Mapping[str, str]] | None = None,
               near_dups: Mapping[str, str] | None = None, release_date: str = "") -> dict[str, Any]:
    """Every fact the card and the changelog print.

    ``edits`` holds the finished rows and their change log. ``stage`` is the folder being released:
    its ``parquet/`` configs, the ``bundles``, ``streams`` and ``fixtures`` JSONL files and
    ``dedup_removed.jsonl``. ``preview`` defaults to whether an unsigned proposal was applied.
    ``proposals`` defaults to the proposal sheet, and ``near_dups`` (``documents.near_dup_groups``)
    is computed when not passed. ``release_date`` is ``YYYY-MM-DD``; blank means not released.
    """
    rows, changes = edits.rows, edits.net_changes()
    unsigned = sum(c.basis == "preview" for c in changes if _is_label(c))
    if preview is None:
        preview = bool(unsigned)
    if any(c.basis == "preview" for c in changes) and not preview:
        raise ValueError("unsigned proposals were applied, so this is a preview build")
    if proposals is None:
        from .signed import load_proposals
        proposals = load_proposals()
    if near_dups is None:
        from .documents import near_dup_groups
        near_dups = near_dup_groups(rows)

    sources = Counter((str(r["expected"]), str(r["source_corpus"])) for r in rows)
    methods = Counter(str(r["annotation_method"]) for r in rows)
    mail = [r for r in rows if r["expected"] == "correspondence"]
    _refuse_false_claims(rows, stage)
    _known("source", sources, SOURCES)
    _known("annotation_method", methods, METHODS)
    _known("intent_source", (gt(r).get("intent_source", "") for r in mail), (*_INTENT_ORIGIN, ""))

    removed = [(g["kind"], next(m["split"] for m in g["members"] if m["filename"] == name))
               for g in _jsonl(stage / "dedup_removed.jsonl") for name in g["removed"]]
    split = Counter(str(r["split"]) for r in rows)
    gone = Counter(s for _, s in removed)
    strata, coverage = _strata(rows), _coverage(edits, changes)
    intents = [as_cell(gt(r).get("intent")) for r in mail if presence(r).get("intent") == POPULATED]
    intents_test = {as_cell(gt(r).get("intent")) for r in mail
                    if r["split"] == "test" and presence(r).get("intent") == POPULATED}
    classes_of = Counter(corpus for _, corpus in sources)
    fallback = [r for r in rows if r["expected"] == "merger_agreement" and _origin(r, SUBCLASS, edits) == "fallback"]
    return {
        "preview": preview, "unsigned": unsigned, "release_date": release_date,
        "rows": {"all": len(rows), **{s: split[s] for s in SPLITS}},
        "base_rows": {"all": len(rows) + len(removed), **{s: split[s] + gone[s] for s in SPLITS}},
        "removed": {"all": len(removed), "exact": sum(k == "exact" for k, _ in removed),
                    "near": sum(k != "exact" for k, _ in removed)},
        "classes": {c: {**{s: sum(x[s] for x in strata if x["cls"] == c) for s in SPLITS},
                        "subclasses": sum(x["cls"] == c for x in strata),
                        "few": sum(x["cls"] == c and x["test"] < FEW for x in strata)} for c in coverage},
        "strata": strata,
        "strata_counts": {"all": len(strata), "none": sum(x["test"] == 0 for x in strata),
                          "few": sum(0 < x["test"] < FEW for x in strata), "threshold": FEW},
        "configs": _config_facts(stage),
        "sources": [{"cls": c, "corpus": s, "rows": n} for (c, s), n in sorted(sources.items())],
        "source_counts": {"all": len(classes_of), "one_class": sum(n == 1 for n in classes_of.values()),
                          "classes": len(coverage)},
        "shared_sources": sorted(s for s, n in classes_of.items() if n > 1),
        "methods": {m: methods[m] for m in METHODS},
        "base_joined": methods["verified_join"] + sum(
            (c.old == "verified_join") - (c.new == "verified_join") for c in changes if c.field == "annotation_method"),
        "models": sorted({str(r["annotation_model"]) for r in rows} - {""}),
        "presence": {code: sum(v == code for r in rows for v in presence(r).values())
                     for code in (POPULATED, ABSENT, PENDING, NOT_APPLICABLE)},
        "coverage": coverage,
        "uncoded": sorted({k for r in rows for k, v in gt(r).items() if not is_blank(v)}
                          - {k for r in rows for k in presence(r)} - {"gt_presence"}),
        "intents": sorted(set(intents)), "intents_untested": sorted(set(intents) - intents_test),
        "changes": _change_facts(changes), "evidence": len(edits.evidence),
        "proposals": _proposal_facts(proposals, rows),
        "baselines": {**_baselines(rows), "opening": OPENING},
        "limits": _limits(rows, near_dups), "near_dup_groups": len(set(near_dups.values())),
        "excerpts": _excerpts(stage), "plumbing": _plumbing(stage), "marks": _marks(stage),
        "constant_columns": _constant_columns(stage),
        "fallback": {"all": len(fallback), "test": sum(r["split"] == "test" for r in fallback)},
        "intents_unused": sorted(set(INTENT_LABELS["correspondence"]) - set(intents)),
        "contracts_scored": {
            "clauses": sum(presence(r).get("cuad_clause_labels") == POPULATED for r in rows),
            "fields_only": sum(r["expected"] == "contract" and presence(r).get("cuad_clause_labels") != POPULATED
                               and POPULATED in presence(r).values() for r in rows)},
    }


# --- printing -----------------------------------------------------------------------------------

def _table(head: Sequence[str], rows: Iterable[Sequence[Any]], *, right: Iterable[int] = ()) -> str:
    right = set(right)
    cells = [[f"{c:,}" if isinstance(c, int) else str(c) for c in r] for r in rows]
    rule = ["---:" if i in right else "---" for i in range(len(head))]
    return "\n".join("| " + " | ".join(r) + " |" for r in [list(head), rule, *cells])


def _code(names: Iterable[str]) -> str:
    return ", ".join(f"`{n}`" for n in names)


def _yaml_info(info: Mapping[str, Any]) -> dict[str, Any]:
    """``info`` with its features as the YAML list the Hub reads, not the dict of ``dataset_info.json``."""
    features = info["features"]
    if isinstance(features, Mapping):
        from datasets import Features

        features = Features.from_dict(dict(features))._to_yaml_list()
    return {**info, "features": features}


def _header(facts: Facts, dataset_info: Mapping[str, Mapping[str, Any]] | None) -> str:
    """The YAML block. ``dataset_info`` maps each config to its ``features`` and, if known, ``splits``."""
    head: dict[str, Any] = {
        "pretty_name": "Mailroom Dataset" + (f" ({TAG} preview, not a release)" if facts["preview"] else ""),
        "license": "other", "license_name": "mixed-per-source", "license_link": f"{HUB}#sources-and-licenses",
        "language": ["en"], "task_categories": ["text-classification", "token-classification"],
        "task_ids": ["multi-class-classification", "named-entity-recognition"],
        "annotations_creators": ["expert-generated", "machine-generated"], "language_creators": ["found"],
        "multilinguality": ["monolingual"],
        "source_datasets": sorted(corpus for _, corpus in SOURCES if "/" in corpus) + ["theatticusproject/maud"],
        "size_categories": ["1K<n<10K"],
        "tags": ["legal", "contracts", "correspondence", "insurance", "corporate-records", "evaluation",
                 "arxiv:2103.06268", "arxiv:2301.00876"],
        "configs": [{"config_name": c, "data_files": [{"split": s, "path": f"parquet/{c}/{s}/*"} for s in SPLITS]}
                    for c in CONFIGS],
    }
    if dataset_info is not None:
        if set(dataset_info) != set(CONFIGS):
            raise ValueError(f"dataset_info and the card differ on configs {sorted(set(dataset_info) ^ set(CONFIGS))}")
        for c, info in dataset_info.items():
            told = {s["name"]: s["num_examples"] for s in info.get("splits", ())}
            if told and told != {s: facts["configs"][c][s] for s in SPLITS}:
                raise ValueError(f"dataset_info says {c} has {told}, the staged files differ")
        head["dataset_info"] = [{"config_name": c, **_yaml_info(dataset_info[c])} for c in CONFIGS]
    return "---\n" + yaml.safe_dump(head, sort_keys=False, allow_unicode=True, width=10_000) + "---\n"


def _flips(facts: Facts, test: Any) -> str:
    return "; ".join(f"`{cls}`: {_code(names)}" for cls, fields in facts["coverage"].items()
                     if (names := [f for f, n in fields.items() if test(n)]))


def _comparability(facts: Facts) -> str:
    """Why scores moved, field by field. Shared by the card and the changelog."""
    c = facts["changes"]
    out = [(f"**Scores on {BASE_TAG} and {TAG} are not comparable.** {facts['removed']['all']:,} duplicate rows are "
           f"gone, and {c['labels']:,} label cells on {c['documents']:,} documents differ ({c['test']:,} of the cells "
           f"in test): {c['filled']:,} filled, {c['changed']:,} given another value, {c['cleared']:,} cleared, and "
           f"{c['recoded']:,} with only a new presence code. Report the tag you scored on, and "
           "re-score old predictions before you compare.")]
    if new := _flips(facts, lambda f: f["now"] and not f["before"]):
        out.append(f"Fields that had no label in {BASE_TAG} and have one now. A scorer that skips unlabeled fields "
                   f"starts scoring them: {new}." + (
                       " A scorer that already read some contract and merger fields from the clause maps finds a stored "
                       "value now." if "`contract`" in new or "`merger_agreement`" in new else ""))
    s = facts["contracts_scored"]
    if s["fields_only"]:
        out.append(f"Report contracts by scoring method: {s['clauses']:,} have clause labels, and {s['fields_only']:,} SEC "
                   "EDGAR contracts are now scored on extracted fields alone, so one mean over all contracts mixes both.")
    if fewer := _flips(facts, lambda f: f["now"] < f["before"]):
        out.append("Fields with fewer labels than before, because a value was wrong, not printed in the document, a "
                   f"template that only repeated other labels, or a rule's guess: {fewer}.")
    return "\n\n".join(out)


def _proposals(facts: Facts) -> str:
    """What became of the labels that model readers disputed."""
    p = facts["proposals"]
    text = (f"Language models checked the labels against the written definitions. Of each contract they read about the "
            f"first {facts['baselines']['opening']:,} characters, and most insurance claims were checked by script. Email "
            "topic and sentiment have no written definition, so only their vocabulary was checked. A second language "
            "model judged each disagreement without being told the published value. What was left became a proposal, "
            "and a proposal is not a label. ")
    if facts["preview"]:
        return text + (f"**This preview applies proposals that nobody has signed: {facts['unsigned']:,} label cells, "
                       "counting those that follow from them.** "
                       "In `ground_truth` an unsigned intent has `intent_source = preview_unsigned`; "
                       "`label_changes.jsonl` marks every such cell with `basis = preview`.")
    if not p["open"]:
        other = p["amended"] - p["confirmed"]
        amended = (f"{p['confirmed']:,} confirmed as published, " if p["confirmed"] else "") + (
            f"{other:,} given another value by that person, " if other else "")
        return text + (f"A person decided every one: {p['accepted']:,} accepted and now in the labels, "
                       f"{amended}{p['rejected']:,} rejected.")
    fields = ", ".join(f"{x['cls']} `{x['field']}` {x['n']:,}" for x in p["open_fields"])
    return text + (f"**{p['open']:,} proposals ({p['open_test']:,} in test) are signed by nobody, so they are not in "
                   f"the labels**. {p['open_published']:,} of these cells still hold the published value, which may be wrong; the "
                   f"others have no label yet, say that the document states no value, or hold what a rule read. By field: {fields}. The list, with "
                   f"reasons, is in [`{PROPOSALS}`]({REPO}/blob/main/{PROPOSALS}).")


def _quick_start(facts: Facts) -> str:
    where = ('repo = os.path.abspath(".")  # this folder: a preview has no Hub tag' if facts["preview"]
             else f'repo = "{REPO_ID}"')
    os = "\nimport os" if facts["preview"] else ""
    pin = "" if facts["preview"] else f', revision="{TAG}"'
    return f'''```python
import json{os}
from datasets import load_dataset

{where}
docs = load_dataset(repo, "blind"{pin})["test"]         # document_id, doc_text
gold = load_dataset(repo, "ground_truth"{pin})["test"]  # labels
gold_by_id = {{row["document_id"]: row for row in gold}}

for doc in docs:
    prediction = my_model(doc["doc_text"])  # your model; give it the text and nothing else
    row = gold_by_id[doc["document_id"]]
    labels = json.loads(row["gt_fields"])  # a JSON string; list values inside it are JSON strings too
    presence = json.loads(labels["gt_presence"])  # field -> presence code
    skip = {{"content_topic", "sentiment_label"}}  # no written definition
    truth = {{f: labels[f] for f, code in presence.items() if code == "populated" and f not in skip}}
    absent = {{f for f, code in presence.items() if code == "schema_documented_absence" and f not in skip}}
    # score prediction against row["expected"], row["expected_subclass"] and truth;
    # for a field in absent the right answer is no value; every other field is not scored
```'''


def _configs(facts: Facts) -> str:
    staged = facts["configs"]
    if missing := [c for c in CONFIGS if c not in staged]:
        raise ValueError(f"the card names configs that are not staged: {missing}")
    groups = {"labels": ("expected", SUBCLASS, "gt_fields"), "identity": IDENTITY_FIELDS,
              "routing": CONTRACT_FIELDS[:6], "provenance": CONTRACT_FIELDS[6:],
              "matter and grouping": (*MATTER_SCALARS, *MATTER_LISTS)}
    columns = staged["ground_truth"]["columns"]
    named = {c for g in groups.values() for c in g}
    rows = [(k, _code(c for c in g if c in columns)) for k, g in groups.items()]
    rows.append(("other", _code(c for c in columns if c not in named)))
    others = "\n".join(f"- `{c}`: {_code(staged[c]['columns'])}" for c in CONFIGS
                       if c not in ("default", "blind", "ground_truth", "bundles", "streams", "fixtures"))
    return "\n\n".join((
        _table(("config", "train", "test", "contents"),
               [(f"`{c}`", staged[c]["train"], staged[c]["test"], what) for c, what in CONFIGS.items()], right=(1, 2)),
        "Join the configs on `document_id`; `default` joins on `filename`. The `gt_` configs hold the same labels as "
        f"`gt_fields`, one typed column per field; there only a `{POPULATED}` cell has a value. `gt_fields` also has "
        f"keys that are no labels and carry no presence code: {_code(facts['uncoded'])}. `token_estimate` is "
        "`len(doc_text) // 4`, not a tokenizer's count. `prompt` is "
        + (f"filled on {facts['limits']['prompts']:,} rows." if facts["limits"]["prompts"]
           else "reserved and empty on every row."),
        "<details><summary><code>ground_truth</code> columns</summary>\n\n"
        + _table(("group", "columns"), rows) + "\n\n</details>",
        f"<details><summary>Columns of the configs added in {TAG}</summary>\n\n{others}\n\n</details>",
        f"These `ground_truth` columns hold one value on every row: {_code(facts['constant_columns'])}.",
        _notes(facts),
        ("Files beside the configs: `label_changes.jsonl` lists every changed label and provenance cell with its old "
        "value, new value, rule and signer. `dedup_removed.jsonl` lists each removed duplicate and the row that was kept. "
        "`header_restoration.jsonl` lists the email header lines restored in v9.3.1. `ground_truth_hardened.jsonl` "
        "holds the text, metadata **and labels** of every document in one file, so never give it to a model; it is "
        "deprecated and goes in v10.")))


def _new_fields(facts: Facts) -> list[str]:
    """The meaning and format of each field that has labels for the first time."""
    new = {f for fields in facts["coverage"].values() for f, n in fields.items() if n["now"] and not n["before"]}
    rows = [(f"`{f}`", what, how) for f, (what, how) in NEW_FIELDS.items() if f in new]
    return ["### What the newly labeled fields hold", _table(("field", "meaning", "format in `gt_fields`"), rows)] if rows else []


def _notes(facts: Facts) -> str:
    """What the new columns mean where their name does not say it."""
    m = facts["marks"]
    return ("Notes on the new columns:\n\n"
            "- `gt_contract.cuad_clauses` and `gt_merger_agreement.maud_clauses` are `gt_fields` keys `cuad_clause_labels` "
            "and `maud_clause_labels` as lists. In `maud_clauses`, `question` is one of MAUD's clause types.\n"
            "- `maud_answers` holds MAUD's own questions (`maud_question`, `subquestion`) under each clause type "
            "(`text_type`), and is the one to score. The clause map keeps a single answer per clause type and cannot be "
            "rebuilt from this table.\n"
            f"- `cuad_clauses` has the spans exactly as marked, errors included: {m['overlap']:,} of {m['spans']:,} overlap an "
            "earlier span of the same category, and a few are fragments, so merge spans before you count or score. "
            "`cut_word` says that a span starts or ends inside a word. All of CUAD's categories were marked on every "
            "contract listed there.\n"
            "- `documents.document_form` says how the document titles itself, where that is distinctive, and is blank "
            "elsewhere. `body_chars` counts an email without its header. `near_dup_group` joins documents whose word "
            "sequences nearly coincide.\n"
            "- `provenance` in the `gt_` configs says where each value comes from. `expert:`, `rule:`"
            + (", `preview:`" if facts["preview"] else "") + " and `signed:` name the "
            f"{TAG} step or the person behind it. `source:` marks a value that {TAG} did not change, with the method that made it: "
            "`source:aeslc_join` and `source:llm_zero_shot` are a **language model**, `source:manual` and "
            "`source:human_annotated` a person, `source:heuristic` and `source:keyword_rule` a rule, `source:synthetic` "
            "the program that built the document, and `source:source_native` CUAD or MAUD. For `expected_subclass` plain "
            "`source` means that it is as published; the coverage tables give its origin.")


def _coverage_text(facts: Facts) -> str:
    out = [_table(("code", "meaning", "cells"), [
        (f"`{POPULATED}`", "the field has a label", facts["presence"][POPULATED]),
        (f"`{ABSENT}`", "the field applies, and the document states no value", facts["presence"][ABSENT]),
        (f"`{PENDING}`", "not labeled. **The cell may still hold an old value for reference; do not score it**",
         facts["presence"][PENDING]),
        (f"`{NOT_APPLICABLE}`", "the document's class or subclass has no such field",
         facts["presence"][NOT_APPLICABLE])], right=(2,)),
        ("A field with no code is unlabeled too. Leave unlabeled fields out of the score on both sides, so neither a "
        f"filled nor an empty prediction counts. Do score a field that is `{ABSENT}`: the right answer is no value."),
        *_new_fields(facts),
        "### Coverage and origin of every field",
        (f"`{BASE_TAG}` counts the labeled cells of that release on the rows both releases hold. *Unlabeled* counts "
        f"`{PENDING}` and cells with no code. A field of the schema that is not listed is unlabeled on every document. The last column says where the {TAG} values come from:"),
        "\n".join(f"- **{o}**: {what}" for o, what in ORIGINS.items() if (o != "unsigned" or facts["preview"]) and (o != "fallback" or facts["fallback"]["all"]))]
    for cls, fields in facts["coverage"].items():
        rows = [(f"`{name}`", f["before"], f["now"], f["test"], f["absent"], f["unlabeled"],
                 ", ".join(f"{o} {n:,}" for o, n in f["origins"].items()) or "none") for name, f in fields.items()]
        out.append(f"<details><summary><code>{cls}</code></summary>\n\n"
                   + _table(("field", BASE_TAG, TAG, "of these in test", "absent", "unlabeled", "origin"), rows,
                            right=range(1, 6)) + "\n\n</details>")
    out.append(f"{facts['evidence']:,} label cells carry evidence: the start and end offsets in `doc_text` of the "
               "words the label was read from.")
    return "\n\n".join(out)


def _sources(facts: Facts) -> str:
    rows = []
    for s in facts["sources"]:
        name, terms, cite = SOURCES[s["cls"], s["corpus"]]
        rows.append((f"`{s['cls']}`", name, s["rows"], terms, cite))
    return _table(("class", "source", "rows", "license or terms", "cite"), rows, right=(2,)) + """

The licensing is mixed, so the Hub metadata says `mixed-per-source`. CC BY 4.0 covers this compilation and its labels; each document keeps its source's terms. SEC EDGAR filings are free to access under the SEC's [public-access terms](https://www.sec.gov/about/webmaster-frequently-asked-questions), but companies wrote them, so this card does not claim they are in the public domain. The `metadata.license` values in `default` were copied from the sources and are not consistent; where they differ, this table holds.

What this project changed: claims from CMS, GNOTHEIA, BDR and INSURBIAS were rendered as documents, with lines added, and the labels of CUAD and MAUD were reformatted. No document or label text comes from a CC BY-NC source. AESLC ([CC BY-NC-SA](https://github.com/ryanzhumich/AESLC)) was used only to match email bodies by hash and, where one matched, to show its subject line to the model that chose the intent."""


def _annotation(facts: Facts) -> str:
    intent = facts["coverage"]["correspondence"]["intent"]
    who = {o: intent["origins"].get(o, 0) for o in ORIGINS}
    signed = (f" ({who['person']:,} assigned directly, {who['signed']:,} proposed and then signed)"
              if who["signed"] else "")
    unsigned = f" {who['unsigned']:,} are unsigned proposals." if who["unsigned"] else ""
    unused = (f" No email has the intent {_code(facts['intents_unused'])}." if facts["intents_unused"] else "")
    flagged = facts["limits"]["intents_flagged"]
    doubt = (f" {flagged:,} are `flagged_review` in `intent_status`: the model's confidence was below its threshold."
             if flagged else "")
    disputed = next((x["n"] for x in facts["proposals"]["open_fields"]
                     if (x["cls"], x["field"]) == ("correspondence", SUBCLASS)), 0)
    differ = f"; {disputed:,} disputed ones are among the open proposals" if disputed and not facts["preview"] else ""
    missing = (f" {_code(facts['intents_untested'])} do not occur in test." if facts["intents_untested"]
               else " Each of them occurs in test.")
    return "\n\n".join((
        ("`annotation_method` describes a row's main label. For single fields, use the coverage table above and the "
        "provenance in the `gt_` configs."),
        _table(("`annotation_method`", "rows", "what it means"),
               [(f"`{m}`", facts["methods"][m], what) for m, what in METHODS.items()], right=(1,)),
        (f"**Email intent is {'mostly' if 2 * who['model'] > intent['now'] else 'partly'} machine-labeled.** Of {intent['now']:,} intents, "
        f"{who['person'] + who['signed']:,} come from a person{signed} and {who['model']:,} from a language model "
        f"({_code(facts['models']) or 'model not recorded'}).{unsigned} Earlier cards counted the "
        f"`verified_join` rows ({facts['base_joined']:,} in {BASE_TAG}) as gold. They are not. `intent_source` names "
        f"the origin per row. The intents are {_code(facts['intents'])}.{missing}{unused}{doubt}"),
        ("On insurance claims `intent_source = manual` marks the program that built the claim, not a person: the intent "
        f"is the same on every claim of a source ({facts['limits']['claims_one_intent']:,} claims)."),
        _proposals(facts),
        ("The definitions are those of [`llm-dojo-scoring`](https://github.com/Exios66/llm-dojo-scoring). They differ "
        "from everyday use in places: a certificate of designation counts as `officer_certificate`, a restated charter "
        "as `articles_of_incorporation`, an employment agreement as `Consulting Agreements`, and an SEC joint filing "
        "agreement as a joint venture. `Joint Venture` and `Joint Venture _ Filing` are CUAD's spellings of one family, "
        "so score them as equal. By definition an email's subclass is the first form in a fixed order whose marker "
        "appears anywhere in the text, quoted mail included. The published values come from an older program that read "
        f"only the subject and the start of the sender's own text, in another order, so they can differ{differ}.")))


def _baseline_text(facts: Facts) -> str:
    b, n = facts["baselines"], facts["source_counts"]
    shared = f" ({_code(facts['shared_sources'])} feeds more than one)" if facts["shared_sources"] else ""

    def share(k: int, of: int) -> str:
        return f"{k:,} of {of:,}"

    rows = [("class", share(b["class"]["common"], b["class"]["test"]), share(b["class"]["words"], b["class"]["test"]))]
    rows += [(f"subclass of `{c}`", share(b[c]["common"], b[c]["test"]), share(b[c]["words"], b[c]["test"]))
             for c in facts["classes"]]
    return (f"**The class is nearly the same thing as the source.** Of {n['all']:,} sources, {n['one_class']:,} feed "
            f"exactly one of the {n['classes']:,} classes{shared}, and each source has its own layout. A classifier "
            "that recognizes the source gets the class right without understanding the document. Report subclass and "
            "field scores; do not use class accuracy as a headline. What simple guesses score on test:\n\n"
            + _table(("guess", "always the commonest in train", "word counts"), rows, right=(1, 2))
            + f"\n\n*Word counts* is a naive Bayes classifier over the first {b['opening']:,} characters, fitted on "
              "train. The subclass rows are given the true class.")


def _strata_text(facts: Facts) -> str:
    n = facts["strata_counts"]
    return (f"**Many subclasses are too small to score.** {n['none'] + n['few']:,} of {n['all']:,} subclasses have fewer "
            f"than {n['threshold']:,} test rows, and {n['none']:,} of those have none. Pool them, or report counts instead of rates.\n\n"
            "<details><summary>Rows per subclass</summary>\n\n"
            + _table(("class", "subclass", "train", "test"),
                     [(f"`{s['cls']}`", f"`{s['subclass']}`", s["train"], s["test"]) for s in facts["strata"]],
                     right=(2, 3)) + "\n\n</details>")


def _plumbing_text(facts: Facts) -> str:
    p, x = facts["plumbing"], facts["limits"]
    b, s, f = p["bundles"], p["streams"], p["fixtures"]
    review = (f"{x['review_rows']:,} rows of `ground_truth` expect a review or retry" if x["review_rows"]
              else "No row of `ground_truth` expects a review or retry")
    return (f"`bundles` ({b['rows']:,} rows, {b['matters']:,} matters) and `streams` ({s['rows']:,} rows, "
            f"{s['distractors']:,} of them unrelated documents) check that a pipeline can pass families of documents "
            "through. They do not measure grouping skill: "
            f"{b['printed']:,} bundle rows and {s['printed']:,} stream rows print their own matter or group id in the "
            f"text, and {b['made_up']:,} bundle rows are placeholders written by a program. "
            f"`fixtures` ({f['rows']:,} rows) is made up as well.\n\n"
            f"{review}, so test those paths with `fixtures` ({f['review']:,} review, {f['retry']:,} retry). Real "
            f"grouping labels exist on {x['matter_rows']:,} emails in {x['matters']:,} threads, reconstructed from "
            "subjects, headers and quoted text.")


def _limit_list(facts: Facts) -> str:
    x = facts["limits"]
    items = [
        ("**`default` is not blind.** `filename` and several `metadata` fields reveal the class, the subclass, claim "
        "numbers or how many clauses the experts marked. Use `blind`, and keep `document_id` out of the prompt."),
        (f"**Near-copies cross the split.** {x['near_dup_rows']:,} documents have a near-copy, in "
        f"{facts['near_dup_groups']:,} groups, and {x['near_dup_test']:,} test documents have one in train. The "
        "`documents` config names the groups in `near_dup_group`, so you can leave them out."),
        (f"**Insurance claims are easier than real ones.** Most are synthetic or written by a program. In "
        f"{x['claims_builder_lines']:,} of {x['claims']:,} the text holds a line that the corpus builder wrote and "
        f"that states a label. On {x['claims_one_outcome']:,} the coverage decision is the same for every claim of "
        "that source, so it can be guessed from the layout. So can the intent."),
        (f"**{x['unclaused_contracts']:,} SEC EDGAR EX-10 contracts have no clause labels.** They stay `{PENDING}`: "
        "no labeling model has passed calibration."),
        ("An empty CUAD category means that the experts marked nothing. It does not prove that the contract lacks the "
        "clause, so the fields read from it stay unlabeled, not absent."),
        ("**Do not score `content_topic` or `sentiment_label`.** They come from keyword lists that nobody validated, no "
        "written definition of their values exists, and many are wrong: most emails labeled `hr_personnel` are not "
        "about staff."),
        ("**Some labels are weaker than they look.** The corporate `record_type` follows from the subclass, so do not "
        f"count it as separate evidence. On {x['claims_described']:,} claims `damages_description` is a summary that "
        "the document does not print, so exact match is the wrong metric for it."),
        "Contracts, mergers and corporate records are filings of US public companies. Other jurisdictions are rare.",
    ]
    if n := x["entity_not_printed"]:
        items.append(f"On {n:,} corporate records, `entity_name` is not printed in the document. It is the EDGAR filer "
                     "name, which the document spells differently, leaves out, or replaces with another company's.")
    if x["corporate"] > x["corporate_prose"]:
        items.append(f"`subject_matter` and `keywords` are labeled on {x['corporate_prose']:,} of {x['corporate']:,} corporate "
                     "records. The other values only repeated the record type and the entity name, so they were cleared.")
    if n := facts["fallback"]["all"]:
        items.append(f"**{n:,} merger agreements ({facts['fallback']['test']:,} in test) are `other` only because an import "
                     "lost the answer.** Leave merger `other` out of the subclass score, as `llm-dojo-scoring` does. "
                     "`maud_answers` holds the experts' answers for them, as a cross-check.")
    items.append("On property claims, `supporting_documents` lists the parts of the bundle, not every report the text "
                 "mentions, and `coverage_determination` is `pending` because a first notice holds no decision.")
    if n := x["claims_vague_day"]:
        items.append(f"On {n:,} property claims the form's own `Date of Loss` line is vague or differs; there `date_of_loss` "
                     "follows the line `Date of loss (recorded)` or the first day the form gives.")
    if n := x["emails_other_day"]:
        items.append(f"`communication_date` is the day the email's own header prints. `metadata.date` is in UTC and "
                     f"falls on another day for {n:,} emails.")
    if n := facts["excerpts"]["missing"]:
        items.append(f"The excerpts of {n:,} of {facts['excerpts']['answers']:,} MAUD answers were not found whole in "
                     f"the document; `excerpt_found` in `maud_answers` marks them. Agreements that miss "
                     f"most of theirs: {facts['excerpts']['cut']:,}.")
    return "\n".join(f"- {i}" for i in items)


def _personal(facts: Facts) -> str:
    x = facts["limits"]
    return (f"The {x['emails']:,} emails are real Enron mail, with the names of real people, who are now also in the "
            "`sender`, `recipient` and `additional_recipients` labels. In `default`, `filename`, `metadata.sender_addr` and "
            f"`metadata.custodian` identify people too. {x['emails_address']:,} print an email address and "
            f"{x['emails_phone']:,} a phone number. {x['emails_password']:,} match a search for a printed password or "
            "PIN. Nothing is redacted. Use these documents for evaluation and research only: do not profile, contact "
            "or identify anyone, and do not try any credential. The filings are public, but they name real officers, "
            "employees and signers, and some print pay, a phone number or a home address. The claims are synthetic or "
            f"anonymized. To ask for a removal, open an [issue]({REPO}/issues).")


def _history(facts: Facts) -> str:
    r, old = facts["rows"], facts["base_rows"]
    link = "[`{0}`](" + HUB + "/tree/{0})"
    return _table(("tag", "change"), [
        (f"`{TAG}` (preview)" if facts["preview"] else link.format(TAG),
         (f"{facts['removed']['all']:,} duplicates removed ({old['all']:,} → {r['all']:,} rows); wrong labels repaired; "
         "expert, header and printed labels added; new configs. No other row, id, split or text changed")),
        (link.format("v9.3.1"), "Emails get their own header lines back at the top of `doc_text`"),
        (link.format("v9.3"), "Presence codes per corporate subclass; mergers route to their own specialist"),
        ("`v9.2.1` (branch)", "Corporate label repair"),
        (link.format("v9.2"), "Annotation provenance per row; related documents filled in"),
        (link.format("v9.1"), "Label-derived counts moved out of `default`; presence codes; context-window bands"),
        ("v9", f"First release of this repository: {old['all']:,} rows"),
        ("v8", "[`mailroom-corpus`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-corpus), frozen"),
    ])


_CITATION = f"""```bibtex
@misc{{mailroom_dataset,
  title        = {{Mailroom Dataset: An Evaluation and Ingress Simulation Corpus for Legal Document Triage}},
  author       = {{Morningstar, Lucius}},
  year         = {{2026}},
  version      = {{{TAG}}},
  howpublished = {{Hugging Face: \\url{{{HUB}}}}}
}}
```

Cite the sources you use as well; the [source table](#sources-and-licenses) links each one:

- CUAD: Hendrycks, Burns, Chen and Ball. "CUAD: An Expert-Annotated NLP Dataset for Legal Contract Review." NeurIPS Datasets and Benchmarks, 2021.
- MAUD: Wang, Scardigli, Tang, Chen, Levkin, Chen, Ball, Woodside et al. "MAUD: An Expert-Annotated Legal NLP Dataset for Merger Agreement Understanding." EMNLP, 2023. Data: [Zenodo](https://doi.org/10.5281/zenodo.7500064).
- Enron: Klimt and Yang. "The Enron Corpus: A New Dataset for Email Classification Research." ECML, 2004.
- AESLC, used to match email bodies: Zhang and Tetreault. "This Email Could Save Your Life: Introducing the Task of Email Subject Line Generation." ACL, 2019, [arXiv:1906.03497](https://arxiv.org/abs/1906.03497).
- CMS DE-SynPUF, GNOTHEIA, BDR, INSURBIAS and SEC EDGAR: the links in the source table."""


def render_card(facts: Facts, dataset_info: Mapping[str, Mapping[str, Any]] | None = None) -> str:
    """The dataset card (``README.md``) for these facts.

    ``dataset_info`` maps every config to its features, for the YAML header
    (``tables.dataset_infos(stage)``). Raise ``ValueError`` when a config on the card is not staged,
    or ``dataset_info`` does not fit the staged files.
    """
    configs, r, p = _configs(facts), facts["rows"], facts["changes"]
    warning = ("> [!WARNING]\n> **This is a preview build, not a release. Do not publish it, train on it or report "
               f"scores from it.** {facts['unsigned']:,} of its label cells hold proposals from language models that "
               "nobody has signed, or follow from one.\n\n" if facts["preview"] else "")
    release = (f"**This card describes a preview of {TAG}.** The latest release is [`{BASE_TAG}`]({HUB}/tree/{BASE_TAG})."
               if facts["preview"] else
               f"**Release: {TAG}** (Hub tag [`{TAG}`]({HUB}/tree/{TAG})). Pin a tag in evaluations; `main` moves.")
    classes = [(f"`{c}`", n["train"], n["test"], n["train"] + n["test"], n["subclasses"], n["few"])
               for c, n in facts["classes"].items()]
    classes.append(("**all**", *(f"**{n:,}**" for n in (
        r["train"], r["test"], r["all"], facts["strata_counts"]["all"],
        facts["strata_counts"]["none"] + facts["strata_counts"]["few"]))))
    basis = {"expert": "copied from CUAD or MAUD experts", "rule": "computed by a rule", "signed": "signed by a person",
             "preview": "unsigned proposals"}
    sections = (
        ("Read this before you compare scores", _comparability(facts) + "\n\nThe changed cells by basis: "
         + ", ".join(f"{n:,} {basis[k]}" for k, n in p["basis"].items())
         + ". `label_changes.jsonl` lists each one. Details are in the [changelog](CHANGELOG.md)."),
        ("Quick start", _quick_start(facts)),
        ("Configs", configs),
        ("Labels", "Every labeled field has a code in `gt_presence`. Read the code before the value:\n\n"
         + _coverage_text(facts)),
        ("How labels were made", _annotation(facts)),
        ("Splits", "A row is in `test` when `md5(filename) % 10 == 0`. The rule never changes, so a document stays in "
         "its split across releases. The splits exist for repeatable evaluation; this is not a training corpus.\n\n"
         + _strata_text(facts)),
        ("Baselines", _baseline_text(facts)),
        ("Test plumbing", _plumbing_text(facts)),
        ("Sources and licenses", _sources(facts)),
        ("Personal information", _personal(facts)),
        ("Bias and limitations", _limit_list(facts)),
        ("Versions", _history(facts) + "\n\nRelease notes: [`CHANGELOG.md`](CHANGELOG.md). The sha256 of every file is "
         "in [`manifest.txt`](manifest.txt)."),
        ("Citation", (_CITATION.replace(f"{{{TAG}}}", f"{{{TAG} preview, not a release}}") if facts["preview"] else _CITATION)
         + f"\n\nIssues and pull requests: [Exios66/Mailroom-Corpus-EDA]({REPO})."),
    )
    return (_header(facts, dataset_info) + "\n" + warning + "# Mailroom Dataset\n\n"
            f"{r['all']:,} business documents in {facts['source_counts']['classes']:,} classes, for **evaluating** "
            "document triage: classification, routing and field extraction. Some are real (contracts, merger "
            "agreements, corporate records, emails) and some mostly synthetic (insurance claims). Give a model under "
            "test only the `blind` config: it holds the text and no label.\n\n" + release + "\n\n"
            + _table(("class", "train", "test", "total", "subclasses", f"with fewer than {facts['strata_counts']['threshold']:,} test rows"), classes,
                     right=range(1, 6))
            + "\n\n" + "\n\n".join(f"## {title}\n\n{body}" for title, body in sections) + "\n")


def _changelog_entry(facts: Facts) -> str:
    r, old, gone, c = facts["rows"], facts["base_rows"], facts["removed"], facts["changes"]
    status = "preview, not released" if facts["preview"] else facts["release_date"] or "not released yet"
    new = [n for n in CONFIGS if n not in ("default", "ground_truth", "bundles", "streams", "fixtures")]
    table = _table(("class", "field", "filled", "changed", "cleared", "recoded"),
                   [(f"`{cls}`", f"`{f}`", n["filled"], n["changed"], n["cleared"], n["recoded"])
                    for cls, fields in c["fields"].items() for f, n in fields.items()], right=range(2, 6))
    x = facts["limits"]
    return f"""## [{TAG}] - {status}

A repair release: duplicates removed, labels checked against their written definitions, expert and printed labels added. It removes rows, adds configs and corrects labels at once, which the versioning rule would call major; it keeps every config, column, `document_id`, split and text of the rows that stay, so it is numbered as a minor release. That is an exception.

{_comparability(facts)}

{_proposals(facts)}

### Removed
- {gone['all']:,} duplicate documents ({old['all']:,} → {r['all']:,} rows; train {old['train']:,} → {r['train']:,}, test {old['test']:,} → {r['test']:,}): {gone['exact']:,} exact copies of another row's text, and {gone['near']:,} from test whose text differed from a train row only in whitespace. `dedup_removed.jsonl` lists each one and the row that was kept. A loader that checks the row count must expect the new one.

### Added
- Configs {_code(new)}. Use `blind` as model input.
- Labels: {c['filled']:,} cells that were blank. The card's coverage tables give the origin of each field. {facts['evidence']:,} label cells carry the offsets of the words they were read from.
- `label_changes.jsonl`: every changed label and provenance cell with its old value, new value, rule, basis and signer.

### Changed
- Label cells by class and field. *Recoded* means that only the presence code changed.

{table}

- {c['other']:,} other cells: provenance, evidence notes and thread columns.
- Labels that say nothing about their own document are `{PENDING}`, not `{POPULATED}`: intents set by a rule, and template subjects and keywords, on emails as on corporate records. Such an intent keeps its value for reference; the templates are cleared. The old values are in `label_changes.jsonl`.
- `damages_description` on INSURBIAS claims is the whole narrative. It was only the first sentence, which mostly said where the claimant was driving. A prompt that asks for the first sentence must change with it.
- `damages_description` on inpatient and outpatient claims lists every printed code instead of the first few.
- Intent, subject and keyword values on SEC EDGAR contracts are cleared. The contract class has no such fields.
- `bundles` and `streams` name related documents by `document_id` instead of filename, and `fixtures` have a `document_id` and say `synthetic`.
- Parquet files are smaller (zstd, with a page index). This changes no value, and shard names are unchanged.

### Fixed
- The card counted {facts['base_joined']:,} email intents as gold joins. A language model assigned them; `annotation_model` now names it.
- `annotation_reviewer` no longer says `human` on insurance rows whose labels a program wrote. Their `intent_source` still says `manual`, an old value that means the builder set it; the typed config says `source:synthetic`.
- The `"nan"` placeholder in the topic, sentiment and evidence keys of insurance claims is now an empty string. None of these cells held a label, so `label_changes.jsonl` does not list them.
- The quick start reads `blind`. It used to pass the model the `prompt` column, which is empty.

### Deprecated
- `ground_truth_hardened.jsonl`, which holds text, metadata and labels in one file. It goes in v10.

### Known issues
- {x['unclaused_contracts']:,} SEC EDGAR EX-10 contracts have no clause labels.
- `DOC-de4b2c50ee34d69c` and `DOC-16075386cdd1bfd0` are filed as contracts but are a press release and an agents' certificate. Their class changes in v10.
- {x['near_dup_test']:,} test documents still have a near-copy in train. The `documents` config marks them.
- Some emails appear to print a password or PIN. The text is not redacted.
"""


def render_changelog(base: str, facts: Facts) -> str:
    """``base`` (the published changelog) with the v9.4 entry added.

    The note that v9.4 was staged goes, and so do the plans for v10 that v9.4 already ships; every
    other line is kept. Raise ``ValueError`` when ``base`` has no Unreleased section or already has
    a v9.4 entry.
    """
    if f"\n## [{TAG}]" in base:
        raise ValueError(f"the changelog already has a {TAG} entry")
    m = re.search(r"^## \[Unreleased\]\n.*?(?=^## \[)", base, re.MULTILINE | re.DOTALL)
    if m is None:
        raise ValueError("the changelog has no Unreleased section followed by a release")
    todo = re.sub(rf"^### Staged as {re.escape(TAG)}.*?(?=^### |\Z)", "", m[0], flags=re.MULTILINE | re.DOTALL)
    todo = re.sub(r"^- [^\n]*`(?:gt_contract|cuad_clauses)`[^\n]*\n", "", todo, flags=re.MULTILINE)
    out = base[:m.start()] + todo.rstrip() + "\n\n" + _changelog_entry(facts) + "\n" + base[m.end():]
    if not facts["preview"]:
        out = re.sub(r'(revision=")v[\d.]+(")', rf"\g<1>{TAG}\2", out, count=1)
        out = out.replace("[Unreleased]: ", f"[{TAG}]: {HUB}/tree/{TAG}\n[Unreleased]: ", 1)
    return out
