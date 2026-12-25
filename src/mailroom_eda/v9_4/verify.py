"""The gates of the v9.4 release candidate, re-derived from its files and the dedup stage.

Nothing the build reported is trusted: labels are compared with the stage they came from, with the
two sheets people sign, with the document text, with the expert source files and with each other. A
broken gate raises ``AssertionError``. Work that waits for a person (undecided proposals, definition
faults those proposals would mend, the release date) does not raise; it keeps ``publish_ready`` false.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple

from .. import release_verify
from ..gt_presence import V9_4_FIELDS_BY_CLASS, presence_law_problems
from ..release_sections import MATTER_LISTS
from ..v9_2_revision import gt_parquet_record
from ..v9_4_revision import EX10_SOURCE, _gate, sha256_file
from . import (
    conformance,
    documents,
    email_labels,
    expert_labels,
    repairs,
    signed,
    sources,
    stage_configs,
    tables,
)
from .build import (
    CARRIED,
    CHANGELOG_BASE,
    LABEL_CHANGES,
    LABELS_VERSION,
    STAGE_DIR,
    TYPED,
    config_record,
    read_jsonl,
    read_stage,
    report_path,
)
from .core import ABSENT, BASES, NOT_APPLICABLE, PENDING, POPULATED, Row, as_cell, gt, is_blank, presence

Cell = tuple[str, str, bool]  # document_id, field, top-level column
Change = Mapping[str, Any]  # one line of ``label_changes.jsonl``
SUBCLASS = signed.SUBCLASS
#: Recomputed from other cells; never a change of their own.
DERIVED = ("gt_presence",)
#: The presence keys v9.4 adds to every row of a class.
NEW_FIELDS = {**V9_4_FIELDS_BY_CLASS, "corporate_record": ("entity_name",)}
#: The rules that copy an upstream human annotation; every other rule is code.
EXPERT_RULES = ("cuad_expert_answer", "maud_expert_answer", "maud_main_record")
#: Cells written under the signature of another cell: who signs a subclass or an intent signs these too.
FOLLOWS = {"label_evidence": SUBCLASS, "merger_consideration": SUBCLASS, **dict.fromkeys(
    ("intent_source", "intent_status", "intent_confidence", "annotation_method", "annotation_model",
     "annotation_reviewer", "annotation_confidence"), "intent")}


def cell_diff(old: Row, new: Row) -> dict[Cell, tuple[str, str, str, str]]:
    """``{cell: (old, new, old code, new code)}`` for every cell that differs between two rows."""
    doc, out = str(new["document_id"]), {}
    for c in {*old, *new} - {"gt_fields"}:
        if old.get(c) != new.get(c):
            out[doc, c, True] = (as_cell(old.get(c)), as_cell(new.get(c)), "", "")
    a, b, was, now = gt(old), gt(new), presence(old), presence(new)
    for f in {*a, *b, *was, *now} - set(DERIVED):
        cell = (as_cell(a.get(f)), as_cell(b.get(f)), was.get(f, ""), now.get(f, ""))
        if cell[0] != cell[1] or cell[2] != cell[3]:
            out[doc, f, False] = cell
    return out


def _check_rows(rows: Sequence[Row], base: Sequence[Row], out: Path, stage: Path) -> str:
    _gate([r["document_id"] for r in rows] == [r["document_id"] for r in base], "rows or row order changed")
    for r, b in zip(rows, base):
        for c in ("filename", "split", "expected", "doc_text", "content_sha256", "normalized_text_sha256", "metadata"):
            _gate(r.get(c) == b.get(c), f"{r['document_id']}: {c} changed")
    _gate(tables.read_config(out, "default") == tables.read_config(stage, "default"), "default changed")
    for name in CARRIED:
        _gate(sha256_file(out / name) == sha256_file(stage / name), f"{name} changed")
    return f"{len(rows)} rows, texts, ids and splits, and every default value, equal the dedup stage"


def _check_changes(rows: Sequence[Row], base: Sequence[Row], changes: Sequence[Change]) -> str:
    """The log lists exactly the cells that differ from the stage, each under its document's own name and class."""
    found: dict[Cell, tuple[str, str, str, str]] = {}
    for b, r in zip(base, rows):
        found |= cell_diff(b, r)
    logged = {(c["document_id"], c["field"], c["top"]): (c["old"], c["new"], c["old_presence"], c["new_presence"])
              for c in changes}
    _gate(len(logged) == len(changes), f"{LABEL_CHANGES} lists a cell twice")
    wrong = sorted(k for k in found.keys() | logged.keys() if found.get(k) != logged.get(k))
    _gate(not wrong, f"{len(wrong)} cells differ between the rows and {LABEL_CHANGES}, e.g. {wrong[:3]}")
    by_id = {r["document_id"]: r for r in rows}
    for c in changes:
        for key, column in (("filename", "filename"), ("split", "split"), ("doc_class", "expected")):
            _gate(c[key] == by_id[c["document_id"]][column],
                  f"{LABEL_CHANGES}: {c['document_id']}/{c['field']} gives {key} {c[key]!r}")
    return f"the {len(found)} changed cells are exactly those {LABEL_CHANGES} lists"


