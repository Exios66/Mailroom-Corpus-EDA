"""Document renders: a PDF of every ``doc_text``, laid out like the document it came from.

The corpus ships text only. This module prints each document to a US Letter PDF so a reader
can see it the way it looked: a fixed-width system notice stays fixed-width, an email shows
its header block, and a filing or agreement is set as a legal document (centered all-caps
titles, justified paragraphs, bold where the source text marks it, tables, a dotted-leader
table of contents). Every page carries one footer line in the bottom margin, outside the
document body: the dataset, the release, the ``document_id``, the first 12 hex digits of the
text's sha256, and ``page n of N``.

**Blind safety.** Renders accompany the blind ``default`` config, so nothing in a render may
reveal a label. The layout is chosen from the text alone (:func:`detect_style`); the renderer
never sees ``filename`` (some filenames name the class), the class, the subclass or the source
corpus, and the footer prints only the identifiers above. The ``renders`` table holds
``document_id``, the PDF, its page count and two hashes; nothing else.

**Fidelity.** Rendering changes layout, never words: the visible text of the HTML equals
``doc_text`` up to whitespace and the markdown markers some sources carry (``**``, leading
``#``, table pipes and separator rows). :func:`visible_text` / :func:`fidelity_key` express
that rule and the tests hold every row of the snapshot to it. Carriage returns become line
ends and C0 control characters are dropped from the layout (the v10 cleanup does the same to
``doc_text`` itself).

**Determinism.** Chromium writes the print time into ``/CreationDate`` and ``/ModDate``; both
are pinned (:data:`PINNED_PDF_DATE`, same byte length, so no offset moves), and the same text,
identifiers, fonts and Chromium build give the same bytes. The manifest records the renderer
version and the Chromium version. Fonts are the metric-compatible Liberation faces, falling
back to Times New Roman / Arial / Courier New where those are not installed.

Nothing here uploads. ``scripts/build/render_documents.py`` writes the PDFs, the ``renders``
parquet config and its manifest into a local directory; a release build decides whether and
when they ship (see ``docs/plans/document-renders.md``).
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

#: bump when a layout change alters any PDF; recorded in the manifest and the index
RENDERER_VERSION = "3"  # 3: a bold span cut by a gap or TOC split keeps its markers paired
#: ``/CreationDate`` and ``/ModDate`` are rewritten to this (Chromium writes the print time)
PINNED_PDF_DATE = b"D:20000101000000+00'00'"
_PDF_DATE = re.compile(rb"D:\d{14}[+\-Z]\d{2}'\d{2}'")
STYLES = ("email", "fixed", "plain", "legal")
PAGE = {"format": "Letter", "margin": {"top": "1in", "bottom": "0.9in", "left": "1in", "right": "1in"}}
#: the renders config shard size cap (bytes of PDF per parquet file)
SHARD_BYTES = 256 * 1024 * 1024

# ---------------------------------------------------------------------------
# text normalisation and style detection (text only: never a label)
# ---------------------------------------------------------------------------

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_EMAIL_KEYS = ("Date", "From", "To", "Cc", "Bcc", "Subject", "Sent", "X-From", "X-To", "X-cc", "X-bcc")
_EMAIL_HEADER = re.compile(r"^(" + "|".join(re.escape(k) for k in _EMAIL_KEYS) + r"):[ \t]?(.*)$")
_RULE = re.compile(r"^\s*([=\-])\1{19,}\s*$")
_ALIGNED = re.compile(r"^\s*[A-Za-z][^:\n]{0,40}:\s{2,}\S")


def normalize(text: str) -> str:
    """``text`` with CRLF / CR as LF, C0 control characters (but tab and LF) removed, BOM dropped."""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\ufeff", "")
    return _CONTROL.sub("", t)


def _email_header_len(lines: Sequence[str]) -> int:
    """Number of leading lines that form an email header block (0 if the text is no email)."""
    n = 0
    while n < len(lines) and _EMAIL_HEADER.match(lines[n]):
        n += 1
    return n


def detect_style(text: str) -> str:
    """``email``, ``fixed``, ``plain`` or ``legal``, from the text alone.

    * ``email``: the text opens with mail header lines (``Subject:``, ``From:``, ``Date:`` ...).
    * ``fixed``: a fixed-width printout: a rule line of 20+ ``=`` or ``-``, or three aligned
      ``Label:   value`` lines, in the first 60 lines.
    * ``plain``: hard-wrapped plain text (a message body, a memo): its first 150 non-empty
      lines are all at most 100 characters, and it carries no markdown structure (a
      ``**bold**`` span or a ``| table |`` row makes it ``legal``).
    * ``legal``: everything else (agreements, filings, forms and letters in prose).
    """
    lines = normalize(text).lstrip("\n").split("\n")
    if _email_header_len(lines) >= 1:
        return "email"
    head = lines[:60]
    if any(_RULE.match(x) for x in head) or sum(1 for x in head if _ALIGNED.match(x)) >= 3:
        return "fixed"
    filled = [x for x in lines if x.strip()][:150]
    marked = any(_BOLD.search(x) or _TABLE_ROW.match(x) for x in lines)
    if filled and not marked and max(len(x.rstrip()) for x in filled) <= 100:
        return "plain"
    return "legal"


# ---------------------------------------------------------------------------
# HTML layout
# ---------------------------------------------------------------------------

#: ``**bold**`` as markdown writes it; ``[**]`` / ``[***]`` redaction marks are not bold
_BOLD = re.compile(r"(?<![*\[])\*\*(?=[^\s*\]])([^*\n]*?[^\s*\[])\*\*(?![*\]])")
_MD_HEADING = re.compile(r"^#{1,6}\s+")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _is_sep_row(line: str) -> bool:
    """A markdown table separator row (``|---|---|``): dashes with at least one pipe. A bare dash
    rule is not one; it stays as written."""
    return "|" in line and bool(_TABLE_SEP.match(line))
_TOC_SPLIT = re.compile(r"\s{2,}(?=(?:SECTION|Section|ARTICLE|Article)\s+[0-9IVXLC])")
_TOC_ENTRY = re.compile(r"^((?:SECTION|Section|ARTICLE|Article)\s.{1,140}?)\s{2,}([0-9]{1,3}|[ivxlc]{1,6})$")
_GAP = re.compile(r"[ \t]{3,}")


_BOLD_SPAN = re.compile(r"(?<![*\[])\*\*(?=[^\s*\]])([^*]{0,600}?[^\s*\[])\*\*(?![*\]])")


def _split_bold(text: str) -> str:
    """Close and reopen a ``**bold**`` span that runs over a few lines, so each line is whole."""
    def per_line(m: re.Match) -> str:
        inner = m.group(1)
        if "\n" not in inner or inner.count("\n") > 8:
            return m.group(0)
        return "\n".join(f"**{x.strip()}**" if x.strip() else x for x in inner.split("\n"))
    return _BOLD_SPAN.sub(per_line, text)


def _split_whole(line: str, sep: re.Pattern) -> list[str]:
    """``line`` split at ``sep``; a ``**bold**`` span the split cuts is closed and reopened, so
    each part keeps its markers paired and the layout drops them."""
    cuts = [(m.start(), m.end()) for m in sep.finditer(line)]
    if not cuts:
        return [line]
    spans = [m.span() for m in _BOLD.finditer(line)]
    bounds = [0] + [e for _, e in cuts]
    ends = [b for b, _ in cuts] + [len(line)]
    parts = []
    for a, b in zip(bounds, ends):
        part = line[a:b]
        if any(x < a < y for x, y in spans) and part.strip():
            part = "**" + part.lstrip()
        if any(x < b < y for x, y in spans) and part.strip():
            part = part.rstrip() + "**"
        parts.append(part)
    return parts


def _inline(text: str) -> str:
    """Escape ``text`` and turn ``**bold**`` into ``<b>``; any other asterisk is kept as written."""
    return _BOLD.sub(lambda m: f"<b>{m.group(1)}</b>", html.escape(text, quote=False))


def _is_title(line: str) -> bool:
    letters = re.sub(r"[^A-Za-z]", "", line)
    return len(line) <= 100 and len(letters) >= 2 and letters.isupper()


def _source_lines(text: str) -> list[str]:
    """The text's lines, with a table of contents that was run together on one line split apart."""
    lines: list[str] = []
    for line in _split_bold(text).split("\n"):
        if len(_TOC_SPLIT.findall(line)) >= 2:
            lines.extend(_split_whole(line, _TOC_SPLIT))
        else:
            lines.append(line)
    return lines


