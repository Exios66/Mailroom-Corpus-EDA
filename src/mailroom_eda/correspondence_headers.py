"""Correspondence header restoration: put each Enron email's own header back into ``doc_text``.

The correspondence text was cleaned from the CMU Enron maildir with the email header removed,
so a reader of ``doc_text`` alone cannot see who sent a message, to whom, or when. Downstream
labels (``local-mailroom-sandbox`` interim overlay, basis ``original_header``) restored those
values as truth from the same maildir, and the model was scored on fields its input did not
contain. This revision writes the header lines back, verbatim, at the top of the text.

What changes, per correspondence row whose maildir file verifies (below):

* ``doc_text`` becomes ``<header block>\\n\\n<old doc_text>``: the old text is kept as a
  byte-identical suffix. The block holds these header lines in the order the file has them:
  ``Date``, ``From``, ``To``, ``Cc``, ``Subject``, ``X-From``, ``X-To``, ``X-cc`` (an empty one is
  kept: ``X-cc: `` says there was no copy). Folded lines are unfolded to one line. ``Subject``
  is left out when the old text already opens with that same ``Subject:`` line.
  ``Message-ID``, ``Bcc``, MIME and the ``X-Folder`` / ``X-Origin`` / ``X-FileName`` routing
  lines are not restored: they name the custodian's mailbox, not the communication.
* ``content_sha256``, ``normalized_text_sha256`` and ``gt_fields.token_estimate`` /
  ``context_window_band`` are recomputed with the corpus's own rules (``identity``,
  ``CHARS_PER_TOKEN``, ``gt_presence.context_window_band``); the build first proves those rules
  reproduce every base value.
* The same text change is applied to every bundle and stream row whose ``doc_text`` is an exact
  copy of a restored row's old text. Synthetic rows are left alone.

Nothing else changes: ``document_id`` (filename based), the row set, splits, labels and every
other cell or JSONL line byte stay identical, and the build checks that.

A row is restored only when its maildir file verifies, and is otherwise left unchanged and
listed in ``header_restoration_refused.jsonl`` with the reason (never guessed):

* the file ``maildir/<filename>`` exists;
* its ``Message-ID`` equals the row's ``metadata.message_id``;
* the old ``doc_text`` (without an opening ``Subject:`` line) is the file's body under the corpus
  normalization (``identity.normalize_text``), after quoted-printable decoding when the message
  declares that encoding;
* the old text does not already open with this header block (the revision is idempotent).

Nothing here uploads unless ``--publish`` is given. Publishing commits on the Hub branch ``BRANCH``,
which starts from v9.3's files (``ensure_branch``); ``main`` and every tag stay where they are.
"""
from __future__ import annotations

import argparse
import json
import quopri
import re
import shutil
import tarfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import CHARS_PER_TOKEN, DATA_DIR, REPO_ID
from .gt_presence import context_window_band
from .identity import content_sha256, normalize_text, normalized_text_sha256
from .v9_3_merger_routing import (
    check_dirs,
    check_manifest_covers,
    sha256_file,
    verify_manifest,
)

CLASS = "correspondence"

#: The published v9.3 tag commit this revision is built on (sandbox ``FAMILY_HF_REVISION``).
BASE_REVISION = "ff4ca546d4346991628c2616ae014afc15e9fe04"
#: sha256 of the base ``ground_truth_hardened.jsonl`` (v9.3 manifest); the build refuses other bytes.
BASE_SIDECAR_SHA256 = "ed0ae5cd471f28db4d55e438aded34dde2a198ad40e60b5e4c7cdb90624361cb"
#: sha256 of v9.3's ``manifest.txt``; its table pins every other base file the build copies.
BASE_MANIFEST_SHA256 = "71001688f804aa338e4d72fc5b75cb40d17da42b8bf5b72f8334c7f77445f8ee"

#: The header lines restored, by lowercase name, with the spelling the Enron maildir uses.
RESTORED_HEADERS = {
    "date": "Date", "from": "From", "to": "To", "cc": "Cc", "subject": "Subject",
    "x-from": "X-From", "x-to": "X-To", "x-cc": "X-cc",
}

#: CMU Enron email dataset (2015-05-07 release), https://www.cs.cmu.edu/~enron/
MAILDIR_URL = "https://www.cs.cmu.edu/~enron/enron_mail_20150507.tar.gz"
MAILDIR_PREFIX = "maildir/"