# --- signatures ---------------------------------------------------------------------------------

class Decided(NamedTuple):
    """What a sheet says a cell holds, and the name on it. ``basis`` is ``preview`` where nobody signed."""

    value: str
    code: str
    basis: str
    signer: str


def decisions(corrections: Iterable[Mapping[str, str]], proposals: Iterable[Mapping[str, str]], *,
              preview: bool) -> dict[tuple[str, str], list[Decided]]:
    """Every decision per ``(document_id, field)``, in the order it was applied: the last one counts."""
    out: dict[tuple[str, str], list[Decided]] = {}
    for r in corrections:
        out.setdefault((r["document_id"], r["field"]), []).append(
            Decided(r["gold_now"], r["presence_now"], "signed", r["decided_by"].strip()))
    for p in proposals:
        key = p["document_id"], p["field"]
        if p["decision"] in ("accept", "amend"):
            out.setdefault(key, []).append(
                Decided(signed.final_value(p), signed.final_code(p), "signed", p["decided_by"]))
        elif preview and not p["decision"]:
            out.setdefault(key, []).append(Decided(p["gold_now"], p["presence_now"], "preview", ""))
    return out


def _held(row: Row, field: str) -> tuple[str, str]:
    """The value and presence code of a cell; a subclass has no code."""
    if field == SUBCLASS:
        return as_cell(row.get(SUBCLASS)), ""
    return as_cell(gt(row).get(field)), presence(row).get(field, "")


def _holds(row: Row, field: str, value: str, code: str) -> bool:
    now, now_code = _held(row, field)
    same = now == value or is_blank(now) and is_blank(value)
    return same and (field == SUBCLASS or now_code == (code or POPULATED))


def _check_signatures(rows: Sequence[Row], changes: Sequence[Change], corrections: Sequence[Mapping[str, str]],
                      proposals: Sequence[Mapping[str, str]], *, preview: bool) -> str:
    """Every signed decision is applied and credited to its signer, and nothing else is applied or credited.

    An undecided cell may still change by rule, so only the proposed value is refused there. A
    rejected cell keeps the published value; a v9.4 field had none, so there its label rule decides.
    """
    by_id = {r["document_id"]: r for r in rows}
    log = {(c["document_id"], c["field"]): c for c in changes if c["top"] == (c["field"] == SUBCLASS)}
    for r in (*corrections, *proposals):
        _gate(r["document_id"] in by_id, f"{r['document_id']}/{r['field']}: a sheet names a document that is not here")
    twice = [k for k, n in Counter((p["document_id"], p["field"]) for p in proposals).items() if n > 1]
    _gate(not twice, f"the proposal sheet lists a cell twice: {twice[:3]}")

    decided = decisions(corrections, proposals, preview=preview)
    for (doc, field), known in decided.items():
        last, name, change = known[-1], f"{doc}/{field}", log.get((doc, field))
        _gate(last.basis == "preview" or bool(last.signer), f"{name}: signed by nobody")
        _gate(_holds(by_id[doc], field, last.value, last.code),
              f"{name}: the {last.basis} value {last.value[:60]!r} is not applied, "
              f"the row has {_held(by_id[doc], field)}")
        credited = {(d.basis, d.signer) for d in known if d.value == last.value}
        _gate(change is None or (change["basis"], change["signer"]) in credited,
              f"{name}: the change log does not credit the {last.basis} decision")
    for p in proposals:
        doc, field, name = p["document_id"], p["field"], f"{p['document_id']}/{p['field']}"
        if p["decision"] == "reject" and (p["gold_was"] or field not in NEW_FIELDS[by_id[doc]["expected"]]):
            _gate(_held(by_id[doc], field)[0] == p["gold_was"],
                  f"{name}: rejected, but the published value is not kept")
        elif p["decision"] == "reject" or not p["decision"] and not preview:
            _gate(not _holds(by_id[doc], field, p["gold_now"], p["presence_now"]),
                  f"{name}: {'a rejected' if p['decision'] else 'an undecided'} proposal is applied")

    n = 0
    for c in changes:
        name, basis, signer = f"{c['document_id']}/{c['field']}", c["basis"], c["signer"]
        _gate(basis in BASES, f"{name}: unknown basis {basis!r}")
        _gate(preview or basis != "preview", f"{name}: unsigned value in a release build")
        _gate((basis == "signed") == bool(signer), f"{name}: basis {basis} with signer {signer!r}")
        copied = c["rule"] in EXPERT_RULES  # a cell such a rule left blank is the rule's own finding
        _gate(copied if basis == "expert" else not copied or is_blank(c["new"]),
              f"{name}: basis {basis} for rule {c['rule']}")
        if basis == "signed":
            n += 1
            source = c["document_id"], FOLLOWS.get(c["field"], c["field"])
            _gate(any(d.signer == signer for k in {source, (c["document_id"], c["field"])} for d in decided.get(k, ())),
                  f"{name}: no sheet holds this decision")
    if preview:
        return f"PREVIEW: undecided proposals are applied; {n} signed cells trace to a signed sheet row"
    return (f"{len(decided)} signed decisions are applied, {n} changed cells carry their signatures; "
            "no undecided or rejected proposal is applied")