def _line_block(line: str) -> tuple[str, str]:
    """The block one non-table line makes: gap, toc, heading, title or para."""
    s = line.strip()
    if not s or _is_sep_row(s):
        return ("gap", "")
    if _TOC_ENTRY.match(s):
        return ("toc", s)
    if _MD_HEADING.match(s):
        return ("heading", _MD_HEADING.sub("", s))
    if _is_title(_BOLD.sub(r"\1", s)):
        return ("title", s)
    return ("para", s)


def _centre_cover_lines(blocks: list[tuple[str, str]]) -> None:
    """Make cover-page lines ("dated as of ...", "among", "and") set between two titles titles too:
    a run of one to three short paragraphs with a title on each side."""
    solid = [k for k, b in enumerate(blocks) if b[0] != "gap"]
    j = 0
    while j < len(solid):
        if blocks[solid[j]][0] != "title":
            j += 1
            continue
        k = j + 1
        while k < len(solid) and k - j <= 4 and blocks[solid[k]][0] == "para" and len(blocks[solid[k]][1]) <= 60:
            k += 1
        run = solid[j + 1:k]
        if 1 <= len(run) <= 3 and k < len(solid) and blocks[solid[k]][0] == "title":
            for idx in run:
                blocks[idx] = ("title", blocks[idx][1])
        j = k if run else j + 1


