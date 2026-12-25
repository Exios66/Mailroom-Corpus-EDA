"""The v9.4 ``documents`` config, typed label tables, parquet layout and content digest."""
from __future__ import annotations

import copy
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mailroom_eda.v9_4 import documents, tables
from mailroom_eda.v9_4.core import ABSENT, NOT_APPLICABLE, PENDING, POPULATED, Edits, gt, presence
from mailroom_eda.v9_4_revision import STAGE_DIR_DEFAULT, load_jsonl

STAGE = STAGE_DIR_DEFAULT
needs_stage = pytest.mark.skipif(not (STAGE / "ground_truth_hardened.jsonl").exists(), reason="v9.4 stage not built")
CLASSES = {"contract": 597, "merger_agreement": 151, "correspondence": 1000, "insurance_claim": 1100,
           "corporate_record": 444}
EXISTING = ("default", "ground_truth", "bundles", "streams", "fixtures")


@pytest.fixture(scope="module")
def stage_rows():
    return load_jsonl(STAGE / "ground_truth_hardened.jsonl")


@pytest.fixture(scope="module")
def stage_groups(stage_rows):
    return documents.near_dup_groups(stage_rows)


def doc(n, text, cls="corporate_record", split="train", **over):
    return {"document_id": f"DOC-{n:016x}", "filename": f"{n}.txt", "split": split, "expected": cls,
            "expected_subclass": "x", "content_sha256": f"{n:064x}", "doc_text": text, "source_corpus": "sec_edgar",
            "source_document_id": f"{n}", "source_revision": "", "matter_id": "", "annotation_method": "synthetic",
            "gt_fields": {"token_estimate": str(len(text) // 4), "gt_presence": "{}"}, **over}


# --- near duplicates --------------------------------------------------------------------------

def shingles(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {tuple(words[i:i + 5]) for i in range(len(words) - 4)}


@pytest.mark.parametrize("threshold", [0.5, 0.8, 1.0])
def test_near_dup_pairs_are_exactly_the_brute_force_pairs(threshold):
    rng, texts = random.Random(42), []
    for _ in range(15):  # families of edited copies, over few enough words that shingles repeat
        base = [rng.choice("abcdefgh") for _ in range(rng.choice([3, 5, 9, 60, 150, 300]))]
        for edits in (0, 0, 1, 2, 3, 5):
            words = list(base)
            for _ in range(edits if len(words) > 5 else 0):
                words[rng.randrange(len(words))] = rng.choice("abcdefgh")
            texts.append(" ".join(words))
    sets = [shingles(t) for t in texts]
    want = {(i, j) for j in range(len(sets)) for i in range(j) if sets[i] and sets[j]
            and len(sets[i] & sets[j]) >= threshold * len(sets[i] | sets[j])}
    got = documents.near_dup_pairs([doc(i, t) for i, t in enumerate(texts)], threshold)
    assert {(i, j) for i, j, _ in got} == want and len(want) >= 10
    assert all(s == len(sets[i] & sets[j]) / len(sets[i] | sets[j]) for i, j, s in got)


def test_group_is_a_chain_named_after_its_smallest_id_in_any_row_order():
    words = [f"w{i}" for i in range(100)]
    a, b = " ".join(words), " ".join([*words[:-8], *(f"x{i}" for i in range(8))])
    c = " ".join([*(f"y{i}" for i in range(8)), *words[8:-8], *(f"x{i}" for i in range(8))])
    rows = [doc(3, a), doc(1, b), doc(2, c), doc(4, "nothing like the others at all here")]
    pairs = {(i, j) for i, j, _ in documents.near_dup_pairs(rows)}
    assert pairs == {(0, 1), (1, 2)}, "a and c are only linked through b"
    want = {f"DOC-{n:016x}": f"NDG-{1:016x}" for n in (1, 2, 3)}
    assert documents.near_dup_groups(rows) == documents.near_dup_groups(rows[::-1]) == want


def test_an_email_header_does_not_make_two_emails_alike():
    head = "Date: Mon, 1 Oct 2001 10:00:00\nFrom: a.b@enron.com\nTo: " + ", ".join(
        f"person{i}@enron.com" for i in range(40)) + ",\n\tlast@enron.com\nSubject: Lunch\nX-cc: \n"
    one, two = head + "\nShall we eat at noon on Friday then?", head + "\nThe invoice was paid twice last month."
    emails = [doc(1, one, "correspondence"), doc(2, two, "correspondence")]
    assert documents.near_dup_groups(emails) == {}
    assert documents.body(emails[0]).strip() == "Shall we eat at noon on Friday then?"
    assert len(documents.near_dup_groups([doc(1, one), doc(2, two)])) == 2, "only emails have a mail header"
    for block in (head, head.replace("Subject: Lunch\n", "")):  # the restored header may repeat the subject
        restored = doc(1, block + "\nSubject: Lunch\n\nSubject: matter of taste", "correspondence")
        assert documents.body(restored) == "\nSubject: matter of taste"
    quoted = "See below.\nFrom: x@enron.com\nTo: y@enron.com\n"
    assert documents.body(doc(1, quoted, "correspondence")) == quoted, "a quoted header is body text"


@needs_stage
def test_near_dup_groups_of_the_stage(stage_rows, stage_groups):
    by_id = {r["document_id"]: r for r in stage_rows}
    members: dict[str, list] = {}
    for i, g in stage_groups.items():
        members.setdefault(g, []).append(by_id[i])
    assert (len(stage_groups), len(members)) == (152, 62)
    assert Counter(by_id[i]["expected"] for i in stage_groups) == {
        "corporate_record": 105, "correspondence": 32, "contract": 15}
    crossing = [rows for rows in members.values() if len({r["split"] for r in rows}) == 2]
    assert (len(crossing), sum(r["split"] == "test" for rows in crossing for r in rows)) == (11, 12)
    assert sum(map(len, crossing)) == 34
    for g, rows in members.items():
        assert g.removeprefix("NDG-") == min(r["document_id"] for r in rows).removeprefix("DOC-")
        sets = [shingles(documents.body(r)) for r in rows]
        for i, s in enumerate(sets):
            assert max(len(s & t) / len(s | t) for j, t in enumerate(sets) if j != i) >= 0.8, g


# --- document form ----------------------------------------------------------------------------

@pytest.mark.parametrize(("cls", "text", "form"), [
    ("corporate_record", "Exhibit 3.1 CERTIFICATE OF DESIGNATIONS OF SERIES A PREFERRED STOCK", "certificate_of_designation"),
    ("corporate_record", "AMENDMENT TO THE SECOND AMENDED AND RESTATED certificate of DESIGNation OF THE SERIES B",
     "certificate_of_designation_amendment"),
    ("corporate_record", "FORM OF RESTATED AND AMENDED ARTICLES OF INCORPORATION OF A CORP.", "restated_charter"),
    ("corporate_record", "STATEMENT TO AMEND AND RESTATE THE ARTICLES OF INCORPORATION OF B LTD", "restated_charter"),
    ("corporate_record", "CERTIFICATE OF AMENDMENT TO THE CERTIFICATE OF INCORPORATION OF C INC.", "charter_amendment"),
    ("corporate_record", "CERTIFICATE OF INCORPORATION OF D INC. as amended by its Certificate of Amendment", "charter"),
    ("corporate_record", "CERTIFICATE OF AMENDMENT OF THE AMENDED AND RESTATED BYLAWS OF E INC.", "bylaws_amendment"),
    ("corporate_record", "EIGHTH SUPPLEMENTAL WARRANT INDENTURE between F and G", "supplemental_indenture"),
    ("corporate_record", "F IRST A MENDMENT , dated as of May 1, 2015, to the Registration Rights Agreement",
     "registration_rights_amendment"),
    # The title ends before these: they talk about a document, they are not one.
    ("corporate_record", "Dear Joe: We refer to the Registration Rights Agreement dated May 1", ""),
    ("corporate_record", "I DO HEREBY CERTIFY THE ATTACHED ARE COPIES OF ALL DOCUMENTS ON FILE: CERTIFICATE OF INCORPORATION", ""),
    ("corporate_record", "The company amended its certificate of incorporation and its bylaws last year.", ""),
    ("contract", "JOINT FILING AGREEMENT The undersigned agree", "joint_filing_agreement"),
    ("contract", "SECOND AMENDMENT TO CONSULTING AGREEMENT between A and B", "consulting_agreement"),
    ("contract", "Re: Confirmatory Employment Letter", "employment_letter"),
    ("contract", "LICENSE AND HOSTING AGREEMENT made under the Asset Purchase Agreement", ""),
    ("contract", "THIS AGREEMENT is an EMPLOYMENT AGREEMENT", "employment_agreement"),
    ("merger_agreement", "AGREEMENT AND PLAN OF MERGER by and among", "merger_agreement"),
    ("correspondence", "Subject: EMPLOYMENT AGREEMENT", ""),
    ("insurance_claim", "CERTIFICATE OF INCORPORATION", ""),
])
def test_document_form_reads_the_title(cls, text, form):
    assert documents.document_form(doc(1, text, cls)) == form


def test_an_amendment_that_attaches_the_restated_charter_is_a_restated_charter():
    title = "**Exhibit 3.1**\n\n**ARTICLES OF AMENDMENT**\n\n**OF**\n\n**A INC.**\n\n"
    attached = title + "The Articles are restated.\n\n**Exhibit A**\n\n**RESTATED ARTICLES OF INCORPORATION**\n\n**OF**"
    assert documents.document_form(doc(1, attached)) == "restated_charter"
    for text in (title + "Article IV is amended and restated.",
                 title.replace("**A INC.**", "**RESTATED CERTIFICATE OF INCORPORATION**\n\nOF A INC."),
                 title + "[Signature page of the amendment]\n\nRESTATED ARTICLES OF INCORPORATION"):
        assert documents.document_form(doc(1, text)) == "charter_amendment"


def test_form_ignores_the_description_before_the_exhibit_stamp():
    row = doc(1, "CERTIFICATE OF INCORPORATION AMENDED Exhibit 3.2 AMENDED AND RESTATED BYLAWS OF A INC.")
    assert documents.document_form(row) == "bylaws"


@needs_stage
def test_document_forms_of_the_stage(stage_rows):
    forms: dict[str, Counter] = {}
    for r in stage_rows:
        forms.setdefault(r["expected"], Counter())[documents.document_form(r)] += 1
    assert forms["correspondence"] == {"": 1000} and forms["insurance_claim"] == {"": 1100}
    assert forms["merger_agreement"] == {"merger_agreement": 147, "transaction_agreement": 2,
                                         "reorganization_agreement": 1, "": 1}
    corporate = forms["corporate_record"]
    assert {k: corporate[k] for k in ("charter_amendment", "subsidiary_list", "restated_charter", "bylaws",
                                      "certificate_of_designation", "certificate_of_designation_amendment",
                                      "supplemental_indenture", "power_of_attorney", "indenture", "charter")} == {
        "charter_amendment": 82, "subsidiary_list": 49, "restated_charter": 44, "bylaws": 35,
        "certificate_of_designation": 43, "certificate_of_designation_amendment": 11,
        "supplemental_indenture": 32, "power_of_attorney": 26, "indenture": 24, "charter": 23}
    contract = forms["contract"]
    assert {k: contract[k] for k in ("consulting_agreement", "employment_agreement", "cooperation_agreement",
                                     "joint_filing_agreement", "employment_letter")} == {
        "consulting_agreement": 20, "employment_agreement": 15, "cooperation_agreement": 14,
        "joint_filing_agreement": 13, "employment_letter": 5}


# --- the documents config ---------------------------------------------------------------------

def test_document_records_describe_without_labels():
    text = "CERTIFICATE OF INCORPORATION OF A INC. " + " ".join(f"w{i}" for i in range(80))
    rows = [doc(1, text), doc(2, text + " end", split="test"), doc(3, "Subject: hi\n\nbody", "correspondence",
            source_corpus="Lucius-Morningstar/enron-correspondence-dedup")]
    a, b, c = documents.document_records(rows)
    assert a["near_dup_group"] == b["near_dup_group"] == f"NDG-{1:016x}" and c["near_dup_group"] == ""
    assert (a["near_dup_across_splits"], b["near_dup_across_splits"], c["near_dup_across_splits"]) == (True, True, False)
    assert a["document_form"] == "charter" and a["license"] == "sec-public-filing" and c["license"] == "research-use"
    assert (c["chars"], c["body_chars"], c["chars_div_4"]) == (17, 5, 4)
    assert set(a) == set(tables.DOCUMENTS_SCHEMA.names)
    train_only = documents.document_records([rows[0], {**rows[1], "split": "train"}])
    assert not train_only[0]["near_dup_across_splits"]
    with pytest.raises(KeyError):
        documents.document_records([doc(1, text, source_corpus="a new source")])


@needs_stage
def test_document_records_of_the_stage(stage_rows, stage_groups):
    records = documents.document_records(stage_rows, stage_groups)
    assert [r["document_id"] for r in records] == [r["document_id"] for r in stage_rows]
    assert sum(r["near_dup_across_splits"] for r in records) == 34
    assert Counter(r["license"] for r in records) == {
        "research-use": 1000, "cc-by-4.0": 809, "us-public-domain": 600, "sec-public-filing": 533,
        "apache-2.0": 200, "mit": 150}
    assert all(r["chars_div_4"] == r["chars"] // 4 for r in records)
    emails = [r for r in stage_rows if r["expected"] == "correspondence"]
    assert not any(documents.body(r).lstrip().startswith("Subject:") for r in emails), "239 have one below the header"


# --- typed labels -----------------------------------------------------------------------------

def claim(n=1, codes=None, **cells):
    codes = codes or {k: POPULATED for k in cells if not k.startswith("intent_")}
    row = doc(n, "Claimed amount: $1,250.50 for the roof", "insurance_claim")
    row["gt_fields"] = {**cells, "gt_presence": json.dumps(codes)}
    return row


def one(row, *also):
    edits = Edits([row, *also])
    records, schema = tables.typed_records(edits, row["expected"])
    return records[0], schema


def test_typed_cells_have_their_own_type():
    rec, schema = one(claim(claimed_amount=1250.5, date_filed="2020-01-02", intent="payment_demand",
                            claim_checklist='["Deductible: $5"]', keywords='["roof", "hail"]'))
    assert (rec["claimed_amount"], rec["date_filed"], rec["keywords"]) == (1250.5, "2020-01-02", ["roof", "hail"])
    assert schema.field("claimed_amount").type == pa.float64()
    assert schema.field("claim_checklist").type == schema.field("keywords").type == pa.list_(pa.string())
    assert pa.Table.from_pylist([rec], schema=schema).to_pylist() == [rec]
    assert one(claim(claimed_amount="1,250.50"))[0]["claimed_amount"] == 1250.5


def test_clause_labels_become_span_and_answer_lists():
    row = doc(1, "Delaware law", "contract")
    row["gt_fields"] = {"cuad_clause_labels": json.dumps({"Governing Law": [{"start": 0, "text": "Delaware"}], "Parties": []}),
                        "gt_presence": json.dumps({"cuad_clause_labels": POPULATED})}
    contract, schema = one(row)
    assert contract["cuad_clauses"] == [{"category": "Governing Law", "start": 0, "end": 8, "text": "Delaware"}]
    row = doc(1, "", "merger_agreement")
    row["gt_fields"] = {"maud_clause_labels": json.dumps({"Q?": {"answer": "Yes", "category": "Deal", "label_idx": 1}}),
                        "gt_presence": json.dumps({"maud_clause_labels": POPULATED})}
    merger = one(row)[0]
    assert merger["maud_clauses"] == [{"question": "Q?", "category": "Deal", "answer": "Yes"}]
    for rec, column in ((contract, "cuad_clauses"), (merger, "maud_clauses")):
        for part in ("presence", "provenance", "evidence"):
            assert next(iter(rec[part])) == column, "the structs use the column's name"
    assert "cuad_clause_labels" not in schema.names


def _adapter():
    """``gt_from_v10_row`` of the llm-dojo-scoring checkout beside this one."""
    root = Path(__file__).resolve().parents[2]
    dojo = next((p for p in (root / "llm-dojo-scoring", root / "exios66" / "llm-dojo-scoring") if p.is_dir()), None)
    if dojo is None:
        pytest.skip("llm-dojo-scoring checkout not present")
    sys.path.insert(0, str(dojo))
    try:
        from llm_dojo_scoring.schemas.v10_rows import gt_from_v10_row
    except ImportError as exc:
        pytest.skip(f"llm-dojo-scoring not importable: {exc}")
    finally:
        sys.path.remove(str(dojo))
    return gt_from_v10_row


def test_the_scorer_reads_the_clause_maps_back_from_a_typed_row():
    clauses = {"Parties": [{"start": 9, "text": "law"}, {"start": 0, "text": "Dela"}]}
    maps = {"contract": ("cuad_clause_labels", clauses),
            "merger_agreement": ("maud_clause_labels", {"Q?": {"category": "Deal", "answer": "Yes"}})}
    for cls, (key, labels) in maps.items():
        row = doc(1, "Delaware law", cls)
        row["gt_fields"] = {key: json.dumps(labels), "gt_presence": json.dumps({key: POPULATED})}
        back = _adapter()(one(row)[0])
        assert back[key] == labels and back["gt_presence"] == {key: POPULATED}


def test_a_raw_maud_question_is_not_called_question():
    assert "question" not in tables.MAUD_ANSWERS_SCHEMA.names and "maud_question" in tables.MAUD_ANSWERS_SCHEMA.names


@pytest.mark.parametrize("cells", [
    {"date_filed": "N/A"}, {"claimed_amount": "N/A"}, {"claimed_amount": "a lot"}, {"keywords": "roof, hail"},
    {"keywords": '["roof", ""]'}, {"keywords": "[1]"}, {"brand_new_field": '["a"]'}, {"insurer": ""}])
def test_a_populated_cell_that_does_not_fit_its_type_stops_the_build(cells):
    with pytest.raises(ValueError, match="DOC-0000000000000001|Expecting|JSON"):
        one(claim(**cells))


def test_only_a_populated_cell_has_a_value():
    codes = {"insurer": POPULATED, "adjuster": ABSENT, "intent": PENDING, "demand": NOT_APPLICABLE}
    rec, schema = one(claim(codes=codes, insurer="Acme", adjuster="", intent="other", intent_source="heuristic"),
                      claim(2, insurer="B", intent="notice", intent_source="manual"))
    assert rec["intent"] is None and rec["presence"]["intent"] == PENDING, "a refused guess is not a label"
    assert rec["adjuster"] is None and rec["presence"]["adjuster"] == ABSENT
    assert "demand" not in schema.names, "no row of the class has it"
    assert "intent_source" not in schema.names
    assert rec["provenance"] == {"insurer": "source:synthetic", "adjuster": "source:synthetic", "intent": "",
                                 "expected_subclass": "source"}


def test_provenance_names_the_edit_or_the_source():
    edits = Edits([claim(insurer="Acme", intent="other", intent_source="llm_zero_shot", claimed_amount="9")])
    row = edits.rows[0]
    edits.set(row, "claimed_amount", "1,250.50", rule="amount", reason="r", spans=[(17, 25)])
    edits.set(row, "intent", "notice", rule="intent", reason="r", basis="signed", signer="AB")
    edits.set_top(row, "annotation_method", "human_annotated", rule="intent", reason="r", basis="signed", signer="AB")
    rec = tables.typed_records(edits, "insurance_claim")[0][0]
    assert rec["provenance"] == {
        "claimed_amount": "rule:amount", "intent": "signed:AB", "expected_subclass": "source",
        "insurer": "source:synthetic"}, "signing the intent does not sign the insurer"
    assert rec["evidence"] == {"insurer": [], "intent": [],
                               "claimed_amount": [{"start": 17, "end": 25, "text": "1,250.50"}]}
    row["gt_fields"]["intent_source"] = "manual"
    template = {**copy.deepcopy(row), "annotation_method": "synthetic"}
    assert one(template)[0]["provenance"]["intent"] == "source:synthetic", "a program set it, not a person"
    email = {**copy.deepcopy(row), "expected": "correspondence"}
    assert one(email)[0]["provenance"]["intent"] == "source:manual"
    edits.set_top(row, "expected_subclass", "auto", rule="sub", reason="r")
    assert tables.typed_records(edits, "insurance_claim")[0][0]["provenance"]["expected_subclass"] == "rule:sub"


def test_a_label_kept_by_a_person_keeps_its_source():
    edits = Edits([claim(insurer="Acme", intent="other")])
    doc_id = edits.rows[0]["document_id"]
    for field in ("insurer", "intent", "expected_subclass"):
        edits.provenance[doc_id, field] = "kept:AB"
    assert tables.typed_records(edits, "insurance_claim")[0][0]["provenance"] == {
        "insurer": "source:synthetic", "intent": "source:synthetic", "expected_subclass": "source"}


@needs_stage
def test_typed_values_equal_gt_fields_on_the_stage(stage_rows):
    edits = Edits(copy.deepcopy(stage_rows))
    with pytest.raises(ValueError, match="N/A"):  # three notices print "N/A" for both dates
        tables.typed_records(edits, "insurance_claim")
    for r in edits.rows:
        for f in ("date_of_loss", "date_filed"):
            if gt(r).get(f) == "N/A":
                edits.set(r, f, "", ABSENT, rule="na", reason="printed N/A")
    assert len(edits.changes) == 6
    for cls, n in CLASSES.items():
        records, schema = tables.typed_records(edits, cls)
        rows = [r for r in edits.rows if r["expected"] == cls]
        fields = list(records[0]["presence"])
        key = {column: k for k, column in tables.COLUMN_OF.items()}
        assert len(records) == n and schema.names == [*tables.ID_COLUMNS, *fields, "presence", "provenance", "evidence"]
        for r, rec in zip(rows, records, strict=True):
            cells, codes = gt(r), presence(r)
            assert {f for f, c in codes.items() if c in (POPULATED, ABSENT)} <= {key.get(f, f) for f in fields}
            for column in fields:
                v, f = rec[column], key.get(column, column)
                code = codes.get(f, PENDING)  # 38 corporate rows have no entity_name cell and no code for it
                assert rec["presence"][column] == code and (v is not None) == (code == POPULATED)
                assert bool(rec["provenance"][column]) == (code in (POPULATED, ABSENT))
                if v is None:
                    continue
                if f == "cuad_clause_labels":
                    back = {c: [] for c in json.loads(cells[f])}
                    for s in v:
                        assert r["doc_text"][s["start"]:s["end"]] == s["text"]
                        back[s["category"]].append({"start": s["start"], "text": s["text"]})
                    assert back == json.loads(cells[f])
                elif f == "maud_clause_labels":
                    assert {a["question"]: a["answer"] for a in v} == {
                        q: a["answer"] for q, a in json.loads(cells[f]).items()}
                elif isinstance(v, list):
                    assert v == json.loads(cells[f])
                elif isinstance(v, float):
                    assert v == float(cells[f])
                else:
                    assert v == cells[f]
    emails, _ = tables.typed_records(edits, "correspondence")
    assert {"content_topic", "sentiment_label", "intent"} <= set(emails[0])


# --- storage ----------------------------------------------------------------------------------

SCHEMA = pa.schema([("document_id", pa.string()), ("n", pa.int64())])


def small(n=1200):
    return [{"document_id": f"DOC-{i}", "n": i, "split": "test" if i % 10 == 0 else "train"} for i in range(n)]


def test_write_config_layout_and_options(tmp_path):
    tables.write_config(tmp_path, "c", small(), SCHEMA)
    path = tmp_path / "parquet/c/train/train-00000-of-00001.parquet"
    assert (tmp_path / "parquet/c/test/test-00000-of-00001.parquet").exists()
    meta = pq.ParquetFile(path).metadata
    column = meta.row_group(0).column(0)
    assert [meta.row_group(i).num_rows for i in range(meta.num_row_groups)] == [500, 500, 80]
    assert column.compression == "ZSTD" and column.has_column_index and column.has_offset_index
    assert pq.read_schema(path).names == ["document_id", "n"], "split is written only when the schema has it"
    rows, schema = tables.read_config(tmp_path, "c")
    assert schema == SCHEMA and rows == sorted(small(), key=lambda r: r["split"] == "test")


@pytest.mark.parametrize("spoil", [
    lambda rows: rows[3].update(expected="contract"), lambda rows: rows[3].pop("n"),
    lambda rows: rows[3].update(split="dev"), lambda rows: [r.update(split="train") for r in rows]])
def test_write_config_refuses_rows_that_do_not_fit(tmp_path, spoil):
    rows = small(50)
    spoil(rows)
    with pytest.raises(ValueError, match="^c: "):
        tables.write_config(tmp_path, "c", rows, SCHEMA)


def test_write_config_refuses_a_nested_value_the_schema_would_drop(tmp_path):
    schema = pa.schema([("m", pa.struct([("a", pa.string())]))])
    rows = [{"m": {"a": "1"}, "split": "train"}, {"m": {"a": "1", "b": "2"}, "split": "test"}]
    with pytest.raises(ValueError, match="c/test"):
        tables.write_config(tmp_path, "c", rows, schema)


def test_dataset_infos_refuses_splits_with_different_schemas(tmp_path):
    tables.write_config(tmp_path, "c", small(50), SCHEMA)
    assert tables.dataset_infos(tmp_path) == {"c": {"features": {
        "document_id": {"dtype": "string", "_type": "Value"}, "n": {"dtype": "int64", "_type": "Value"}}}}
    pq.write_table(pa.table({"document_id": ["x"], "n": ["1"]}), tables.shard(tmp_path, "c", "test"))
    with pytest.raises(ValueError, match="different schemas"):
        tables.dataset_infos(tmp_path)


def test_blind_has_only_the_id_and_the_text(tmp_path):
    rows = [doc(1, "a"), doc(2, "b", split="test")]
    tables.write_config(tmp_path, "blind", tables.blind_records(rows), tables.BLIND_SCHEMA)
    assert pq.read_table(tables.shard(tmp_path, "blind", "test")).to_pylist() == [
        {"document_id": rows[1]["document_id"], "doc_text": "b"}]


def test_digest_follows_content_not_storage(tmp_path, monkeypatch):
    def build(name, rows, note="x", **options):
        monkeypatch.setattr(tables, "PARQUET_OPTIONS", {**options})
        stage = tmp_path / name
        tables.write_config(stage, "c", rows, SCHEMA)
        (stage / "notes.jsonl").write_text(note, encoding="utf-8")
        (stage / "manifest.txt").write_text(name, encoding="utf-8")
        return tables.content_digest(stage)

    base = build("a", small(), row_group_size=7, compression="snappy")
    assert build("b", small(), row_group_size=500, compression="zstd") == base
    changed = small()
    changed[5]["n"] = -1
    assert build("c", changed) != base
    assert build("d", small()[::-1]) != base, "row order is content"
    assert build("e", small(), note="y") != base
    (tmp_path / "a" / "parquet" / "manifest.txt").write_text("", encoding="utf-8")
    assert tables.content_digest(tmp_path / "a") != base, "only the root manifest is left out"


@needs_stage
def test_the_five_configs_are_rewritten_with_equal_values(tmp_path):
    for name in EXISTING:
        rows, schema = tables.read_config(STAGE, name)
        tables.write_config(tmp_path, name, rows, schema)
        assert tables.read_config(tmp_path, name) == (rows, schema), name
    assert tables.configs(tmp_path) == sorted(EXISTING)
    new = {n: json.loads((tmp_path / "parquet" / n / "dataset_info.json").read_text()) for n in EXISTING}
    old = {n: json.loads((STAGE / "parquet" / n / "dataset_info.json").read_text()) for n in EXISTING}
    assert tables.dataset_infos(tmp_path) == new
    # The published file of ``default`` still names two keys the parquet dropped in v9.1.
    stale = old["default"]["features"]["metadata"]
    assert {k for k in stale if k not in new["default"]["features"]["metadata"]} == {"clause_count", "maud_label_count"}
    del stale["clause_count"], stale["maud_label_count"]
    assert new == old