def _check_codes(rows: Sequence[Row]) -> str:
    for r in rows:
        doc, codes = r["document_id"], presence(r)
        problems = presence_law_problems(codes, r["expected"], r["expected_subclass"])
        _gate(not problems, f"{doc}: {problems[:2]}")
        missing = [f for f in NEW_FIELDS[r["expected"]] if f not in codes]
        _gate(not missing, f"{doc}: no presence code for {missing}")
        for f, code in codes.items():
            value = as_cell(gt(r).get(f))
            _gate(code != POPULATED or not is_blank(value), f"{doc}/{f}: populated but blank")
            _gate(code not in (ABSENT, NOT_APPLICABLE) or is_blank(value), f"{doc}/{f}: {code} but holds a value")
        refused = [f for f in repairs.refused_fields(r) if codes.get(f) == POPULATED]
        _gate(not refused, f"{doc}: the scorer refuses {refused}, coded populated")
        if r["expected"] == "contract" and r["source_corpus"] == EX10_SOURCE:
            _gate(codes["cuad_clause_labels"] != POPULATED, f"{doc}: clause labels no calibrated labeler wrote")
    return (f"{sum(len(presence(r)) for r in rows)} presence codes agree with their values; "
            "no refused label is populated")


# --- typed tables -------------------------------------------------------------------------------

_AMOUNT = re.compile(r"\$ ?([\d,]+(?:\.\d+)?)(?: (million|billion))?")
_SCALE = {None: 1, "million": 10**6, "billion": 10**9}


def _squash(text: str) -> str:
    """Text as it reads: one space per run of white space, and no invisible characters."""
    return re.sub(r"\s+", " ", re.sub(r"[\u200b-\u200d\u2060\ufeff]", "", str(text))).strip()


def evidence_shows(field: str, value: Any, texts: Sequence[str], subclass: str) -> bool:
    """Whether the quoted texts print this typed value of a v9.4 label. No quote shows nothing.

    Both sides are compared as they read (:func:`_squash`). A date or an amount is compared as printed, a list item by
    item, and a checklist item by the line after its category. ``merger_consideration`` is the
    subclass: its quote shows the clause, not the word.
    """
    quotes = [_squash(t) for t in texts]
    if not quotes:
        return False
    if field == "merger_consideration":
        return value == subclass
    if field.endswith("_date"):
        return value in [iso for iso, _ in expert_labels.printed_dates(quotes[0])]
    if field == "parent_termination_fee":
        m = _AMOUNT.fullmatch(quotes[0])
        return bool(m) and Decimal(str(value)) == Decimal(m[1].replace(",", "")) * _SCALE[m[2]]
    if field == "claim_checklist":
        return all(_squash(item.partition(": ")[2]) in quotes for item in value)
    if isinstance(value, list):
        return [_squash(v) for v in value] == quotes
    return _squash(value) == " ".join(quotes)