def _legal_blocks(text: str) -> list[tuple[str, str]]:
    """``(kind, raw)`` blocks of a legal text: title, heading, para, toc, table, gap."""
    lines = _source_lines(text)
    blocks: list[tuple[str, str]] = []
    i = 0
    while i < len(lines):
        if not _TABLE_ROW.match(lines[i]):
            blocks.append(_line_block(lines[i]))
            i += 1
            continue
        start = i
        while i < len(lines) and (_TABLE_ROW.match(lines[i]) or _is_sep_row(lines[i])):
            i += 1
        blocks.append(("table", "\n".join(lines[start:i])))
    _centre_cover_lines(blocks)
    return blocks


def _table_html(raw: str) -> str:
    rows = [r for r in raw.split("\n") if not _is_sep_row(r)]
    out = []
    for r in rows:
        cells = r.strip().strip("|").split("|")
        out.append("<tr>" + "".join(f"<td>{_inline(c.strip())}</td>" for c in cells) + "</tr>")
    return '<table class="t">' + "".join(out) + "</table>"


def _legal_html(text: str) -> str:
    out = []
    for kind, s in _legal_blocks(text):
        if kind == "gap":
            continue
        if kind == "table":
            out.append(_table_html(s))
        elif kind == "toc":
            m = _TOC_ENTRY.match(s)
            label = re.sub(r"\s+", " ", m.group(1))
            out.append(f'<div class="toc"><span>{_inline(label)}</span><i></i><span>{m.group(2)}</span></div>')
        elif kind == "title":
            out.append(f'<div class="title">{"<br>".join(_inline(p) for p in _split_whole(s, _GAP))}</div>')
        elif kind == "heading":
            out.append(f'<div class="heading">{_inline(" ".join(s.split()))}</div>')
        else:
            parts = [_inline(" ".join(p.split())) for p in _split_whole(s, _GAP)]
            cls = "para just" if len(s) > 160 and len(parts) == 1 else "para"
            out.append(f'<p class="{cls}">{"<br>".join(parts)}</p>')
    return "\n".join(out)


def _email_html(text: str) -> str:
    lines = text.lstrip("\n").split("\n")
    n = _email_header_len(lines)
    rows = []
    for line in lines[:n]:
        k, v = _EMAIL_HEADER.match(line).groups()
        rows.append(f"<tr><th>{html.escape(k)}:</th><td>{html.escape(v)}</td></tr>")
    body = "\n".join(lines[n:]).strip("\n")
    return (f'<table class="mailhead">{"".join(rows)}</table><hr class="mailrule">'
            f'<div class="mailbody">{html.escape(body)}</div>')


def _fixed_html(text: str) -> str:
    return f'<div class="fixed">{html.escape(text.strip(chr(10)))}</div>'


def _plain_html(text: str) -> str:
    return f'<div class="mailbody">{html.escape(text.strip(chr(10)))}</div>'