BASE_DIR_DEFAULT = DATA_DIR / "v9_3_headers_base"
STAGE_DIR_DEFAULT = DATA_DIR / "v9_3_headers_stage"
REFUSED_FILE = "header_restoration_refused.jsonl"
#: The Hub branch the stage is published to (the v9.2.1 precedent: a branch, not a tag; ``main``
#: and ``v9.3`` do not move). A version tag is the owner's later call.
BRANCH = "correspondence-headers-v9.3"
#: The tag the owner later gave the same data (2026-12-06). The card and CHANGELOG name it.
TAG = "v9.3.1"
CARD_SRC = Path(__file__).resolve().parents[2] / "docs" / "dataset-cards" / "mailroom-dataset.md"
CHANGELOG_SRC = CARD_SRC.with_name("mailroom-dataset-CHANGELOG.md")
RESTORED_FILE = "header_restoration.jsonl"

JSONL_FILES = ("ground_truth_hardened.jsonl", "bundles.jsonl", "streams.jsonl")

_SUBJECT_OPEN = re.compile(r"\ASubject:[^\n]*\n")


# ---------------------------------------------------------------------------
# Maildir parsing
# ---------------------------------------------------------------------------

def decode_message(raw: bytes) -> str:
    """Decode a maildir file: UTF-8 when it is valid, otherwise Latin-1 (every byte maps)."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def split_message(text: str) -> tuple[list[tuple[str, str]], str]:
    """Return ``([(name, unfolded value), ...], body)`` for one RFC 822 message.

    The header ends at the first empty line. A continuation line (leading space or tab) is
    joined to the previous header with one space. Line endings are folded to LF first.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    head, sep, body = text.partition("\n\n")
    if not sep:
        head, body = text, ""
    headers: list[tuple[str, str]] = []
    for line in head.split("\n"):
        if line[:1] in (" ", "\t") and headers:
            name, value = headers[-1]
            headers[-1] = (name, f"{value} {line.strip()}".strip() if value else line.strip())
        elif ":" in line:
            name, _, value = line.partition(":")
            headers.append((name.strip(), value.strip()))
    return headers, body


def comparable_bodies(headers: Iterable[tuple[str, str]], body: str) -> list[str]:
    """The body as stored, plus its quoted-printable decoding when the message declares it.

    The corpus cleaner decoded quoted-printable bodies (``=20``, ``=09``, soft ``=\\n`` breaks),
    so the comparison decodes them too. Only the comparison uses this; ``doc_text`` is never
    re-decoded.
    """
    out = [body]
    if header_value(headers, "Content-Transfer-Encoding").strip().lower() == "quoted-printable":
        out.append(decode_message(quopri.decodestring(body.encode("latin-1", errors="replace"))))
    return out


def header_block(headers: Iterable[tuple[str, str]], *, skip_subject: bool = False) -> list[str]:
    """The restored header lines, in file order, with the maildir spelling of each name."""
    out, seen = [], set()
    for name, value in headers:
        key = name.lower()
        if key not in RESTORED_HEADERS or key in seen or (skip_subject and key == "subject"):
            continue
        seen.add(key)
        out.append(f"{RESTORED_HEADERS[key]}: {value}")
    return out


def header_value(headers: Iterable[tuple[str, str]], name: str) -> str:
    """The first value of header ``name`` (case-insensitive), or ``""``."""
    return next((v for n, v in headers if n.lower() == name.lower()), "")


def read_maildir_files(tar_path: Path, filenames: Iterable[str]) -> dict[str, bytes]:
    """Read only the named maildir files (``<custodian>/<folder>/<n>.``) from the CMU tarball.

    Entries are read as data, never extracted to disk; a name that is not a regular file in the
    archive is absent from the result.
    """
    want = {MAILDIR_PREFIX + f for f in filenames}
    out: dict[str, bytes] = {}
    with tarfile.open(tar_path, "r:gz") as tar:
        for member in tar:
            if member.name in want and member.isfile():
                fh = tar.extractfile(member)
                if fh is not None:
                    out[member.name[len(MAILDIR_PREFIX):]] = fh.read()
                if len(out) == len(want):
                    break
    return out