def _source_method(row: Row, log: Mapping[Cell, Change]) -> str:
    """How the row's source labels were made: a signed intent does not make the others ``human_annotated``."""
    c = log.get((row["document_id"], "annotation_method", True))
    return str(c["old"] if c and c["basis"] != "rule" else row["annotation_method"])


def _origin(row: Row, field: str, log: Mapping[Cell, Change], decided: Mapping[tuple[str, str], list[Decided]]) -> str:
    """The provenance a typed cell must state, from the sheets, the change log and the row.

    The sheets come first: a person who confirms a published value signs it and changes nothing.
    """
    doc, code = row["document_id"], presence(row).get(field, PENDING)
    if field != SUBCLASS and code not in (POPULATED, ABSENT):
        return ""
    if (known := decided.get((doc, field))) and known[-1].basis == "signed":
        return f"signed:{known[-1].signer}"
    if c := log.get((doc, field, field == SUBCLASS)):
        return f"{c['basis']}:{c['signer'] or c['rule']}"
    if field == SUBCLASS:
        return "source"
    if field in tables.KEYWORD_RULE_FIELDS:
        return "source:keyword_rule"
    if field == "intent" and row["expected"] != "insurance_claim":
        return f"source:{gt(row)['intent_source']}"
    return f"source:{_source_method(row, log)}"


def _check_typed_config(name: str, cls: str, by_id: Mapping[str, Row], out: Path, log: Mapping[Cell, Change],
                        decided: Mapping[tuple[str, str], list[Decided]]) -> tuple[int, int, int]:
    """One ``gt_<class>`` table against ``ground_truth``, the change log and the text.

    Returns the number of labels, of evidence spans, and of v9.4 labels their evidence prints. A cell
    a person signed (or a preview proposes) may lack evidence; a value a rule or an expert gave may not.
    """
    records, _ = tables.read_config(out, name)
    _gate(sorted(r["document_id"] for r in records) == sorted(i for i, r in by_id.items() if r["expected"] == cls),
          f"{name}: not one row per {cls}")
    cells = spans = shown = 0
    for rec in records:
        row = by_id[rec["document_id"]]
        at, codes, text = f"{name}/{rec['document_id']}", presence(row), row["doc_text"]
        _gate(all(rec[c] == row[c] for c in tables.ID_COLUMNS), f"{at}: identity differs")
        keys = {tables.COLUMN_OF.get(f, f): f for f in codes}
        missing = [c for c, f in keys.items() if codes[f] in (POPULATED, ABSENT) and c not in rec["presence"]]
        _gate(not missing, f"{name}: no column for {missing}")
        _gate(rec["provenance"][SUBCLASS] == _origin(row, SUBCLASS, log, decided),
              f"{at}/{SUBCLASS}: provenance {rec['provenance'][SUBCLASS]!r} is not what the change log says")
        for column, code in rec["presence"].items():
            f = keys.get(column, column)
            want = tables.native(cls, f, gt(row).get(f)) if codes.get(f) == POPULATED else None
            _gate(code == codes.get(f, PENDING) and rec[column] == want, f"{at}/{column}: differs from ground_truth")
            cells += code == POPULATED
            origin, evidence = _origin(row, f, log, decided), rec["evidence"][column]
            _gate(rec["provenance"][column] == origin,
                  f"{at}/{column}: provenance {rec['provenance'][column]!r}, the change log says {origin!r}")
            for s in evidence:
                spans += 1
                _gate(text[s["start"]:s["end"]] == s["text"] != "",
                      f"{at}/{column}: evidence is not the text at {s['start']}")
            if (code == POPULATED and f in V9_4_FIELDS_BY_CLASS.get(cls, ())
                    and not origin.startswith(("signed:", "preview:"))):
                shown += 1
                _gate(evidence_shows(f, want, [s["text"] for s in evidence], row[SUBCLASS]),
                      f"{at}/{column}: its evidence does not print {str(want)[:80]!r}")
    return cells, spans, shown