CSS = """
@page { size: Letter; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: #fff; color: #111; }
body { -webkit-print-color-adjust: exact; }
.legal { font: 12pt/1.38 'Liberation Serif', 'Times New Roman', Times, serif; }
.legal .title { text-align: center; font-weight: 700; margin: 0 0 6pt; }
.legal .heading { font-weight: 700; margin: 10pt 0 6pt; }
.legal .para { margin: 0 0 8pt; overflow-wrap: anywhere; }
.legal .just { text-align: justify; }
.legal .toc { display: flex; gap: 4pt; margin: 0 0 2pt 18pt; }
.legal .toc i { flex: 1; border-bottom: 1pt dotted #777; margin-bottom: 4pt; }
.legal table.t { border-collapse: collapse; margin: 4pt 0 10pt; width: 100%; font-size: 10.5pt; }
.legal table.t td { border: 0.6pt solid #888; padding: 2pt 5pt; vertical-align: top; }
.fixed { font: 10pt/1.32 'Liberation Mono', 'Courier New', Courier, monospace; white-space: pre-wrap;
         overflow-wrap: anywhere; }
.email { font: 10.5pt/1.4 'Liberation Sans', Arial, Helvetica, sans-serif; }
.email table.mailhead { border-collapse: collapse; margin-bottom: 6pt; }
.email table.mailhead th { text-align: left; vertical-align: top; padding: 1pt 10pt 1pt 0;
                           font-weight: 700; white-space: nowrap; }
.email table.mailhead td { padding: 1pt 0; overflow-wrap: anywhere; }
.email hr.mailrule { border: 0; border-top: 1.2pt solid #333; margin: 4pt 0 12pt; }
.email .mailbody, .plain .mailbody { white-space: pre-wrap; overflow-wrap: anywhere; }
.plain { font: 10.5pt/1.4 'Liberation Sans', Arial, Helvetica, sans-serif; }
"""


def body_html(text: str, style: str | None = None) -> tuple[str, str]:
    """``(style, inner html)`` for ``text``; ``style`` defaults to :func:`detect_style`."""
    t = normalize(text)
    style = style or detect_style(t)
    if style not in STYLES:
        raise ValueError(f"unknown style {style!r}; expected one of {STYLES}")
    inner = {"email": _email_html, "fixed": _fixed_html, "plain": _plain_html, "legal": _legal_html}[style](t)
    return style, f'<main class="{style}">{inner}</main>'


def page_html(text: str, document_id: str, style: str | None = None) -> tuple[str, str]:
    """``(style, full html page)``; the page ``<title>`` (the PDF Title) is the ``document_id``."""
    style, body = body_html(text, style)
    return style, (f"<!doctype html><html><head><meta charset=\"utf-8\"><title>{html.escape(document_id)}"
                   f"</title><style>{CSS}</style></head><body>{body}</body></html>")


@dataclass(frozen=True)
class Ident:
    """What the footer prints: no label, no filename, no source corpus."""

    dataset: str
    release: str
    document_id: str
    text_sha256: str

    def footer_text(self) -> str:
        return (f"{self.dataset} \u00b7 {self.release} \u00b7 {self.document_id} \u00b7 "
                f"sha256 {self.text_sha256[:12]}")


def footer_template(ident: Ident) -> str:
    """Chromium footer: one small grey line inside the bottom margin, below the document body."""
    return ("<div style=\"width:100%;padding:0 1in 0.32in;font:7.5pt 'Liberation Sans',Arial,sans-serif;"
            "color:#767676;display:flex;justify-content:space-between;-webkit-print-color-adjust:exact\">"
            f"<span>{html.escape(ident.footer_text())}</span>"
            "<span>page <span class=\"pageNumber\"></span> of <span class=\"totalPages\"></span></span></div>")


# ---------------------------------------------------------------------------
# fidelity: the words of a render are the words of doc_text
# ---------------------------------------------------------------------------

_TAG = re.compile(r"<[^>]+>")


def fidelity_key(text: str, style: str | None = None) -> str:
    """``text`` reduced to what its render must show: whitespace collapsed and, in the ``legal``
    layout only, the markdown markers it interprets (``**bold**``, leading ``#``, table pipes and
    separator rows) dropped."""
    t = normalize(text)
    if (style or detect_style(t)) != "legal":
        return " ".join(t.split())
    kept = []
    for line in _split_bold(t).split("\n"):
        if _is_sep_row(line):
            continue
        line = _MD_HEADING.sub("", line.strip())
        if _TABLE_ROW.match(line):
            line = " ".join(c.strip() for c in line.strip().strip("|").split("|"))
        kept.append(_BOLD.sub(r"\1", line))
    return " ".join(" ".join(kept).split())


def visible_text(body: str) -> str:
    """The words a reader sees in ``body`` html (tags dropped, entities decoded, whitespace collapsed)."""
    s = re.sub(r"</(td|th|tr|p|div|span)>|<br>|<hr[^>]*>", " ", body)
    s = html.unescape(_TAG.sub("", s))
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def pin_dates(pdf: bytes) -> bytes:
    """``pdf`` with its ``/CreationDate`` and ``/ModDate`` values set to :data:`PINNED_PDF_DATE`."""
    def fix(key: bytes, data: bytes) -> bytes:
        return re.sub(rb"(/" + key + rb" \()" + _PDF_DATE.pattern + rb"(\))",
                      lambda m: m.group(1) + PINNED_PDF_DATE + m.group(2), data)
    out = fix(b"ModDate", fix(b"CreationDate", pdf))
    if len(out) != len(pdf):  # a length change would break the xref offsets
        raise ValueError("pinning the PDF dates changed its length")
    return out