# ---------------------------------------------------------------------------
# Per-row restoration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Restoration:
    """The outcome for one correspondence row: a new text, or a refusal reason."""

    filename: str
    document_id: str
    new_text: str | None
    reason: str = ""
    header_lines: tuple[str, ...] = ()


def _message_id(metadata: Any) -> str:
    md = metadata if isinstance(metadata, Mapping) else {}
    return str(md.get("message_id") or "")


def restore_row(row: Mapping[str, Any], raw: bytes | None) -> Restoration:
    """Restore one correspondence row's header from its maildir bytes (``None`` = not found)."""
    filename, doc_id = str(row.get("filename") or ""), str(row.get("document_id") or "")
    old = str(row.get("doc_text") or "")

    def refuse(reason: str) -> Restoration:
        return Restoration(filename, doc_id, None, reason)

    if raw is None:
        return refuse("maildir_file_missing")
    headers, body = split_message(decode_message(raw))
    want_id = _message_id(row.get("metadata"))
    if not want_id or header_value(headers, "Message-ID") != want_id:
        return refuse("message_id_mismatch")
    subject = header_value(headers, "Subject")
    opening = _SUBJECT_OPEN.match(old)
    skip_subject = bool(opening) and opening.group(0).strip() == f"Subject: {subject}".strip()
    rest = old[opening.end():] if opening else old
    if normalize_text(rest) not in {normalize_text(b) for b in comparable_bodies(headers, body)}:
        return refuse("body_mismatch")
    lines = header_block(headers, skip_subject=skip_subject)
    if not lines:
        return refuse("no_header_lines")
    block = "\n".join(lines)
    if old.startswith(block):
        return refuse("already_restored")
    return Restoration(filename, doc_id, f"{block}\n\n{old}", header_lines=tuple(lines))


def restore_all(rows: Iterable[Mapping[str, Any]], files: Mapping[str, bytes]) -> list[Restoration]:
    """Restore every correspondence row (other classes are skipped)."""
    return [restore_row(r, files.get(str(r.get("filename") or "")))
            for r in rows if r.get("expected") == CLASS]


# ---------------------------------------------------------------------------
# Derived fields
# ---------------------------------------------------------------------------

def token_estimate(text: str) -> str:
    """``gt_fields.token_estimate`` as the corpus stores it (a string of ``int(chars / 4)``)."""
    return str(int(len(text) / CHARS_PER_TOKEN))


def derived_problems(row: Mapping[str, Any]) -> list[str]:
    """The derived fields of a row that its own ``doc_text`` does not reproduce."""
    text = str(row.get("doc_text") or "")
    out = []
    if "content_sha256" in row and row["content_sha256"] != content_sha256(text):
        out.append("content_sha256")
    if "normalized_text_sha256" in row and row["normalized_text_sha256"] != normalized_text_sha256(text):
        out.append("normalized_text_sha256")
    gf = row.get("gt_fields")
    if isinstance(gf, str):
        gf = json.loads(gf) if gf else {}
    if isinstance(gf, Mapping) and "token_estimate" in gf:
        if str(gf["token_estimate"]) != token_estimate(text):
            out.append("token_estimate")
        if gf.get("context_window_band") != context_window_band(float(gf["token_estimate"])):
            out.append("context_window_band")
    return out


def with_text(row: Mapping[str, Any], text: str) -> dict[str, Any]:
    """A copy of ``row`` with ``text`` and its derived fields recomputed; key order is kept."""
    out = dict(row)
    out["doc_text"] = text
    if "content_sha256" in out:
        out["content_sha256"] = content_sha256(text)
    if "normalized_text_sha256" in out:
        out["normalized_text_sha256"] = normalized_text_sha256(text)
    gf = out.get("gt_fields")
    if isinstance(gf, Mapping) and "token_estimate" in gf:
        tok = token_estimate(text)
        out["gt_fields"] = {**gf, "token_estimate": tok, "context_window_band": context_window_band(float(tok))}
    return out


# ---------------------------------------------------------------------------
# File rewrites (STOP-not-force)
# ---------------------------------------------------------------------------

