"""``bundles``, ``streams`` and ``fixtures`` for v9.4 (section 5 of the v9.2 plan, never shipped).

The three configs hold copies of 22 corpus documents plus manufactured rows. A copy carries the
labels, routing and provenance of the revised ``ground_truth`` row it copies. A manufactured
sibling keeps its own: its class, specialist and role come from the family template in
``bundles.BUNDLE_FAMILIES`` and its subclass is blank, so nothing follows from the anchor's
subclass or entity. Relations hold ``document_id`` values, as the column name says, and run both
ways. Text, splits and matter assignments never change.
"""
from __future__ import annotations

import copy
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence

from .. import identity
from ..bundles import DISTRACTOR_ROLE, STREAM_FIELDS
from ..hardened import BUNDLE_FIELDS, FIXTURE_FIELDS
from ..release_sections import CONTRACT_FIELDS, MATTER_LISTS, MATTER_SCALARS
from .core import Row

FIXTURE_IDENTITY = ("document_id", "content_sha256")
#: Parquet columns, in order. ``bundles`` and ``streams`` are as published; ``fixtures`` gains two.
COLUMNS: dict[str, tuple[str, ...]] = {
    "bundles": BUNDLE_FIELDS, "streams": STREAM_FIELDS, "fixtures": FIXTURE_FIELDS + FIXTURE_IDENTITY}

#: What a copied document takes from ``ground_truth``. ``gt_fields`` is copied whole, so its own
#: ``relationships`` and ``related_document_ids`` describe the corpus, not the bundle around the copy.
COPIED = ("expected_subclass", *CONTRACT_FIELDS, "gt_fields")
#: Blank on a distractor: it belongs to no matter.
MATTER_COLUMNS = (*MATTER_SCALARS, "bundle_anchor_filename")

Configs = tuple[list[Row], list[Row], list[Row]]


def _is_copy(row: Mapping[str, object]) -> bool:
    # annotation_method cannot tell: a copied CMS claim is itself "synthetic".
    return row.get("synthetic") != "true"


def _relabel(row: Row, gold: Mapping[str, Row]) -> Row:
    """A new row; a copied document gets its ``ground_truth`` labels."""
    out = copy.deepcopy(row)
    if not _is_copy(row):
        return out
    src = gold.get(row["document_id"])
    if src is None:
        raise ValueError(f"{row['document_id']}: copied document is not in ground_truth")
    if src["content_sha256"] != row["content_sha256"]:
        raise ValueError(f"{row['document_id']}: copy and ground_truth hold different text")
    out.update({c: copy.deepcopy(src[c]) for c in COPIED})
    return out


def _by_matter(rows: Iterable[Row]) -> dict[str, list[Row]]:
    out: dict[str, list[Row]] = {}
    for r in rows:
        out.setdefault(r["matter_id"], []).append(r)
    return out


def _link(bundles: list[Row]) -> None:
    """Point each sibling at its anchor's ``document_id`` and the anchor back at every sibling."""
    for matter, members in _by_matter(bundles).items():
        anchors = [r for r in members if r["group_role"] == "primary"]
        if not matter or len(anchors) != 1 or any(
                r["bundle_anchor_filename"] != anchors[0]["filename"] for r in members):
            raise ValueError(f"bundle {matter!r}: members do not name one primary document")
        anchor = anchors[0]
        for r in members:
            r["related_document_ids"] = [anchor["document_id"]]
        anchor["related_document_ids"] = [r["document_id"] for r in members if r is not anchor]


def _identify(row: Row) -> Row:
    """Give a fixture its identity and stop it claiming the corpus of the class it imitates."""
    return {**row, "document_id": identity.document_id(row),
            "content_sha256": identity.content_sha256(row["doc_text"]),
            "annotation_method": "synthetic", "annotation_source": ""}


