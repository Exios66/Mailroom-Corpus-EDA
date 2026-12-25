"""The v9.4 card and changelog: every count comes from the rows, and the claims beside them hold."""
from __future__ import annotations

import csv
import json
import re
import shutil
from collections import Counter

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from mailroom_eda.config import DATA_DIR, ROOT
from mailroom_eda.release_verify import CONFIGS as RELEASE_CONFIGS
from mailroom_eda.release_verify import EXTRA_CONFIGS, card_splits
from mailroom_eda.v9_4 import card
from mailroom_eda.v9_4.core import ABSENT, NOT_APPLICABLE, PENDING, POPULATED, Edits

STAGE = DATA_DIR / "v9_4" / "stage"
CHANGELOG = ROOT / "docs" / "dataset-cards" / "mailroom-dataset-CHANGELOG.md"
BASE_LOG = """# Changelog

Pin one with `load_dataset(..., revision="v9.3")`.

## [Unreleased]

### Planned for v10 (major)
- Typed configs (`gt_contract`, `gt_merger_agreement`).
- New `cuad_clauses` and `maud_answers` configs.
- Something still planned.

### Staged as v9.4 (the dedup release)
- 10 duplicates removed.

#### Fixed
- 2,100 cells.

## [v9.3.1] - 2026-12-06

Old entry.

[Unreleased]: https://example.org/main
"""


def make(n, cls, corpus, *, split="train", sub="a", text="", codes=None, **over):
    fields = {"gt_presence": json.dumps(codes or {"intent": NOT_APPLICABLE}),
              **{f: "x" for f, c in (codes or {}).items() if c == POPULATED}, **over.pop("fields", {})}
    row = {"document_id": f"DOC-{n:02d}", "filename": f"{n}.txt", "split": split, "expected": cls,
           "expected_subclass": sub, "doc_text": text or f"{cls} words", "source_corpus": corpus,
           "annotation_method": "heuristic", "annotation_model": "", "annotation_reviewer": "", "prompt": "",
           "matter_id": "", "review_expected": "false", "retry_expected": "false", "gt_fields": fields}
    return {**row, **over}


def rows():
    """One row per source in train, and emails from every kind of labeler."""
    out = [make(i, cls, corpus) for i, (cls, corpus) in enumerate(card.SOURCES)]
    for r in out:
        if r["expected"] == "insurance_claim":
            r["annotation_method"] = "synthetic"
        if r["source_corpus"] in ("theatticusproject/cuad", "maud"):
            r["annotation_method"] = "source_native"
    enron = "Lucius-Morningstar/enron-correspondence-dedup"
    for i, (method, source) in enumerate((("human_annotated", "manual"), ("human_annotated", "manual"),
                                          ("llm_zero_shot", "llm_zero_shot"), ("verified_join", "aeslc_join"))):
        out.append(make(20 + i, "correspondence", enron, split="test" if i == 0 else "train",
                        codes={"intent": POPULATED, "subject_matter": PENDING}, annotation_method=method,
                        annotation_model="" if source == "manual" else "some-model",
                        fields={"intent": "notice" if i else "update", "intent_source": source}))
    return out