def rewrite_jsonl(src: Path, dst: Path, new_text_by_old: Mapping[str, str], *,
                  only_class: str | None = CLASS) -> int:
    """Rewrite rows whose ``doc_text`` is a key of ``new_text_by_old``; return the count.

    Every other line is copied byte for byte. A changed line is re-serialized with
    ``json.dumps(ensure_ascii=False)``, which must reproduce its original bytes first, and must
    differ from the original only in ``doc_text`` and its derived fields.
    """
    with open(src, encoding="utf-8", newline="") as f:
        lines = f.read().split("\n")
    out, changed = [], 0
    for line in lines:
        if not line:
            out.append(line)
            continue
        row = json.loads(line)
        new = new_text_by_old.get(row.get("doc_text"))
        if new is None or (only_class and row.get("expected") != only_class):
            out.append(line)
            continue
        if json.dumps(row, ensure_ascii=False) != line:
            raise AssertionError(f"{src.name}: {row.get('filename')} does not round-trip; refusing to re-serialize")
        if derived_problems(row):
            raise AssertionError(f"{src.name}: {row.get('filename')} base derived fields do not reproduce")
        out.append(json.dumps(with_text(row, new), ensure_ascii=False))
        changed += 1
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "w", encoding="utf-8", newline="") as f:
        f.write("\n".join(out))
    return changed


def _gt_fields_text(old: str, tok: str, band: str) -> str:
    """Rewrite token_estimate / context_window_band inside a ``gt_fields`` JSON string in place."""
    parsed = json.loads(old)
    new = old
    for key, value in (("token_estimate", tok), ("context_window_band", band)):
        needle = f'"{key}": {json.dumps(parsed[key], ensure_ascii=False)}'
        if new.count(needle) != 1:
            raise AssertionError(f"gt_fields {key} not found exactly once")
        new = new.replace(needle, f'"{key}": {json.dumps(value, ensure_ascii=False)}')
    if json.loads(new) != {**parsed, "token_estimate": tok, "context_window_band": band}:
        raise AssertionError("gt_fields edit changed more than the token fields")
    return new


def rewrite_parquet(src: Path, dst: Path, new_text_by_filename: Mapping[str, str],
                    new_text_by_old: Mapping[str, str]) -> int:
    """Rewrite the restored rows of one parquet file; return the count.

    Rows match on ``doc_text`` when the file has that column (``default``, ``bundles``,
    ``streams``), else on ``filename`` (``ground_truth``, which has no text). Only ``doc_text``,
    the two text hashes and the ``gt_fields`` token fields change; schema, row order and every
    other column are verified unchanged.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    t = pq.read_table(src)
    cols = t.column_names
    names = t.column("filename").to_pylist()
    texts = t.column("doc_text").to_pylist() if "doc_text" in cols else None
    classes = t.column("expected").to_pylist() if "expected" in cols else [None] * t.num_rows
    new_texts: list[str | None] = []
    for i, name in enumerate(names):
        if texts is not None:
            hit = new_text_by_old.get(texts[i])
            # default (blind) has no class column: a text match must also be a restored filename
            if hit is not None and classes[i] not in (None, CLASS):
                hit = None
            if hit is not None and classes[i] is None and name not in new_text_by_filename:
                hit = None
        else:
            hit = new_text_by_filename.get(name) if classes[i] == CLASS else None
        new_texts.append(hit)
    changed = sum(x is not None for x in new_texts)
    touched: set[str] = set()
    out = t

    def put(col: str, values: list) -> None:
        nonlocal out
        i = out.schema.get_field_index(col)
        out = out.set_column(i, out.schema.field(i), pa.array(values, type=out.schema.field(i).type))
        touched.add(col)

    if texts is not None:
        put("doc_text", [n if n is not None else o for n, o in zip(new_texts, texts)])
    for col, fn in (("content_sha256", content_sha256), ("normalized_text_sha256", normalized_text_sha256)):
        if col in cols:
            old = t.column(col).to_pylist()
            put(col, [fn(n) if n is not None else o for n, o in zip(new_texts, old)])
    if "gt_fields" in cols:
        old = t.column("gt_fields").to_pylist()
        vals = []
        for n, o in zip(new_texts, old):
            if n is None:
                vals.append(o)
            else:
                tok = token_estimate(n)
                vals.append(_gt_fields_text(o, tok, context_window_band(float(tok))))
        put("gt_fields", vals)
    dst.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(out, dst)

    back = pq.read_table(dst)
    if back.schema != t.schema:
        raise AssertionError(f"{src.name}: schema changed")
    for name in cols:
        if name not in touched and not back.column(name).equals(t.column(name)):
            raise AssertionError(f"{src.name}: column {name} changed")
    for i, n in enumerate(new_texts):
        if n is None:
            for col in touched:
                if back.column(col)[i].as_py() != t.column(col)[i].as_py():
                    raise AssertionError(f"{src.name}: unrestored row {names[i]} changed in {col}")
    return changed


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def _jsonl_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line]


def _manifest_shas(text: str) -> dict[str, str]:
    """The ``path -> sha256`` table under a manifest's ``sha256 :`` line."""
    lines = text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.strip().rstrip(":").strip() == "sha256") + 1
    return dict(ln.split() for ln in lines[start:] if ln.strip())


