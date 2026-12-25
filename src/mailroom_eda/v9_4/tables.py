"""Typed tables, the parquet layout and the content digest of the v9.4 release.

Every config goes through :func:`write_config`, the five existing ones included, so one set of
writer options and one ``dataset_info.json`` rule holds for all. Nothing here decides a label:
a typed cell is the ``gt_fields`` cell in its own type, or the build stops.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from .. import v10_build
from .core import ABSENT, PENDING, POPULATED, Edits, Row, gt, presence

SPLITS = ("train", "test")
#: Same values in 58% fewer bytes than the published snappy files. A page index and 500-row groups
#: let a reader fetch one document without the whole column.
PARQUET_OPTIONS: dict[str, Any] = {
    "compression": "zstd", "compression_level": 9, "use_dictionary": True, "write_statistics": True,
    "data_page_version": "2.0", "row_group_size": 500, "write_page_index": True}

_STR = pa.string()
BLIND_SCHEMA = pa.schema([("document_id", _STR), ("doc_text", _STR)])
DOCUMENTS_SCHEMA = pa.schema([
    *((c, _STR) for c in ("document_id", "filename", "split", "expected", "expected_subclass", "document_form",
                          "source_corpus", "source_document_id", "source_revision", "license", "matter_id",
                          "near_dup_group")),
    ("near_dup_across_splits", pa.bool_()), ("chars", pa.int64()), ("body_chars", pa.int64()),
    ("chars_div_4", pa.int64())])

# --- typed labels -------------------------------------------------------------------------------

_SPAN = pa.struct([("start", pa.int64()), ("end", pa.int64()), ("text", _STR)])
_CUAD = pa.list_(pa.struct([("category", _STR), *_SPAN]))
_OFFSETS = pa.list_(pa.struct([("start", pa.int64()), ("end", pa.int64())]))
CUAD_CLAUSES_SCHEMA = pa.schema([
    *((c, _STR) for c in ("document_id", "filename", "split", "category")), ("start", pa.int64()),
    ("end", pa.int64()), ("text", _STR), ("cut_word", pa.bool_())])
MAUD_ANSWERS_SCHEMA = pa.schema([
    *((c, _STR) for c in ("document_id", "filename", "split", "contract_name", "category", "text_type", "maud_question",
                          "subquestion", "answer", "excerpt")),
    ("excerpt_start", pa.int64()), ("excerpt_end", pa.int64()), ("excerpt_found", pa.bool_()),
    ("excerpt_spans", _OFFSETS)])
#: The members of a ``maud_clauses`` item. Here ``question`` is one of the 22 label keys; the raw
#: question of the ``maud_answers`` table has another name, so no reader takes one for the other.
_MAUD = pa.list_(pa.struct([("question", _STR), ("category", _STR), ("answer", _STR)]))
#: Written by keyword rules on every email, whatever method labeled the rest of the row.
KEYWORD_RULE_FIELDS = ("content_topic", "sentiment_label")
#: ``gt_fields`` key -> column, where they differ. The v10 configs and llm-dojo-scoring's
#: ``gt_from_v10_row`` use these names; ``gt_fields`` keeps its keys.
COLUMN_OF = {key: column for column, key in v10_build.LEGACY_KEY.items()}
#: The columns before the label columns, copied from the row.
ID_COLUMNS = ("document_id", "filename", "split", "expected_subclass", "content_sha256")


def _field_type(cls: str, field: str) -> str:
    """The registry's type of a ``gt_fields`` key. A label it does not list is a plain string."""
    spec = v10_build.class_fields(cls).get(field)
    return str(spec["type"]) if spec else "label"


def _arrow_type(cls: str, field: str) -> pa.DataType:
    if field == "cuad_clause_labels":
        return _CUAD
    if field == "maud_clause_labels":
        return _MAUD
    kind = _field_type(cls, field)
    if kind.startswith("entity_list"):
        return pa.list_(_STR)
    return pa.float64() if kind == "money" else _STR


def native(cls: str, field: str, cell: Any) -> Any:
    """A populated cell in its own type. Raise when typing would drop or change something."""
    if field == "cuad_clause_labels":
        value: Any = v10_build._cuad_spans(cell)
    elif field == "maud_clause_labels":
        value = v10_build._maud_answers(cell)
    else:
        kind = _field_type(cls, field)
        if kind == "label" and str(cell).startswith(("[", "{")):
            raise ValueError(f"holds a list, but the registry gives it no list type: {cell!r}")
        value = v10_build.typed(cell, kind)
        if kind.startswith("entity_list") and value != json.loads(cell):
            raise ValueError(f"not a JSON list of non-blank strings: {cell!r}")
    if value is None or value == []:
        raise ValueError(f"populated but {cell!r} has no value")
    return value