_PAGE_OBJ = re.compile(rb"/Type\s*/Page(?![a-zA-Z])")


def page_count(pdf: bytes) -> int:
    """Number of page objects in ``pdf``."""
    return len(_PAGE_OBJ.findall(pdf))


def default_chromium() -> str | None:
    """A Chromium to launch: ``$MAILROOM_CHROMIUM``, the cloud image's, or Playwright's own (None)."""
    import os

    env = os.environ.get("MAILROOM_CHROMIUM")
    if env:
        return env
    cloud = Path("/opt/pw-browsers/chromium")
    return str(cloud) if cloud.exists() else None


class Renderer:
    """A headless Chromium that prints documents; use as a context manager."""

    def __init__(self, executable_path: str | None = None):
        self.executable_path = executable_path if executable_path is not None else default_chromium()
        self._pw = self._browser = self._page = None

    def __enter__(self) -> Self:
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        try:
            kw = {"executable_path": self.executable_path} if self.executable_path else {}
            self._browser = self._pw.chromium.launch(**kw)
            self._page = self._browser.new_page()
        except BaseException:
            self.__exit__()  # a failed start must not leave Playwright running in this thread
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        try:
            if self._browser:
                self._browser.close()
        finally:
            if self._pw:
                self._pw.stop()
            self._pw = self._browser = self._page = None

    @property
    def chromium_version(self) -> str:
        return self._browser.version if self._browser else ""

    def render(self, text: str, ident: Ident, style: str | None = None) -> tuple[bytes, str]:
        """``(pdf bytes, style)`` for one document."""
        style, page = page_html(text, ident.document_id, style)
        self._page.set_content(page, wait_until="load")
        pdf = self._page.pdf(format=PAGE["format"], margin=PAGE["margin"], print_background=True,
                             display_header_footer=True, header_template="<span></span>",
                             footer_template=footer_template(ident))
        return pin_dates(pdf), style


# ---------------------------------------------------------------------------
# corpus I/O
# ---------------------------------------------------------------------------


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def text_sha256(text: str) -> str:
    """The ``content_sha256`` rule: sha256 of the utf-8 ``doc_text``."""
    return sha256_bytes((text or "").encode("utf-8"))


_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")


def load_documents(root: Path) -> list[dict[str, str]]:
    """``[{document_id, split, doc_text}]`` from a parquet root (``<root>/default/<split>/*.parquet``).

    A v10 stage's ``default`` carries ``document_id``; the v9.x snapshot's does not, so its ids
    come from ``ground_truth`` (joined on ``filename``, which is then dropped). Sorted by
    ``(split, document_id)``.
    """
    import pyarrow.parquet as pq

    root = Path(root)
    if (root / "parquet").is_dir():
        root = root / "parquet"
    ids: dict[str, str] = {}
    docs: list[dict[str, str]] = []
    for split in ("train", "test"):
        for f in sorted((root / "default" / split).glob("*.parquet")):
            t = pq.read_table(f)
            cols = t.schema.names
            if "document_id" not in cols and not ids:
                for g in sorted((root / "ground_truth").glob("*/*.parquet")):
                    gt = pq.read_table(g, columns=["filename", "document_id"]).to_pylist()
                    ids.update({r["filename"]: r["document_id"] for r in gt})
            for r in t.select([c for c in ("document_id", "filename", "doc_text") if c in cols]).to_pylist():
                did = r.get("document_id") or ids.get(r.get("filename", ""))
                if not did:
                    raise SystemExit(f"no document_id for {r.get('filename')!r} in {f}")
                docs.append({"document_id": did, "split": split, "doc_text": r["doc_text"] or ""})
    if not docs:
        raise SystemExit(f"no default parquet under {root}")
    seen = [d["document_id"] for d in docs]
    bad = [i for i in seen if not _SAFE_ID.match(i)]
    if bad:  # ids name files under --out: no separators, dots or other path syntax
        raise SystemExit(f"{len(bad)} document_ids are not safe file names (first: {bad[0]!r})")
    if len(set(seen)) != len(seen):
        raise SystemExit("document_id is not unique in the input")
    return sorted(docs, key=lambda d: (d["split"], d["document_id"]))


INDEX = "index.jsonl"


def _read_index(out: Path) -> dict[str, dict[str, Any]]:
    p = Path(out) / INDEX
    if not p.exists():
        return {}
    return {r["document_id"]: r for r in map(json.loads, p.read_text(encoding="utf-8").splitlines()) if r}