def _check_typed(rows: Sequence[Row], out: Path, changes: Sequence[Change],
                 decided: Mapping[tuple[str, str], list[Decided]]) -> str:
    """The parquet configs repeat the JSONL rows, and every new label is what its evidence prints."""
    want = [gt_parquet_record(r) for split in tables.SPLITS for r in rows if r["split"] == split]
    _gate(tables.read_config(out, "ground_truth")[0] == want, "ground_truth parquet differs from its JSONL")
    by_id = {r["document_id"]: r for r in rows}
    log = {(c["document_id"], c["field"], c["top"]): c for c in changes}
    counts = [_check_typed_config(name, cls, by_id, out, log, decided) for name, cls in TYPED.items()]
    cells, spans, shown = map(sum, zip(*counts, strict=True))
    return (f"{cells} typed labels equal ground_truth and state the provenance the change log gives; {spans} evidence "
            f"spans equal the text at their offsets; {shown} v9.4 labels are what their evidence prints")


def _same_records(out: Path, name: str, want: Sequence[Row]) -> int:
    """Require the config to hold exactly ``want``, in order within each split; return the row count."""
    got = tables.read_config(out, name)[0]
    want = [r for split in tables.SPLITS for r in want if r["split"] == split]
    _gate(len(got) == len(want), f"{name}: {len(got)} rows, {len(want)} expected")
    for g, w in zip(got, want):
        if g != w:
            differ = sorted(k for k in {*g, *w} if g.get(k) != w.get(k))
            raise AssertionError(f"{name}/{w['document_id']}: {differ} are not what the document and its source give")
    return len(got)


def _check_answers(rows: Sequence[Row], out: Path, maud: Iterable[Mapping[str, str]]) -> str:
    """The expert-answer configs hold every CUAD mark and every MAUD answer, and nothing else."""
    clauses = _same_records(out, "cuad_clauses", expert_labels.cuad_clause_rows(rows))
    answers = _same_records(out, "maud_answers", expert_labels.maud_answer_rows(rows, maud))
    return (f"{clauses} CUAD clauses equal the marks in ground_truth; "
            f"{answers} MAUD answers equal the pinned source files")


def _check_documents(rows: Sequence[Row], out: Path) -> str:
    want = documents.document_records(rows)
    n = _same_records(out, "documents", want)
    return (f"{n} documents rows recomputed; {sum(bool(r['near_dup_group']) for r in want)} are near-copies, "
            f"{sum(r['near_dup_across_splits'] for r in want)} of them in a group with rows in both splits")


# --- relations and the other configs ------------------------------------------------------------

def _check_relations(rows: Sequence[Row], threads: Path = email_labels.THREADS_JSON) -> str:
    """Relations are mutual, and the matter columns are those of the listed email threads and no others."""
    links: dict[str, set[str]] = {}
    for r in rows:
        targets = r.get("related_document_ids") or []
        links[r["document_id"]] = set(targets)
        _gate(bool(targets) == bool(r.get("matter_id")), f"{r['document_id']}: matter and relations disagree")
        for c in MATTER_LISTS:
            _gate(json.loads(gt(r).get(c) or "[]") == list(r.get(c) or []), f"{r['document_id']}: {c} mirror differs")
    for doc, targets in links.items():
        _gate(all(doc in links.get(t, ()) and t != doc for t in targets), f"{doc}: a relation is not mutual")

    by_id, want = {r["document_id"]: r for r in rows}, {}
    listed = json.loads(threads.read_text(encoding="utf-8"))["threads"]
    for emails in (thread["emails"] for thread in listed):
        ids = [e["document_id"] for e in emails]
        _gate(all(i in by_id for i in ids), f"{threads.name} lists an email that is not here: {ids}")
        want |= zip(ids, email_labels._thread_columns([by_id[i] for i in ids], [e["evidence"] for e in emails]),
                    strict=True)
    for r in rows:
        for c, value in want.get(r["document_id"], email_labels._NO_THREAD).items():
            now = r.get(c)
            _gate(as_cell(now) == as_cell(value) or is_blank(now) and is_blank(value),
                  f"{r['document_id']}: {c} is {now!r}, the thread list gives {value!r}")
    return (f"{len(want)} emails in {len(listed)} threads, every matter column as the thread list gives it, "
            "every relation mutual")