def check_base(base_dir: Path) -> list[dict]:
    """Refuse a base other than v9.3, or one whose derived fields its own rules do not reproduce.

    Every file v9.3's pinned ``manifest.txt`` lists must match its checksum, so a stale or
    edited README, bundle or parquet file is never copied into the stage.
    """
    manifest = base_dir / "manifest.txt"
    if not manifest.is_file() or sha256_file(manifest) != BASE_MANIFEST_SHA256:
        raise SystemExit(f"{manifest} is not the v9.3 manifest ({BASE_MANIFEST_SHA256[:12]}); re-download the base")
    listed = _manifest_shas(manifest.read_text(encoding="utf-8"))
    stale = sorted(rel for rel, want in listed.items()
                   if not (base_dir / rel).is_file() or sha256_file(base_dir / rel) != want)
    if stale:
        raise SystemExit(f"base files differ from the v9.3 manifest: {stale[:5]}; re-download the base")
    gt = base_dir / "ground_truth_hardened.jsonl"
    if sha256_file(gt) != BASE_SIDECAR_SHA256:
        raise SystemExit(f"{gt} is not the v9.3 sidecar ({BASE_SIDECAR_SHA256[:12]}); re-download the base")
    rows = _jsonl_rows(gt)
    bad = [(r.get("filename"), p) for r in rows if r.get("expected") == CLASS for p in derived_problems(r)]
    if bad:
        raise AssertionError(f"base derived fields do not reproduce: {bad[:5]}")
    return rows


AMENDMENT_LINE = (
    "amendment  : correspondence header restoration: {n} Enron emails get their own Date / From / To / "
    "Cc / Subject / X-From / X-To / X-cc header lines back at the top of doc_text (old text kept as a "
    "suffix; hashes and token fields recomputed); rows, document_ids and labels unchanged"
)


def render_manifest(old: str, stage_dir: Path, restored: int) -> str:
    """The base manifest with this revision's amendment line and a recomputed sha table."""
    lines = old.splitlines()
    sha_idx = next(i for i, ln in enumerate(lines) if ln.strip().rstrip(":").strip() == "sha256")
    header = lines[:sha_idx] + [AMENDMENT_LINE.format(n=restored)]
    shas = {str(p.relative_to(stage_dir)): sha256_file(p) for p in sorted(stage_dir.rglob("*"))
            if p.is_file() and p.name != "manifest.txt"}
    return "\n".join(header + ["sha256     :", *[f"  {k}  {v}" for k, v in sorted(shas.items())], ""])