def _write_index(out: Path, index: Mapping[str, Mapping[str, Any]]) -> None:
    lines = [json.dumps(index[k], sort_keys=True) for k in sorted(index)]
    final = Path(out) / INDEX
    tmp = final.with_name(INDEX + ".tmp")  # write then rename: an interrupted write never truncates the index
    tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    tmp.replace(final)


_WORKER: Renderer | None = None
#: documents per pool task: small enough for steady progress, large enough to amortise IPC
CHUNK = 20


def _worker_start(chromium: str | None) -> None:
    """Pool initializer: one browser per worker process, closed when the process exits."""
    import atexit

    global _WORKER
    _WORKER = Renderer(chromium).__enter__()
    atexit.register(_WORKER.__exit__, None, None, None)


def _render_one(r: Renderer, d: Mapping[str, str], out: Path, dataset: str, release: str) -> dict[str, Any]:
    sha = text_sha256(d["doc_text"])
    pdf, style = r.render(d["doc_text"], Ident(dataset, release, d["document_id"], sha))
    (Path(out) / "pdf" / f"{d['document_id']}.pdf").write_bytes(pdf)
    return {"document_id": d["document_id"], "split": d["split"], "text_sha256": sha,
            "pdf_sha256": sha256_bytes(pdf), "pages": page_count(pdf), "bytes": len(pdf), "style": style,
            "renderer_version": RENDERER_VERSION, "chromium": r.chromium_version,
            "dataset": dataset, "release": release}


def _render_task(args: tuple[list[dict[str, str]], str, str, str]) -> list[dict[str, Any]]:
    docs, out, dataset, release = args
    return [_render_one(_WORKER, d, Path(out), dataset, release) for d in docs]


def _worker_version() -> str:
    return _WORKER.chromium_version if _WORKER else ""


def _is_fresh(rec: Mapping[str, Any] | None, d: Mapping[str, str], pdf: Path, dataset: str, release: str,
              browser: str) -> bool:
    """Whether ``rec`` is a current render of ``d``: same inputs, same Chromium build, file intact."""
    return bool(rec and rec["text_sha256"] == text_sha256(d["doc_text"]) and rec["split"] == d["split"]
                and rec["renderer_version"] == RENDERER_VERSION and rec["dataset"] == dataset
                and rec["release"] == release and rec.get("chromium") == browser
                and pdf.exists() and sha256_bytes(pdf.read_bytes()) == rec["pdf_sha256"])


def render_documents(docs: Sequence[Mapping[str, str]], out: Path, *, dataset: str, release: str,
                     workers: int = 1, chromium: str | None = None, progress: bool = True) -> dict[str, Any]:
    """Render every doc into ``<out>/pdf/<document_id>.pdf``; reuse a render whose inputs match.

    A render is reused when its index entry has the same text sha256, split, renderer version,
    Chromium build, dataset and release and the file on disk still has the recorded sha256.
    ``workers > 1`` renders in that many fresh (spawned) processes, one browser each. The index
    is saved after every task, so an interrupted run resumes where it stopped. Returns a summary.
    """
    import contextlib
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor, as_completed

    out = Path(out)
    (out / "pdf").mkdir(parents=True, exist_ok=True)
    index = _read_index(out)
    wanted = {d["document_id"] for d in docs}
    for stale in set(index) - wanted:  # a document no longer in the input
        index.pop(stale)
        (out / "pdf" / f"{stale}.pdf").unlink(missing_ok=True)
    done = 0
    todo: list[dict[str, str]] = []

    def absorb(recs: Sequence[Mapping[str, Any]]) -> None:
        nonlocal done
        for rec in recs:
            index[rec["document_id"]] = dict(rec)
        done += len(recs)
        _write_index(out, index)
        if progress:
            print(f"rendered {done}/{len(todo)}", flush=True)

    with contextlib.ExitStack() as stack:
        # the browser starts first: a reused render must come from the same Chromium build
        if workers <= 1:
            r = stack.enter_context(Renderer(chromium))
            browser = r.chromium_version
        else:
            pool = stack.enter_context(ProcessPoolExecutor(
                max_workers=workers, initializer=_worker_start, initargs=(chromium,),
                mp_context=multiprocessing.get_context("spawn")))
            browser = pool.submit(_worker_version).result()
        todo = [dict(d) for d in docs
                if not _is_fresh(index.get(d["document_id"]), d, out / "pdf" / f"{d['document_id']}.pdf",
                                 dataset, release, browser)]
        _write_index(out, index)
        todo.sort(key=lambda d: -len(d["doc_text"]))  # biggest first, so the workers finish together
        chunks = [todo[k:k + CHUNK] for k in range(0, len(todo), CHUNK)]
        if workers <= 1:
            for chunk in chunks:
                absorb([_render_one(r, d, out, dataset, release) for d in chunk])
        else:
            futures = [pool.submit(_render_task, (chunk, str(out), dataset, release)) for chunk in chunks]
            for fut in as_completed(futures):
                absorb(fut.result())
    return {"documents": len(docs), "rendered": len(todo), "reused": len(docs) - len(todo),
            "chromium": sorted({index[d["document_id"]].get("chromium", "") for d in docs})}