def _check_stage_configs(rows: Sequence[Row], out: Path, stage: Path) -> str:
    before, after = (tuple(read_jsonl(d / f"{n}.jsonl") for n in stage_configs.COLUMNS) for d in (stage, out))
    problems = stage_configs.verify(before, after, rows)
    _gate(not problems, "; ".join(problems[:3]))
    for name, part in zip(stage_configs.COLUMNS, after):
        got, schema = tables.read_config(out, name)
        _gate(tuple(schema.names) == stage_configs.COLUMNS[name], f"{name}: columns differ")
        want = [config_record(r, schema) for s in tables.SPLITS for r in part if r["split"] == s]
        _gate(got == want, f"{name}: parquet differs from its JSONL")
    return "bundles, streams and fixtures copy the revised labels and nothing else changed"


# --- definitions --------------------------------------------------------------------------------

def _check_definitions(rows: Sequence[Row], proposals: Sequence[Mapping[str, str]], *, preview: bool) -> str:
    """No label breaks its written definition, except where an undecided proposal would mend it."""
    kept = signed.broken_decisions(proposals, rows)
    _gate(not kept, f"{len(kept)} decisions leave a label that breaks its definition:\n  " + "\n  ".join(kept))
    waiting = {(p["document_id"], p["field"]) for p in proposals if not p["decision"]}
    undecided = {doc for doc, _ in waiting}
    faults = conformance.check_rows(rows)
    broken = [p for p in faults if preview or not ((p.document_id, p.field) in waiting or (
        p.document_id in undecided and p.rule in signed.CROSS_RULES))]
    _gate(not broken, f"{len(broken)} labels break their definition, e.g. {broken[:3]}")
    return f"0 labels break a checked definition that no open proposal mends ({len(faults)} wait for one)"


# --- manifest, card and changelog ---------------------------------------------------------------

def _header(folder: Path) -> list[tuple[str, str]]:
    """The ``key: value`` lines of a manifest before its sha256 table."""
    head = (folder / "manifest.txt").read_text(encoding="utf-8").split("\nsha256 ", 1)[0]
    return [(key.strip(), value.strip()) for key, _, value in (line.partition(":") for line in head.splitlines())]


def is_preview(out: Path) -> bool:
    return any(key == "labels_version" and "PREVIEW" in value for key, value in _header(out))


def _check_manifest(rows: Sequence[Row], out: Path, stage: Path) -> str:
    """The manifest header states the counts of these files, and no line of the stage's is lost or edited."""
    split, cls = Counter(r["split"] for r in rows), Counter(r["expected"] for r in rows)
    sizes = {n: len(tables.read_config(out, n)[0]) for n in tables.configs(out)}
    want = {
        "rows": f"{len(rows)} (train {split['train']}, test {split['test']})",
        "composition": ", ".join(f"{c} {n}" for c, n in sorted(cls.items())),
        "configs": "; ".join(f"{n} {k}" for n, k in sizes.items()),
    }
    got, before = _header(out), _header(stage)
    _gate([k for k, _ in got] == [k for k, _ in before], "manifest: the header lines differ from the stage's")
    for (key, value), (_, old) in zip(got, before):
        if key == "built_utc":
            continue
        if key == "labels_version":
            ok = value == LABELS_VERSION or value.startswith(f"{LABELS_VERSION} PREVIEW")
        elif key == "revision":
            ok = value.startswith(f"{LABELS_VERSION} ") and value != old
        else:
            ok = value == want.get(key, old)
        _gate(ok, f"manifest: {key} is {value[:80]!r}" + (f", counted {want[key]!r}" if key in want else ""))
    for name, info in tables.dataset_infos(out).items():
        told = json.loads((out / "parquet" / name / "dataset_info.json").read_text(encoding="utf-8"))
        _gate(told == info, f"{name}: dataset_info.json does not describe its parquet files")
    return f"the header counts and {len(sizes)} dataset_info.json files match the parquet"