def build(base_dir: Path, stage_dir: Path, maildir_tar: Path) -> dict:
    """Recreate ``stage_dir`` from the v9.3 base with the correspondence headers restored.

    Returns the restoration counts, refusal reasons and per-file change counts. Writes
    ``header_restoration.jsonl`` (every restored row and its header lines) and
    ``header_restoration_refused.jsonl`` into the stage.
    """
    check_dirs(base_dir, stage_dir)
    rows = check_base(base_dir)
    corr = [r for r in rows if r.get("expected") == CLASS]
    files = read_maildir_files(maildir_tar, (r["filename"] for r in corr))
    results = restore_all(rows, files)
    restored = [x for x in results if x.new_text is not None]
    refused = [x for x in results if x.new_text is None]
    old_by_name = {r["filename"]: r["doc_text"] for r in corr}
    new_text_by_old = {old_by_name[x.filename]: x.new_text for x in restored}
    new_text_by_filename = {x.filename: x.new_text for x in restored}
    if len(new_text_by_old) != len(restored):
        raise AssertionError("two restored rows share one old text; a text match would be ambiguous")

    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    shutil.copytree(base_dir, stage_dir, ignore=shutil.ignore_patterns(".cache", ".gitattributes"))
    changes: dict[str, int] = {}
    for rel in JSONL_FILES:
        changes[rel] = rewrite_jsonl(base_dir / rel, stage_dir / rel, new_text_by_old)
    for p in sorted((base_dir / "parquet").rglob("*.parquet")):
        rel = str(p.relative_to(base_dir))
        if rel.startswith("parquet/fixtures/"):
            continue
        changes[rel] = rewrite_parquet(p, stage_dir / rel, new_text_by_filename, new_text_by_old)
    if changes["ground_truth_hardened.jsonl"] != len(restored):
        raise AssertionError("the sidecar change count differs from the restored row count")
    gt_parquet = sum(v for k, v in changes.items() if k.startswith("parquet/ground_truth/"))
    default_parquet = sum(v for k, v in changes.items() if k.startswith("parquet/default/"))
    if gt_parquet != len(restored) or default_parquet != len(restored):
        raise AssertionError(f"parquet change counts (ground_truth {gt_parquet}, default {default_parquet}) "
                             f"differ from the restored row count {len(restored)}")

    # every restored row: its old text is a suffix, and its derived fields reproduce
    for r in _jsonl_rows(stage_dir / "ground_truth_hardened.jsonl"):
        if r.get("filename") in new_text_by_filename and (
                not r["doc_text"].endswith(old_by_name[r["filename"]]) or derived_problems(r)):
            raise AssertionError(f"restored row {r['filename']} fails its own checks")

    (stage_dir / RESTORED_FILE).write_text("".join(
        json.dumps({"document_id": x.document_id, "filename": x.filename,
                    "header_lines": list(x.header_lines)}, ensure_ascii=False) + "\n"
        for x in sorted(restored, key=lambda x: x.document_id)), encoding="utf-8")
    (stage_dir / REFUSED_FILE).write_text("".join(
        json.dumps({"document_id": x.document_id, "filename": x.filename, "reason": x.reason},
                   ensure_ascii=False) + "\n"
        for x in sorted(refused, key=lambda x: x.document_id)), encoding="utf-8")

    shutil.copyfile(CARD_SRC, stage_dir / "README.md")
    shutil.copyfile(CHANGELOG_SRC, stage_dir / "CHANGELOG.md")
    if TAG not in (stage_dir / "README.md").read_text(encoding="utf-8") \
            or f"## [{TAG}]" not in (stage_dir / "CHANGELOG.md").read_text(encoding="utf-8"):
        raise AssertionError("the card or CHANGELOG does not describe the header restoration")

    rewritten = set(changes) | {RESTORED_FILE, REFUSED_FILE, "README.md", "CHANGELOG.md"}
    untouched = [p for p in base_dir.rglob("*") if p.is_file() and ".cache" not in p.parts
                 and str(p.relative_to(base_dir)) not in rewritten
                 and p.name not in ("manifest.txt", ".gitattributes")]
    for p in untouched:
        if sha256_file(p) != sha256_file(stage_dir / p.relative_to(base_dir)):
            raise AssertionError(f"untouched file changed: {p.relative_to(base_dir)}")
    (stage_dir / "manifest.txt").write_text(
        render_manifest((base_dir / "manifest.txt").read_text(encoding="utf-8"), stage_dir, len(restored)),
        encoding="utf-8")
    reasons: dict[str, int] = {}
    for x in refused:
        reasons[x.reason] = reasons.get(x.reason, 0) + 1
    return {"correspondence_rows": len(corr), "maildir_files_found": len(files),
            "restored": len(restored), "refused": len(refused), "refused_by_reason": reasons,
            "changes": changes, "untouched_identical": len(untouched),
            "manifest_entries": verify_manifest(stage_dir)}


def _tree(api: Any, revision: str) -> dict[str, str]:
    """``{path: sha}`` of every file at ``revision`` (LFS sha256, else the git blob id)."""
    return {f.path: (f.lfs.sha256 if getattr(f, "lfs", None) else f.blob_id)
            for f in api.list_repo_tree(REPO_ID, repo_type="dataset", revision=revision, recursive=True)
            if hasattr(f, "size")}