def label_fields(rows: Iterable[Row], cls: str) -> list[str]:
    """The ``gt_fields`` keys that hold a label, or a documented absence, in some row of ``cls``.

    Registry order first, then the rest by name.
    """
    found = {f for r in rows if r["expected"] == cls for f, code in presence(r).items()
             if code in (POPULATED, ABSENT)}
    order = [v10_build.LEGACY_KEY.get(f, f) for f in v10_build.class_fields(cls)]
    return [f for f in order if f in found] + sorted(found - set(order))


def _source_methods(edits: Edits) -> dict[str, str]:
    """``{document_id: annotation_method}`` of the rows' source labels.

    A signed intent marks its whole row ``human_annotated``, but nobody signed the row's other
    labels: they keep the method the row had before. A rule that corrects the method does count.
    """
    out: dict[str, str] = {}
    for c in edits.changes:
        if c.top and c.field == "annotation_method" and c.basis != "rule":
            out.setdefault(c.document_id, c.old)
    return {i: out.get(i, str(r["annotation_method"])) for i, r in edits.by_id.items()}


def _provenance(edits: Edits, row: Row, field: str, method: str) -> str:
    """Where a label comes from: ``<basis>:<rule or signer>`` for a v9.4 edit, else ``source:<method>``.

    A person who rejected a change kept the source's label (``kept:``) and made none, so its source
    stays. An insurance intent was set by the program that wrote the row, whatever ``intent_source``
    says ("manual"), so it has the row's method like the other cells.
    """
    made = edits.provenance.get((str(row["document_id"]), field), "")
    if made and not made.startswith("kept:"):
        return made
    if field in KEYWORD_RULE_FIELDS:
        method = "keyword_rule"
    elif field == "intent" and row["expected"] != "insurance_claim":
        method = str(gt(row).get("intent_source"))
    return f"source:{method}"


def typed_records(edits: Edits, cls: str) -> tuple[list[dict[str, Any]], pa.Schema]:
    """The ``gt_<cls>`` records and their schema, in row order over both splits.

    Only a ``populated`` cell has a value. A pending cell stays null even where ``gt_fields``
    keeps a refused guess, so a column can be read without looking at the codes. ``presence``
    repeats the codes; a field the row has no code for is pending. ``provenance`` says where each
    label comes from (:func:`_provenance`) and ``evidence`` holds the text spans behind it. All
    three use the column names (:data:`COLUMN_OF`).
    """
    rows = [r for r in edits.rows if r["expected"] == cls]
    fields = label_fields(rows, cls)
    methods = _source_methods(edits)
    records = []
    for r in rows:
        doc_id, cells, codes = str(r["document_id"]), gt(r), presence(r)
        rec: dict[str, Any] = {c: r[c] for c in ID_COLUMNS}
        origin, evidence, shown = {}, {}, {}
        for f in fields:
            code, column = codes.get(f, PENDING), COLUMN_OF.get(f, f)
            shown[column] = code
            try:
                rec[column] = native(cls, f, cells.get(f)) if code == POPULATED else None
            except ValueError as e:
                raise ValueError(f"{doc_id}/{f}: {e}") from None
            labelled = code in (POPULATED, ABSENT)
            origin[column] = _provenance(edits, r, f, methods[doc_id]) if labelled else ""
            evidence[column] = edits.evidence.get((doc_id, f), []) if labelled else []
        subclass = edits.provenance.get((doc_id, "expected_subclass"), "source")
        origin["expected_subclass"] = "source" if subclass.startswith("kept:") else subclass
        records.append({**rec, "presence": shown, "provenance": origin, "evidence": evidence})
    columns = [COLUMN_OF.get(f, f) for f in fields]
    schema = pa.schema([
        *((c, _STR) for c in ID_COLUMNS), *((COLUMN_OF.get(f, f), _arrow_type(cls, f)) for f in fields),
        ("presence", pa.struct([(c, _STR) for c in columns])),
        ("provenance", pa.struct([(c, _STR) for c in [*columns, "expected_subclass"]])),
        ("evidence", pa.struct([(c, pa.list_(_SPAN)) for c in columns]))])
    return records, schema