def _check_card(rows: Sequence[Row], out: Path) -> str:
    """The card's class and config tables state the counts of these files; the changelog keeps every older entry."""
    card = (out / "README.md").read_text(encoding="utf-8")
    counts = {name: Counter(r["split"] for r in tables.read_config(out, name)[0]) for name in tables.configs(out)}
    for r in rows:
        counts.setdefault(r["expected"], Counter())[r["split"]] += 1
    for name, n in counts.items():
        told = re.findall(rf"^\| `{name}` \| ([\d,]+) \| ([\d,]+) \|", card, re.MULTILINE)
        want = f"{n['train']:,}", f"{n['test']:,}"
        _gate(told[:1] == [want], f"README.md: {name} has {want} train and test rows, the card says {told[:1]}")

    log = (out / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    older = [line for line in CHANGELOG_BASE.read_text(encoding="utf-8").splitlines() if line.startswith("## ")]
    lost = [line for line in older if line not in log]
    _gate(not lost, f"CHANGELOG.md: no entry {lost[:3]}")
    _gate(any(line.startswith(f"## [{LABELS_VERSION}] - ") for line in log),
          f"CHANGELOG.md: no entry for {LABELS_VERSION}")
    return (f"the card states the counts of {len(counts)} classes and configs; "
            f"the changelog keeps {len(older)} older headings")


def release_date(changelog: str) -> str:
    """The date of the v9.4 heading, ``## [v9.4] - YYYY-MM-DD``; ``""`` while it has none."""
    m = re.search(rf"^## \[{re.escape(LABELS_VERSION)}\] - (\d{{4}}-\d\d-\d\d)$", changelog, re.MULTILINE)
    try:
        return date.fromisoformat(m[1]).isoformat() if m else ""
    except ValueError:
        return ""


def _blocking(proposals: Sequence[Mapping[str, str]], changelog: str, *, preview: bool) -> list[str]:
    """What a person must still do before this build may be published."""
    waiting = signed.open_proposals(proposals)
    return [why for why, holds in (
        ("preview build", preview),
        (f"{waiting} label proposals undecided", waiting),
        (f"CHANGELOG.md has no '## [{LABELS_VERSION}] - YYYY-MM-DD' heading: build with --release-date",
         not release_date(changelog))) if holds]


def verify_release_stage(out: Path, stage: Path = STAGE_DIR) -> dict[str, Any]:
    """``{"gates": {name: verdict}, "publish_ready": bool, "blocking": [...]}``. Raise on a broken gate."""
    out = Path(out)
    base, rows = read_stage(stage), read_jsonl(out / "ground_truth_hardened.jsonl")
    changes, proposals = read_jsonl(out / LABEL_CHANGES), signed.load_proposals()
    corrections, preview = signed._read(signed.CORRECTIONS_CSV), is_preview(out)
    report = json.loads(report_path(out).read_text(encoding="utf-8"))
    _gate(report.get("decisions_digest") == signed.decisions_digest(proposals),
          f"the decisions in {signed.PROPOSALS_CSV.name} changed after this build: build again")
    gates = {
        "1_rows": _check_rows(rows, base, out, stage),
        "2_change_log": _check_changes(rows, base, changes),
        "3_signatures": _check_signatures(rows, changes, corrections, proposals, preview=preview),
        "4_codes": _check_codes(rows),
        "5_typed_and_evidence": _check_typed(rows, out, changes, decisions(corrections, proposals, preview=preview)),
        "6_relations": _check_relations(rows),
        "7_stage_configs": _check_stage_configs(rows, out, stage),
    }
    findings = release_verify.check_invariants(out)
    _gate(not findings, "; ".join(map(str, findings[:5])))
    gates["8_release_invariants"] = (
        f"{len(release_verify.INVARIANTS)} checks every Hub release must pass, manifest included")

    _gate(tables.content_digest(out) == report["content_digest"], "the report was not written for these files")
    _gate(bool(report["preview"]) == preview, "the manifest and the report disagree on whether this is a preview")
    gates["9_content_digest"] = report["content_digest"]
    gates["10_definitions"] = _check_definitions(rows, proposals, preview=preview)
    by_basis = Counter(c["basis"] for c in changes)
    gates["11_decisions"] = (f"{signed.open_proposals(proposals)} of {len(proposals)} proposals undecided; "
                             f"changed cells by basis {dict(sorted(by_basis.items()))}")
    maud = (r for part in ("train", "dev", "test") for r in sources.read_csv(f"maud_{part}.csv"))
    gates["12_expert_answers"] = _check_answers(rows, out, maud)
    gates["13_documents"] = _check_documents(rows, out)
    gates["14_manifest_and_card"] = f"{_check_manifest(rows, out, stage)}; {_check_card(rows, out)}"
    blocking = _blocking(proposals, (out / "CHANGELOG.md").read_text(encoding="utf-8"), preview=preview)
    return {"gates": gates, "publish_ready": not blocking, "blocking": blocking}