# ---------------------------------------------------------------------------
# the renders config (parquet, one row per document, split-aligned with default)
# ---------------------------------------------------------------------------

RENDERS_COLUMNS = ("document_id", "pdf", "page_count", "pdf_sha256", "text_sha256")


def renders_schema():
    import pyarrow as pa

    return pa.schema([("document_id", pa.string()),
                      ("pdf", pa.struct([("bytes", pa.binary()), ("path", pa.string())])),
                      ("page_count", pa.int32()), ("pdf_sha256", pa.string()), ("text_sha256", pa.string())])


def renders_features() -> dict[str, Any]:
    """``dataset_info.json`` features: ``pdf`` is a ``datasets.Pdf`` so the Hub viewer shows it."""
    return {"document_id": {"dtype": "string", "_type": "Value"}, "pdf": {"_type": "Pdf"},
            "page_count": {"dtype": "int32", "_type": "Value"},
            "pdf_sha256": {"dtype": "string", "_type": "Value"},
            "text_sha256": {"dtype": "string", "_type": "Value"}}


def _shards(recs: Sequence[Mapping[str, Any]], cap: int) -> list[list[Mapping[str, Any]]]:
    shards: list[list[Mapping[str, Any]]] = [[]]
    size = 0
    for r in recs:
        if shards[-1] and size + r["bytes"] > cap:
            shards.append([])
            size = 0
        shards[-1].append(r)
        size += r["bytes"]
    return shards