def blind_records(rows: Iterable[Row]) -> list[dict[str, Any]]:
    """The ``blind`` config: the id and the text. ``split`` picks the shard and is not written."""
    return [{"document_id": r["document_id"], "doc_text": r["doc_text"], "split": r["split"]} for r in rows]


# --- storage ------------------------------------------------------------------------------------

def shard(stage: Path, name: str, split: str) -> Path:
    return Path(stage) / "parquet" / name / split / f"{split}-00000-of-00001.parquet"


def configs(stage: Path) -> list[str]:
    return sorted(p.name for p in (Path(stage) / "parquet").iterdir() if p.is_dir())


def read_config(stage: Path, name: str) -> tuple[list[dict[str, Any]], pa.Schema]:
    """The rows of a config, each with its ``split``, and its schema, ready for :func:`write_config`."""
    rows = []
    for split in SPLITS:
        rows += [{**r, "split": split} for r in pq.read_table(shard(stage, name, split)).to_pylist()]
    return rows, pq.read_schema(shard(stage, name, SPLITS[0])).remove_metadata()


def write_config(stage: Path, name: str, rows: Sequence[Mapping[str, Any]], schema: pa.Schema) -> None:
    """Write ``rows`` to the config's two shards, by each row's ``split``, and its ``dataset_info.json``.

    ``split`` is a column only when ``schema`` lists it. Every other key must match the schema
    exactly, so a missing value or an extra (possibly label) column stops the build, and so does a
    nested value parquet would drop or change.
    """
    wanted = set(schema.names) | {"split"}
    for r in rows:
        if set(r) != wanted:
            raise ValueError(f"{name}: a row's keys differ from the schema: {sorted(set(r) ^ wanted)}")
    by_split = {s: [r for r in rows if r["split"] == s] for s in SPLITS}
    if not all(by_split.values()) or sum(map(len, by_split.values())) != len(rows):
        raise ValueError(f"{name}: every row needs split train or test, and each split a row")
    for split, subset in by_split.items():
        path = shard(stage, name, split)
        path.parent.mkdir(parents=True, exist_ok=True)
        table = pa.Table.from_pylist(subset, schema=schema)
        if table.to_pylist() != [{k: v for k, v in r.items() if k in schema.names} for r in subset]:
            raise ValueError(f"{name}/{split}: the schema does not hold every value of the rows")
        pq.write_table(table, path, **PARQUET_OPTIONS)
    (Path(stage) / "parquet" / name / "dataset_info.json").write_text(
        json.dumps(_info(stage, name)) + "\n", encoding="utf-8")


def _info(stage: Path, name: str) -> dict[str, Any]:
    from datasets import Features

    schemas = [pq.read_schema(shard(stage, name, s)).remove_metadata() for s in SPLITS]
    if schemas[0] != schemas[1]:
        raise ValueError(f"{name}: train and test have different schemas")
    return {"features": Features.from_arrow_schema(schemas[0]).to_dict()}


def dataset_infos(stage: Path) -> dict[str, dict[str, Any]]:
    """What each config's ``dataset_info.json`` must hold, read from the parquet schemas."""
    return {name: _info(stage, name) for name in configs(stage)}


def _json_rows(path: Path) -> Iterator[bytes]:
    for batch in pq.ParquetFile(path).iter_batches(batch_size=500):
        for row in batch.to_pylist():
            yield json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8") + b"\n"


def content_digest(stage: Path) -> str:
    """sha256 over what the release says, not over how parquet stores it.

    Covers every parquet row in stored order as canonical JSON, and the bytes of every other file
    but ``manifest.txt``, which carries a build time. Row-group size, compression and the
    pyarrow version do not change it; column types do, through ``dataset_info.json``.
    """
    stage = Path(stage)
    h = hashlib.sha256()
    for path in sorted((p for p in stage.rglob("*") if p.is_file()), key=lambda p: p.relative_to(stage).as_posix()):
        name = path.relative_to(stage).as_posix()
        if name == "manifest.txt":
            continue
        part = hashlib.sha256()
        for block in _json_rows(path) if path.suffix == ".parquet" else (path.read_bytes(),):
            part.update(block)
        h.update(f"{part.hexdigest()}  {name}\n".encode())
    return h.hexdigest()