def ensure_branch(api: Any, branch: str = BRANCH) -> str:
    """Return the head of ``branch``, a commit whose files are exactly ``BASE_REVISION``'s.

    The branch is created at ``BASE_REVISION``. If the Hub refuses that with a server error, it
    is created at ``main`` instead, but only when ``main``'s files equal the base's (``main`` then
    differs by history alone). An existing branch is reused only when its files still equal the
    base's, i.e. nothing was committed on it yet; anything else is refused, never moved.
    """
    from huggingface_hub.errors import HfHubHTTPError

    def head() -> str | None:
        refs = api.list_repo_refs(REPO_ID, repo_type="dataset").branches
        return next((b.target_commit for b in refs if b.name == branch), None)

    base = _tree(api, BASE_REVISION)
    current = head()
    if current is None:
        try:
            api.create_branch(REPO_ID, repo_type="dataset", branch=branch, revision=BASE_REVISION)
        except HfHubHTTPError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", 0) or 0
            if status < 500 or _tree(api, "main") != base:
                raise
            api.create_branch(REPO_ID, repo_type="dataset", branch=branch)
        current = head()
    if current is None or _tree(api, current) != base:
        raise SystemExit(f"branch {branch} is at {current}, whose files are not v9.3's; refusing to commit on it")
    return current


def publish(stage_dir: Path, token: str, *, branch: str = BRANCH, message: str) -> str:
    """Commit the stage on ``branch`` (see ``ensure_branch``) and verify the uploaded bytes.

    Never touches ``main`` or a tag, and refuses a stage with refused rows (a partial
    restoration). Returns the new commit SHA. A failure after the commit
    leaves the branch on the Hub.
    """
    if branch == "main":
        raise SystemExit("refusing to commit on main; publish on a branch")
    refused = stage_dir / REFUSED_FILE
    if not refused.is_file() or refused.read_text(encoding="utf-8").strip():
        raise SystemExit(f"{refused} is missing or lists refused rows; publish only a complete stage")
    from huggingface_hub import CommitOperationAdd, HfApi, hf_hub_download

    api = HfApi(token=token)
    check_manifest_covers(stage_dir)
    parent = ensure_branch(api, branch)
    files = [p for p in sorted(stage_dir.rglob("*")) if p.is_file()]
    ci = api.create_commit(REPO_ID, repo_type="dataset", revision=branch, parent_commit=parent,
                           operations=[CommitOperationAdd(str(p.relative_to(stage_dir)), str(p)) for p in files],
                           commit_message=message)
    for p in files:
        rel = str(p.relative_to(stage_dir))
        got = sha256_file(Path(hf_hub_download(REPO_ID, rel, repo_type="dataset", revision=ci.oid,
                                               token=token, force_download=True)))
        if got != sha256_file(p):
            raise AssertionError(f"Hub copy of {rel} at {ci.oid} differs from the stage")
    return ci.oid


def main() -> int:
    """Build the stage (``--download`` fetches the base); publish only with ``--publish --tag``."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base-dir", type=Path, default=BASE_DIR_DEFAULT)
    ap.add_argument("--stage-dir", type=Path, default=STAGE_DIR_DEFAULT)
    ap.add_argument("--maildir-tar", type=Path, required=True,
                    help=f"the CMU Enron tarball ({MAILDIR_URL})")
    ap.add_argument("--download", action="store_true", help="fetch the v9.3 base from the Hub")
    ap.add_argument("--publish", action="store_true",
                    help=f"create the Hub branch {BRANCH} at v9.3 and commit the stage on it (HF_TOKEN)")
    args = ap.parse_args()
    if args.download:
        from huggingface_hub import snapshot_download

        snapshot_download(REPO_ID, repo_type="dataset", revision=BASE_REVISION, local_dir=str(args.base_dir))
    print(json.dumps(build(args.base_dir, args.stage_dir, args.maildir_tar), indent=2))
    if args.publish:
        import os

        print("published", publish(args.stage_dir, os.environ["HF_TOKEN"],
                                   message="Restore the correspondence email headers into doc_text"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