def write_renders_config(out: Path, docs: Sequence[Mapping[str, str]], *, shard_bytes: int = SHARD_BYTES,
                         dataset: str | None = None, release: str | None = None) -> dict[str, Any]:
    """Write ``<out>/parquet/renders/<split>/*.parquet``, its ``dataset_info.json`` and
    ``<out>/renders_manifest.json`` (sha256 of every file); return the manifest.

    Every doc must have a current render (run :func:`render_documents` first); given ``dataset``
    and ``release``, each render must carry them, so a config never adopts another run's PDFs. No
    PDF may exceed ``shard_bytes``. Rows are in ``document_id`` order; the same PDFs give
    byte-identical parquet. The old manifest goes first and the new one is written last, so a
    manifest only ever sits beside the complete config it hashes.
    """
    import shutil

    import pyarrow as pa
    import pyarrow.parquet as pq

    from .v10_build import PARQUET_OPTIONS

    out = Path(out)
    index = _read_index(out)
    missing = [d["document_id"] for d in docs if d["document_id"] not in index
               or index[d["document_id"]]["text_sha256"] != text_sha256(d["doc_text"])]
    if missing:
        raise SystemExit(f"{len(missing)} documents have no current render (first: {missing[0]})")
    for want, key in ((dataset, "dataset"), (release, "release")):
        other = sorted({index[d["document_id"]][key] for d in docs} - {want}) if want is not None else []
        if other:
            raise SystemExit(f"renders under {out} were made for {key} {other[0]!r}, not {want!r}; "
                             "re-render them for this run")
    for d in docs:  # check every PDF before the old config is removed
        p = out / "pdf" / f"{d['document_id']}.pdf"
        pdf = p.read_bytes() if p.exists() else None
        if pdf is None or sha256_bytes(pdf) != index[d["document_id"]]["pdf_sha256"]:
            raise SystemExit(f"{d['document_id']}.pdf is missing or changed on disk since it was rendered")
        if len(pdf) > shard_bytes:
            raise SystemExit(f"{d['document_id']}.pdf is {len(pdf):,} bytes, over the {shard_bytes:,}-byte shard cap")
    (out / "renders_manifest.json").unlink(missing_ok=True)
    cdir = out / "parquet" / "renders"
    if cdir.exists():
        shutil.rmtree(cdir)
    schema = renders_schema()
    rows: dict[str, int] = {}
    for split in ("train", "test"):
        recs = sorted((index[d["document_id"]] for d in docs if d["split"] == split),
                      key=lambda r: r["document_id"])
        if not recs:
            continue
        rows[split] = len(recs)
        shards = _shards(recs, shard_bytes)
        (cdir / split).mkdir(parents=True, exist_ok=True)
        for k, shard in enumerate(shards):
            items = []
            for r in shard:
                pdf = (out / "pdf" / f"{r['document_id']}.pdf").read_bytes()
                if sha256_bytes(pdf) != r["pdf_sha256"]:
                    raise SystemExit(f"{r['document_id']}.pdf changed on disk since it was rendered")
                items.append({"document_id": r["document_id"],
                              "pdf": {"bytes": pdf, "path": f"{r['document_id']}.pdf"},
                              "page_count": r["pages"], "pdf_sha256": r["pdf_sha256"],
                              "text_sha256": r["text_sha256"]})
            name = f"{split}-{k:05d}-of-{len(shards):05d}.parquet"
            pq.write_table(pa.Table.from_pylist(items, schema=schema), cdir / split / name, **PARQUET_OPTIONS)
    info = {"features": renders_features(),
            "splits": {s: {"name": s, "num_examples": n} for s, n in rows.items()}}
    (cdir / "dataset_info.json").write_text(json.dumps(info, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    recs = [index[d["document_id"]] for d in docs]
    files = {p.relative_to(out).as_posix(): sha256_bytes(p.read_bytes())
             for p in sorted(cdir.rglob("*")) if p.is_file()}
    first = recs[0]
    manifest = {
        "schema": "mailroom-dataset-renders/v1",
        "plan": "docs/plans/document-renders.md",
        "renderer_version": RENDERER_VERSION,
        "chromium": sorted({r.get("chromium", "") for r in recs}),
        "dataset": first["dataset"], "release": first["release"],
        "page": PAGE,
        "rows": rows,
        "pages": sum(r["pages"] for r in recs),
        "pdf_bytes": sum(r["bytes"] for r in recs),
        "styles": {s: sum(1 for r in recs if r["style"] == s) for s in STYLES},
        "files": files,
    }
    (out / "renders_manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n",
                                               encoding="utf-8")
    return manifest


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    """``scripts/build/render_documents.py``: render a parquet root's documents to PDF."""
    import argparse

    from . import config

    ap = argparse.ArgumentParser(prog="render_documents.py", description=__doc__.split("\n")[0])
    ap.add_argument("--input", type=Path, default=config.PARQUET_DIR,
                    help="parquet root with default/<split>/*.parquet (the snapshot, or a release stage "
                    "such as data/v9_4/release)")
    ap.add_argument("--out", type=Path, default=config.DATA_DIR / "renders")
    ap.add_argument("--dataset", default=config.REPO_ID, help="dataset id printed in the footer")
    ap.add_argument("--release", default=None,
                    help="release printed in every footer, e.g. v9.5 (required: it is fixed in the PDF bytes)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--chromium", default=None, help="Chromium executable (default: $MAILROOM_CHROMIUM, "
                    "the cloud image's, or Playwright's own)")
    ap.add_argument("--document-id", action="append", default=[], help="render only these (repeatable)")
    ap.add_argument("--limit", type=int, default=0, help="render only the first N documents (a smoke run)")
    ap.add_argument("--no-config", action="store_true", help="write the PDFs only, not the renders config")
    ap.add_argument("--publish", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.publish:
        raise SystemExit("render_documents never publishes; a release build ships the renders config")
    if not args.release:
        ap.error("--release is required: name the release the renders ship in, e.g. --release v9.5")
    if args.limit < 0:
        ap.error("--limit must be a positive number of documents (0 renders them all)")
    docs = load_documents(args.input)
    partial = bool(args.document_id or args.limit)
    if args.document_id:
        want = set(args.document_id)
        docs = [d for d in docs if d["document_id"] in want]
        if len(docs) != len(want):
            raise SystemExit(f"unknown document_id: {sorted(want - {d['document_id'] for d in docs})}")
    if args.limit:
        docs = docs[: args.limit]
    out = args.out if not partial else args.out / "partial"
    summary = render_documents(docs, out, dataset=args.dataset, release=args.release,
                               workers=args.workers, chromium=args.chromium)
    if not args.no_config and not partial:
        m = write_renders_config(out, docs, dataset=args.dataset, release=args.release)
        summary.update({k: m[k] for k in ("dataset", "release", "rows", "pages", "pdf_bytes", "styles")})
    summary["out"] = str(out)
    print(json.dumps(summary, indent=1))
    return 0