def revise(bundles: Sequence[Row], streams: Sequence[Row], fixtures: Sequence[Row],
           rows: Iterable[Row]) -> Configs:
    """The three revised configs, in input order. ``rows`` are the revised ``ground_truth`` rows."""
    gold = {r["document_id"]: r for r in rows}
    new_bundles = [_relabel(r, gold) for r in bundles]
    _link(new_bundles)
    members = {r["document_id"]: r for r in new_bundles}
    new_streams = []
    for r in streams:
        new = _relabel(r, gold)
        if new["stream_role"] == DISTRACTOR_ROLE:
            new.update({c: "" for c in MATTER_COLUMNS}, **{c: [] for c in MATTER_LISTS})
        elif new["document_id"] in members:
            new.update({c: list(members[new["document_id"]][c]) for c in MATTER_LISTS})
        else:
            raise ValueError(f"{new['document_id']}: stream member is in no bundle")
        new_streams.append(new)
    return new_bundles, new_streams, [_identify(r) for r in fixtures]


def _value(row: Mapping[str, object], column: str) -> object:
    """The cell; a missing key, ``None``, ``""`` and ``[]`` are one blank, as in the parquet."""
    v = row.get(column)
    return None if v in ("", []) else v


def _differing(old: Row, new: Row, columns: Iterable[str] | None = None) -> set[str]:
    return {c for c in (columns or {*old, *new}) if _value(old, c) != _value(new, c)}


def _drift(name: str, before: Sequence[Row], after: Sequence[Row]) -> list[str]:
    """Rows added, dropped or reordered, and every changed column no rule covers."""
    if [r["filename"] for r in before] != [r["filename"] for r in after]:
        return [f"{name}: rows or row order changed"]
    out = []
    for old, new in zip(before, after):
        if name == "fixtures":
            allowed = {"annotation_method", "annotation_source", *FIXTURE_IDENTITY}
        else:
            allowed = {"related_document_ids", *(COPIED if _is_copy(old) else ())}
        if extra := _differing(old, new) - allowed:
            out.append(f"{name}/{old['filename']}: changed {sorted(extra)}")
    return out


def _relation_problems(name: str, rows: Iterable[Row]) -> list[str]:
    out = []
    for members in _by_matter(rows).values():
        anchors = [r["document_id"] for r in members if r["group_role"] == "primary"]
        siblings = sorted(r["document_id"] for r in members if r["group_role"] != "primary")
        out += [f"{name}/{r['filename']}: relations are not the document ids of its matter" for r in members
                if sorted(r["related_document_ids"]) != (siblings if r["group_role"] == "primary" else anchors)]
    return out


def verify(before: Configs, after: Configs, rows: Iterable[Row] | None = None) -> list[str]:
    """Every way ``after`` breaks the rules, checked without :func:`revise`; empty when it holds.

    With ``rows`` (the revised ``ground_truth``), copied documents must also match it.
    """
    out = [p for name, a, b in zip(COLUMNS, before, after) for p in _drift(name, a, b)]
    bundles, streams, fixtures = after
    distractors = [r for r in streams if r["stream_role"] == DISTRACTOR_ROLE]
    stream_members = [r for r in streams if r["stream_role"] != DISTRACTOR_ROLE]
    out += _relation_problems("bundles", bundles) + _relation_problems("streams", stream_members)
    out += [f"streams/{r['filename']}: distractor carries a matter" for r in distractors
            if _differing({}, r, (*MATTER_COLUMNS, *MATTER_LISTS))]
    by_id = {r["document_id"]: r for r in bundles}
    out += [f"streams/{r['filename']}: differs from its bundle row" for r in stream_members
            if _differing(by_id.get(r["document_id"], {}), r, (*BUNDLE_FIELDS, "gt_fields"))]
    for r in fixtures:
        if (r.get("document_id"), r.get("content_sha256")) != (
                identity.document_id(r), identity.content_sha256(r["doc_text"])):
            out.append(f"fixtures/{r['filename']}: identity does not match the row")
        if r["annotation_method"] != "synthetic" or r["annotation_source"]:
            out.append(f"fixtures/{r['filename']}: provenance is not synthetic")
    for name, part in (("bundles + fixtures", [*bundles, *fixtures]), ("streams", streams)):
        out += [f"{name}: {i} is not unique" for i, n in
                Counter(r.get("document_id") for r in part).items() if n > 1]
    if rows is not None:
        gold = {r["document_id"]: r for r in rows}
        for r in filter(_is_copy, [*bundles, *streams]):
            if bad := _differing(gold.get(r["document_id"], {}), r, COPIED):
                out.append(f"{r['filename']}: {sorted(bad)} differ from ground_truth")
    return out