def stage(root, *, configs=card.CONFIGS):
    """A release folder: every config as parquet and the JSONL files the facts read."""
    for c in configs:
        for s, n in (("train", 3), ("test", 2)):
            (root / "parquet" / c / s).mkdir(parents=True)
            table = pa.table({"document_id": [f"DOC-{i}" for i in range(n)], "excerpt_found": [i > 3 - n for i in range(n)]})
            pq.write_table(table, root / "parquet" / c / s / f"{s}-00000-of-00001.parquet")
    bundle = {"matter_id": "M-1", "group_id": "G-1", "doc_text": "Matter: M-1", "synthetic": "true",
              "related_document_ids": ["DOC-1"]}
    fixture = {"document_id": "DOC-9", "annotation_method": "synthetic", "review_expected": "true", "retry_expected": "false"}
    group = {"kind": "exact", "removed": ["gone.txt", "gone2.txt"], "members": [
        {"filename": "gone.txt", "split": "test"}, {"filename": "gone2.txt", "split": "test"},
        {"filename": "kept.txt", "split": "train"}]}
    for name, records in (("bundles", [bundle, {**bundle, "doc_text": "real", "synthetic": None}]),
                          ("streams", [{**bundle, "stream_role": "distractor"}]), ("fixtures", [fixture]),
                          ("dedup_removed", [group, {**group, "removed": ["gone.txt"], "kind": "near_duplicate_test_drop"}])):
        (root / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return root


def proposal(**over):
    return {"document_id": "DOC-1", "doc_class": "contract", "field": "expected_subclass", "split": "train", "gold_was": "",
            "decision": "", "amended_value": "", "decided_by": "",
            **over}


def facts_of(tmp_path, edits=None, **over):
    return card.card_facts(edits or Edits(rows()), stage(tmp_path), **{"proposals": [], "near_dups": {}, **over})


# --- no number is typed by hand -----------------------------------------------------------------

#: Numbers that are names or rules, not counts of this dataset.
_NAMES = (
    r"```.*?```", r"`[^`]*`", r"https?://[^\s)]+", r"\bv\d+(?:\.\d+)*", r"arXiv:\d+\.\d+", r"CC BY 4\.0", r"EX-10",
    r"S-1 and 8-K", r"Apache-2\.0", r"sha256", r"Exios66",
    r"(?:et al\.|Yang|Datasets and Benchmarks|EMNLP|ECML|ACL), \d{4}")
NAMES = re.compile("|".join(_NAMES), re.DOTALL)
NUMBER = re.compile(r"\d[\d,.]*\d|\d")
SPELLED = re.compile(r"\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|dozen|\w+teen|\w+ty-\w+|hundred"
                     r"|thousand)\b", re.IGNORECASE)


def shifted(value, step):
    """``value`` with every count in it made larger, each by another amount, order and zeros kept."""
    if isinstance(value, bool) or not isinstance(value, (int, dict, list)):
        return value
    if isinstance(value, int):
        return value and value * 10**6 + next(step)
    if isinstance(value, dict):
        return {k: shifted(v, step) for k, v in value.items()}
    return [shifted(v, step) for v in value]


def typed_numbers(render, facts):
    """Lines of ``render(facts)`` holding a number that does not follow the facts."""
    texts = [NAMES.sub(" ", render(shifted(facts, iter(range(10**6)))) if move else render(facts)) for move in (0, 1)]
    a, b = (t.split("---\n", 2)[-1].splitlines() for t in texts)
    assert len(a) == len(b)
    out = [x for x, y in zip(a, b, strict=True)
           if any(m == n != "0" for m, n in zip(NUMBER.findall(x), NUMBER.findall(y), strict=True))]
    return out + [x for x in a if SPELLED.search(x)]


def busy_facts(tmp_path, **over):
    """Facts that make every optional sentence of the card appear."""
    edits = Edits(rows())
    mail = edits.by_id["DOC-20"]
    how = {"rule": "r", "reason": "why"}
    edits.set(mail, "sender", "words", spans=[(0, 5)], **how)
    edits.set(edits.by_id["DOC-22"], "intent", "request", basis="signed", signer="AB", **how)
    edits.set(edits.by_id["DOC-23"], "intent", "", PENDING, **how)
    mail["metadata"] = {"date": "2001-05-02T01:00:00+00:00"}
    edits.set(mail, "communication_date", "2001-05-01", **how)
    for r in edits.rows:
        if r["expected"] == "insurance_claim":
            edits.set(r, "damages_description", "a summary", **how)
        if r["expected"] == "corporate_record":
            edits.set(r, "entity_name", "Nowhere Inc.", **how)
            edits.set(r, "keywords", ["bylaws"], **how)
    return facts_of(tmp_path, edits, proposals=[proposal(), proposal(split="test", field="intent")], **over)


def test_every_number_on_the_card_and_in_the_changelog_follows_the_facts(tmp_path):
    facts = busy_facts(tmp_path)
    assert typed_numbers(card.render_card, facts) == []
    assert typed_numbers(card._changelog_entry, facts) == []
    preview = {**facts, "preview": True, "unsigned": 3}
    assert typed_numbers(card.render_card, preview) == []
    decided = {**facts, "proposals": {**facts["proposals"], "open": 0, "accepted": 4, "amended": 3, "rejected": 2}}
    assert typed_numbers(card._proposals, decided) == []


@pytest.mark.parametrize("typed", ["1,539 cells were signed.", "There are five classes."])
def test_the_scan_sees_a_typed_count(tmp_path, monkeypatch, typed):
    monkeypatch.setattr(card, "_CITATION", card._CITATION + "\n\n" + typed)
    assert typed_numbers(card.render_card, busy_facts(tmp_path)) == [typed]


# --- the facts ----------------------------------------------------------------------------------

def test_counts_of_rows_configs_and_duplicates(tmp_path):
    facts = facts_of(tmp_path)
    n = len(rows())
    assert facts["rows"] == {"all": n, "train": n - 1, "test": 1}
    assert facts["base_rows"] == {"all": n + 3, "train": n - 1, "test": 4}
    assert facts["removed"] == {"all": 3, "exact": 2, "near": 1}
    assert facts["configs"]["blind"] == {"train": 3, "test": 2, "columns": ["document_id", "excerpt_found"]}
    assert facts["excerpts"] == {"answers": 5, "missing": 3, "cut": 1}  # DOC-0 lacks both, DOC-1 one of two
    assert facts["uncoded"] == ["intent_source"]
    assert facts["strata_counts"] == {"all": 5, "none": 4, "few": 1, "threshold": 10}
    assert facts["source_counts"] == {"all": 8, "one_class": 7, "classes": 5} and facts["shared_sources"] == ["sec_edgar"]
    assert facts["plumbing"]["bundles"] == {"rows": 2, "made_up": 1, "matters": 1, "distractors": 0, "printed": 1}
    assert facts["plumbing"]["fixtures"] == {"rows": 1, "review": 1, "retry": 0}


def test_a_joined_intent_is_a_model_label_not_a_human_one(tmp_path):
    text = card.render_card(facts_of(tmp_path))
    assert "Of 4 intents, 2 come from a person and 2 from a language model (`some-model`)" in text
    assert "`verified_join` rows (1 in v9.3.1) as gold. They are not." in text


def test_a_joined_intent_a_person_signed_later_still_counts_as_joined_before(tmp_path):
    edits = Edits(rows())
    edits.set_top(edits.by_id["DOC-23"], "annotation_method", "human_annotated", rule="r", reason="why")
    facts = facts_of(tmp_path, edits)
    assert facts["methods"]["verified_join"] == 0 and facts["base_joined"] == 1


def test_coverage_compares_the_base_with_now_and_names_the_origin(tmp_path):
    edits = Edits(rows())
    how = {"rule": "r", "reason": "why"}
    a, b, c, d = (edits.by_id[f"DOC-{i}"] for i in (20, 21, 22, 23))
    edits.set(a, "sender", "words", spans=[(0, 5)], **how)       # first label of a field
    edits.set(b, "sender", "", ABSENT, **how)                    # blank to blank: only a code
    edits.set(b, "intent", "", PENDING, **how)                   # cleared
    edits.set(c, "intent", "other", **how)                       # set twice, one change
    edits.set(c, "intent", "request", basis="signed", signer="AB", **how)
    edits.set(d, "subject_matter", "[]", ABSENT, **how)          # an empty list is no value either
    edits.set_top(d, "expected_subclass", "b", **how)
    edits.set_meta(c, "intent_status", "manual", **how)
    facts = facts_of(tmp_path, edits)
    mail = facts["coverage"]["correspondence"]
    # the fifth email has no code for a sender
    assert mail["sender"] == {"before": 0, "now": 1, "test": 1, "absent": 1, "unlabeled": 3, "origins": {"rule": 1}}
    assert mail["intent"] == {"before": 4, "now": 3, "test": 1, "absent": 0, "unlabeled": 1,
                              "origins": {"person": 1, "signed": 1, "model": 1}}
    assert "intent_status" not in mail
    changes = facts["changes"]
    assert {k: changes[k] for k in ("labels", "filled", "changed", "cleared", "recoded", "other")} == {
        "labels": 6, "filled": 1, "changed": 2, "cleared": 1, "recoded": 2, "other": 1}
    assert (changes["documents"], changes["test"], changes["basis"]) == (4, 1, {"rule": 5, "signed": 1})
    assert facts["evidence"] == 1
    text = card.render_card(facts)
    assert "starts scoring them: `correspondence`: `sender`." in text
    assert re.search(r"Fields with fewer labels than before[^\n]*: `correspondence`: `intent`\.", text)


def test_subject_and_keywords_of_an_email_are_a_persons_only_where_the_row_says_so(tmp_path):
    """Prose on a hand-labeled row is no rule's, and an unsigned intent beside it changes nothing about it."""
    edits = Edits(rows())
    how = {"rule": "r", "reason": "why"}
    for doc in ("DOC-21", "DOC-22"):
        fields = edits.by_id[doc]["gt_fields"]
        fields.update(subject_matter="Ann asks Bob", gt_presence=json.dumps({"intent": POPULATED, "subject_matter": POPULATED}))
    edits.set(edits.by_id["DOC-21"], "intent", "request", basis="preview", **how)
    edits.set_meta(edits.by_id["DOC-21"], "intent_source", "preview_unsigned", basis="preview", **how)
    mail = facts_of(tmp_path, edits)["coverage"]["correspondence"]
    assert mail["subject_matter"]["origins"] == {"person": 1, "rule": 1}
    assert mail["intent"]["origins"] == {"person": 1, "model": 2, "unsigned": 1}


def test_labels_to_read_with_care_are_counted(tmp_path):
    edits = Edits(rows())
    how = {"rule": "r", "reason": "why"}
    claims = [r for r in edits.rows if r["expected"] == "insurance_claim"]
    edits.set(claims[0], "damages_description", "Insurance_Claim\n words", **how)  # printed, but for case and spacing
    for claim in claims[1:3]:
        edits.set(claim, "damages_description", "a summary", **how)
    for doc, day in (("DOC-20", "2001-05-01"), ("DOC-21", "2001-05-01"), ("DOC-22", "2001-05-02")):
        edits.by_id[doc]["metadata"] = {"date": "2001-05-02T01:00:00+00:00"}
        edits.set(edits.by_id[doc], "communication_date", day, **how)
    limits = facts_of(tmp_path, edits)["limits"]
    assert (limits["claims_described"], limits["emails_other_day"]) == (2, 2)


def test_a_merger_labeled_other_without_an_expert_answer_is_not_expert(tmp_path):
    edits = Edits(rows())
    assert facts_of(tmp_path / "a", edits)["coverage"]["merger_agreement"]["expected_subclass"]["origins"] == {"fallback": 1}
    row = next(r for r in edits.rows if r["source_corpus"] == "maud")
    row["gt_fields"]["maud_clause_labels"] = '{"Type of Consideration": {"answer": "All Cash"}}'
    assert facts_of(tmp_path / "b", edits)["coverage"]["merger_agreement"]["expected_subclass"]["origins"] == {"expert": 1}


def test_a_merger_subclass_a_person_confirmed_is_theirs(tmp_path):
    edits = Edits(rows())
    row = next(r for r in edits.rows if r["source_corpus"] == "maud")
    edits.provenance[row["document_id"], "expected_subclass"] = "kept:AB"
    facts = facts_of(tmp_path, edits)
    assert facts["coverage"]["merger_agreement"]["expected_subclass"]["origins"] == {"signed": 1}
    assert facts["fallback"] == {"all": 0, "test": 0}


def test_a_decided_merger_consideration_decides_the_equal_subclass(tmp_path):
    edits = Edits(rows())
    row = next(r for r in edits.rows if r["source_corpus"] == "maud")
    edits.set(row, "merger_consideration", row["expected_subclass"], rule="r", reason="why", basis="signed", signer="AB")
    assert facts_of(tmp_path, edits)["coverage"]["merger_agreement"]["expected_subclass"]["origins"] == {"signed": 1}


def test_a_vague_loss_day_is_one_the_form_line_does_not_print():
    def claim(line, day="2025-01-03", sub="property"):
        return {"doc_text": f"Claim\n{line}\n", "expected_subclass": sub, "gt_fields": {"date_of_loss": day}}

    assert card._vague_loss_day(claim("Date of Loss: early January 2025"))
    assert not card._vague_loss_day(claim("Date of Loss: approximately January 3, 2025"))
    assert not card._vague_loss_day(claim("**Date of Loss:** 2025-01-03 or later"))
    assert not card._vague_loss_day(claim("Date of Loss: early January 2025", sub="auto"))


def test_spans_that_overlap_and_columns_that_never_change_are_named(tmp_path):
    root = stage(tmp_path)
    spans = pa.table({"document_id": ["A", "A", "A", "B"], "category": ["x", "x", "y", "x"],
                      "start": [0, 5, 5, 0], "end": [9, 12, 6, 3]})
    pq.write_table(spans, root / "parquet" / "cuad_clauses" / "train" / "train-00000-of-00001.parquet")
    assert card._marks(root) == {"spans": 4, "overlap": 1}
    same = pa.table({"document_id": ["A"], "prompt": [""]})
    for s in ("train", "test"):
        pq.write_table(same, root / "parquet" / "ground_truth" / s / f"{s}-00000-of-00001.parquet")
    assert card._constant_columns(root) == ["document_id", "prompt"]


def test_a_preview_is_not_cited_as_the_release(tmp_path):
    facts = facts_of(tmp_path)
    assert "version      = {v9.4}" in card.render_card(facts)
    assert "version      = {v9.4 preview, not a release}" in card.render_card({**facts, "preview": True})


def test_personal_data_is_counted_and_never_located(tmp_path):
    edits = Edits(rows())
    edits.by_id["DOC-21"]["doc_text"] = "Call 713-555-0100, mail a@b.com. Password: hunter2"
    facts = facts_of(tmp_path, edits)
    assert [facts["limits"][f"emails_{k}"] for k in ("phone", "address", "password")] == [1, 1, 1]
    for text in (card.render_card(facts), card.render_changelog(BASE_LOG, facts), json.dumps(facts)):
        assert "DOC-21" not in text and "21.txt" not in text and "hunter2" not in text


def test_near_copies_across_the_split(tmp_path):
    facts = facts_of(tmp_path, near_dups={"DOC-20": "A", "DOC-21": "A", "DOC-22": "B", "DOC-23": "B"})
    assert (facts["limits"]["near_dup_rows"], facts["limits"]["near_dup_test"], facts["near_dup_groups"]) == (4, 1, 2)


def test_near_copies_and_proposals_are_looked_up_when_not_passed(tmp_path, monkeypatch):
    from mailroom_eda.v9_4 import documents, signed

    monkeypatch.setattr(documents, "near_dup_groups", lambda rs: {str(r["document_id"]): "A" for r in rs[:2]})
    monkeypatch.setattr(signed, "load_proposals", lambda: [proposal()])
    facts = card.card_facts(Edits(rows()), stage(tmp_path))
    assert facts["limits"]["near_dup_rows"] == 2 and facts["proposals"]["open"] == 1


def test_word_counts_separate_what_words_separate():
    train = [(["cat"], "a"), (["cat", "cat"], "a"), (["dog"], "b")]
    assert card._naive_bayes(train, [(["dog"], "b"), (["cat"], "a"), (["dog"], "a")]) == 2


# --- what the card must refuse ------------------------------------------------------------------

@pytest.mark.parametrize(("column", "value", "match"), [
    ("source_corpus", "new", "no line for source"), ("annotation_method", "vibes", "no line for annotation_method")])
def test_rows_the_card_has_no_line_for(tmp_path, column, value, match):
    edits = Edits(rows())
    edits.rows[0][column] = value
    with pytest.raises(ValueError, match=match):
        facts_of(tmp_path, edits)


def test_an_unknown_intent_source_or_config_is_refused(tmp_path):
    edits = Edits(rows())
    edits.by_id["DOC-20"]["gt_fields"]["intent_source"] = "guess"
    with pytest.raises(ValueError, match="no line for intent_source"):
        facts_of(tmp_path / "a", edits)
    with pytest.raises(ValueError, match="no line for config"):
        card.card_facts(Edits(rows()), stage(tmp_path / "b", configs=[*card.CONFIGS, "surprise"]), proposals=[],
                        near_dups={})


@pytest.mark.parametrize(("doc", "column", "value", "match"), [
    ("DOC-23", "annotation_model", "", "names no labeling model"),
    ("DOC-05", "annotation_reviewer", "human", "human reviewer")])
def test_a_sentence_the_rows_contradict_is_refused(tmp_path, doc, column, value, match):
    edits = Edits(rows())
    edits.by_id[doc][column] = value
    with pytest.raises(ValueError, match=match):
        facts_of(tmp_path, edits)


def test_label_cells_the_card_calls_clean_are_checked(tmp_path):
    for name, fields, match in (("a", {"sentiment_label": "nan"}, "placeholder nan"),
                                ("b", {"intent_source": "heuristic"}, "heuristic intent")):
        edits = Edits(rows())
        edits.by_id["DOC-20"]["gt_fields"].update(fields)
        with pytest.raises(ValueError, match=match):
            facts_of(tmp_path / name, edits)
    edits = Edits(rows())
    corporate = next(r for r in edits.rows if r["expected"] == "corporate_record")
    edits.rows.append({**corporate, "gt_fields": {**corporate["gt_fields"], "record_type": "bylaws"}})
    with pytest.raises(ValueError, match="record_type does not follow"):
        facts_of(tmp_path / "d", edits)
    edits = Edits(rows())
    edits.by_id["DOC-00"]["gt_fields"]["keywords"] = '["supply"]'
    with pytest.raises(ValueError, match="a contract holds an intent"):
        facts_of(tmp_path / "e", edits)
    root = stage(tmp_path / "c")
    (root / "bundles.jsonl").write_text(json.dumps({"related_document_ids": ["a.pdf"], "doc_text": ""}) + "\n")
    with pytest.raises(ValueError, match="by filename"):
        card.card_facts(Edits(rows()), root, proposals=[], near_dups={})


def test_a_config_that_is_not_staged_is_refused(tmp_path):
    root = stage(tmp_path, configs=[c for c in card.CONFIGS if c != "blind"])
    with pytest.raises(ValueError, match="not staged: \\['blind'\\]"):
        card.render_card(card.card_facts(Edits(rows()), root, proposals=[], near_dups={}))


# --- header, quick start, proposals -------------------------------------------------------------

def test_yaml_header_names_every_config_and_its_files(tmp_path):
    (tmp_path / "README.md").write_text(card.render_card(facts_of(tmp_path)), encoding="utf-8")
    splits = card_splits(tmp_path)
    assert set(splits) == set(RELEASE_CONFIGS) | set(EXTRA_CONFIGS)
    assert all(by == {s: [f"parquet/{c}/{s}/*"] for s in ("train", "test")} for c, by in splits.items())
    head = yaml.safe_load((tmp_path / "README.md").read_text(encoding="utf-8").split("---\n")[1])
    assert (head["license"], head["license_name"]) == ("other", "mixed-per-source") and "dataset_info" not in head
    metadata = pytest.importorskip("datasets.utils.metadata")
    configs = metadata.MetadataConfigs({c["config_name"]: {"data_files": c["data_files"]} for c in head["configs"]})
    assert configs.get_default_config_name() == "default"


def test_dataset_info_comes_from_the_caller_and_must_fit(tmp_path):
    facts = facts_of(tmp_path)
    info = {c: {"features": [{"name": "document_id", "dtype": "string"}],
                "splits": [{"name": "train", "num_examples": 3}, {"name": "test", "num_examples": 2}]}
            for c in reversed(card.CONFIGS)}
    head = yaml.safe_load(card.render_card(facts, info).split("---\n")[1])
    assert head["dataset_info"] == [{"config_name": c, **info[c]} for c in card.CONFIGS]
    with pytest.raises(ValueError, match="differ on configs \\['blind'\\]"):
        card.render_card(facts, {c: i for c, i in info.items() if c != "blind"})
    info["blind"]["splits"][0]["num_examples"] = 4
    with pytest.raises(ValueError, match="says blind has"):
        card.render_card(facts, info)


def test_a_release_folder_with_this_header_loads(tmp_path):
    """``dataset_info.json`` holds features as a dict; the YAML header needs the Hub's list form."""
    datasets = pytest.importorskip("datasets")
    facts = facts_of(tmp_path)
    table = pa.table({"document_id": ["DOC-1"], "evidence": [{"sender": [{"start": 0, "text": "Ann"}]}]})
    for s in ("train", "test"):
        pq.write_table(table, tmp_path / "parquet" / "gt_correspondence" / s / f"{s}-00000-of-00001.parquet")
    info = {c: {"features": datasets.Features.from_arrow_schema(
        pq.read_schema(tmp_path / "parquet" / c / "train" / "train-00000-of-00001.parquet")).to_dict()}
            for c in card.CONFIGS}
    (tmp_path / "README.md").write_text(card.render_card(facts, info), encoding="utf-8")
    cache = str(tmp_path / "cache")
    got = datasets.load_dataset(str(tmp_path), "gt_correspondence", cache_dir=cache)
    assert got["test"][0] == table.to_pylist()[0]
    assert datasets.load_dataset(str(tmp_path), "blind", cache_dir=cache)["train"].num_rows == 3


def test_quick_start_runs_and_gives_the_model_only_the_text(tmp_path, monkeypatch):
    text = card.render_card(facts_of(tmp_path))
    code = re.search(r"## Quick start\n\n```python\n(.*?)```", text, re.DOTALL)[1]
    docs = {"blind": [{"document_id": "DOC-1", "doc_text": "t"}],
            "ground_truth": [{"document_id": "DOC-1", "gt_fields": json.dumps(
                {"intent": "old", "sender": "Ann", "gt_presence": json.dumps({"intent": PENDING, "sender": POPULATED})})}]}
    datasets = pytest.importorskip("datasets")
    monkeypatch.setattr(datasets, "load_dataset", lambda repo, name, revision: {"test": docs[name]})
    seen = []
    scope = {"my_model": seen.append}
    exec(code, scope)  # noqa: S102 - our own text, run as a reader would
    assert seen == ["t"] and scope["truth"] == {"sender": "Ann"}
    assert "prompt" not in code and "filename" not in code


def test_unsigned_proposals_are_said_to_be_left_out(tmp_path):
    text = card.render_card(facts_of(tmp_path, proposals=[proposal(), proposal(split="test", decision="accept")]))
    assert "2 proposals (1 in test) are signed by nobody, so they are not in the labels" in text
    assert "contract `expected_subclass` 2" in text and "[!WARNING]" not in text
    done = [proposal(decision="accept", decided_by="AB"), proposal(decision="reject", decided_by="AB")]
    text = card.render_card(facts_of(tmp_path / "b", proposals=done))
    assert "1 accepted and now in the labels, 1 rejected" in text and "signed by nobody" not in text
    done.append(proposal(decision="amend", amended_value="Hosting", decided_by="AB"))
    assert "1 given another value by that person, 1 rejected" in card.render_card(facts_of(tmp_path / "c", proposals=done))
    done[-1]["gold_was"] = "Hosting"
    assert "1 confirmed as published, 1 rejected" in card.render_card(facts_of(tmp_path / "d", proposals=done))


def test_a_preview_warns_before_anything_else(tmp_path):
    edits = Edits(rows())
    edits.set(edits.by_id["DOC-20"], "intent", "request", rule="p", reason="r", basis="preview")
    with pytest.raises(ValueError, match="this is a preview build"):
        facts_of(tmp_path / "a", edits, preview=False)
    facts = facts_of(tmp_path / "b", edits, proposals=[proposal()])
    text = card.render_card(facts)
    body = text.split("---\n", 2)[2].lstrip()
    assert body.startswith("> [!WARNING]\n> **This is a preview build, not a release.") and "1 of its label cells" in body
    assert "not a release" in yaml.safe_load(text.split("---\n")[1])["pretty_name"]
    assert "are not in the labels" not in text and "/tree/v9.4" not in text and 'revision="v9.4"' not in text
    log = card.render_changelog(BASE_LOG, facts)
    assert "## [v9.4] - preview, not released" in log and "/tree/v9.4" not in log


# --- changelog ----------------------------------------------------------------------------------

def test_changelog_takes_the_staged_note_out_and_keeps_the_rest(tmp_path):
    facts = facts_of(tmp_path, release_date="2027-01-02")
    log = card.render_changelog(BASE_LOG, facts)
    order = [log.index(x) for x in ("## [Unreleased]", "- Something still planned.", "## [v9.4] - 2027-01-02",
                                    "## [v9.3.1] - 2026-12-06\n\nOld entry.")]
    assert order == sorted(order)
    assert "Staged as v9.4" not in log and "2,100 cells" not in log and "- Typed configs" not in log
    assert "[v9.4]: https://huggingface.co/datasets/" in log and 'revision="v9.4"' in log
    assert "Scores on v9.3.1 and v9.4 are not comparable." in log
    with pytest.raises(ValueError, match="already has a v9.4 entry"):
        card.render_changelog(log, facts)
    with pytest.raises(ValueError, match="no Unreleased section"):
        card.render_changelog("# Changelog\n", facts)


def test_the_real_changelog_keeps_every_published_entry(tmp_path):
    base = CHANGELOG.read_text(encoding="utf-8")
    log = card.render_changelog(base, facts_of(tmp_path))
    start = base.index("## [v9.3.1]")
    assert log[log.index("## [v9.3.1]"):].replace(f"[v9.4]: {card.HUB}/tree/v9.4\n", "") == base[start:]
    assert log.count("\n## [v9.4]") == 1 and "Blind `default` config reduced" in log


# --- the real stage -----------------------------------------------------------------------------

@pytest.mark.skipif(not (STAGE / "ground_truth_hardened.jsonl").is_file(), reason="data/v9_4/stage not built")
def test_facts_of_the_real_stage(tmp_path):
    """The dedup stage with only the repairs without which the card would not be true."""
    from mailroom_eda.v9_4 import repairs, stage_configs

    def read(name):
        return [json.loads(x) for x in (STAGE / f"{name}.jsonl").read_text(encoding="utf-8").split("\n") if x]

    edits = Edits(read("ground_truth_hardened"))
    before = Counter(r["gt_fields"]["intent_source"] for r in edits.rows if r["expected"] == "correspondence")
    repairs.recode_refused(edits)
    repairs.fix_provenance(edits)
    names = ("bundles", "streams", "fixtures")
    for name, records in zip(names, stage_configs.revise(*map(read, names), edits.rows), strict=True):
        (tmp_path / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    shutil.copy(STAGE / "dedup_removed.jsonl", tmp_path)
    shutil.copytree(STAGE / "parquet", tmp_path / "parquet")
    with (ROOT / "docs/reports/audits/v9_4_label_proposals.csv").open(encoding="utf-8", newline="") as fh:
        sheet = list(csv.DictReader(fh))
    facts = card.card_facts(edits, tmp_path, proposals=sheet, near_dups={})

    assert facts["rows"] == {"all": 3292, "train": 2971, "test": 321}
    assert facts["base_rows"] == {"all": 3302, "train": 2979, "test": 323}
    assert facts["removed"] == {"all": 10, "exact": 9, "near": 1}
    assert facts["strata_counts"] == {"all": 55, "none": 10, "few": 36, "threshold": 10}
    # 96 human intents, not 258: the 162 joined ones are a model's, and a heuristic one is no label
    origins = facts["coverage"]["correspondence"]["intent"]["origins"]
    assert origins == {"person": 96, "model": 799} == {"person": before["manual"],
                                                       "model": before["llm_zero_shot"] + before["aeslc_join"]}
    # the prose on those 96 rows is not a rule's; the templates on the other 904 are no labels
    assert facts["coverage"]["correspondence"]["keywords"]["origins"] == {"person": 96}
    assert facts["coverage"]["correspondence"]["subject_matter"]["origins"] == {"person": 96}
    assert facts["base_joined"] == 162 and facts["models"] == ["deepseek-chat"]
    assert facts["coverage"]["merger_agreement"]["expected_subclass"]["origins"] == {"expert": 95, "fallback": 56}
    limits = facts["limits"]
    assert (limits["emails_phone"], limits["emails_password"], limits["unclaused_contracts"]) == (339, 5, 89)
    assert (limits["claims_builder_lines"], limits["claims_one_outcome"], limits["prompts"]) == (950, 950, 0)
    assert limits["claims_described"] == 778  # all 750 CMS and BDR claims, and 28 of the 200 property ones
    assert facts["plumbing"]["bundles"]["printed"] == facts["plumbing"]["streams"]["printed"] == 40
    # every field labeled for the first time has a line that says what it holds
    assert set(card.NEW_FIELDS) >= {f for fields in facts["coverage"].values() for f, n in fields.items()
                                    if n["now"] and not n["before"]}
    assert facts["proposals"]["open"] == sum(not (p["decision"] and p["decided_by"]) for p in sheet)
    # a classifier that never reads for meaning gets nearly every class right
    base = facts["baselines"]["class"]
    assert base["test"] == 321 and base["common"] == 114 and base["words"] >= 310
    for c in card.CONFIGS:
        facts["configs"].setdefault(c, {"train": 1, "test": 1, "columns": ["document_id"]})
    text = card.render_card(facts)
    assert "3,292 business documents in 5 classes" in text and "3,302 → 3,292 rows" in text
