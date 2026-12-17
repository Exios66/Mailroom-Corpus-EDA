"""Document renders (``mailroom_eda.doc_render``): layout, blind safety, fidelity, determinism.

Most tests need no browser. The Chromium tests skip unless Playwright and a Chromium are
installed; the full-corpus fidelity test skips until ``data/parquet`` exists.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from mailroom_eda import doc_render as R

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures" / "sample_rows.jsonl"
SNAPSHOT_DEFAULT = ROOT / "data" / "parquet" / "default"

EMAIL = "Subject: Delisting of a futures contract\n\nNotice No. 02-28\n\nPlease be advised that ..."
FIXED = ("=" * 74 + "\nMEDICARE SUMMARY NOTICE\n" + "=" * 74 + "\n\nInsurer:          CMS Medicare\n"
         "Line of business:  health\n")
PLAIN = "Dear Madam, dear Sir,\n\nTime is passing...\nThe programme can be consulted on-line.\n\nBest Regards,"
LEGAL = ("**Exhibit 3.2**\n\n**CERTIFICATE OF AMENDMENT\n\nOF\n\nACME CORP, INC.**\n\n"
         "Acme Corp, Inc. (the “Corporation”), a corporation organized and existing under the laws of the "
         "State of Delaware, hereby certifies as follows: the total number of shares is [***] and the par value is "
         "$0.0001 per share, all as more fully set out below in this certificate of amendment.")
MERGER_COVER = ("AGREEMENT AND PLAN OF MERGER\n\ndated as of April 15, 2021,\n\namong\n\nACME INC.,\n\n"
                "TABLE OF CONTENTS   ARTICLE I    The Merger     SECTION 1.01.  The Merger    1  "
                "SECTION 1.02.  Closing    2  SECTION 1.03.  Effective Time    2")
TABLE = "Subsidiaries\n\n| Name | Jurisdiction |\n|---|---|\n| Acme Ltd | England |\n| Acme GmbH | Germany |\n"


def _ident(doc_id: str = "DOC-0123456789abcdef", text: str = "x") -> R.Ident:
    return R.Ident("Org/mailroom-dataset", "v10", doc_id, R.text_sha256(text))


# ---------------------------------------------------------------------------
# style detection and layout
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text,style", [(EMAIL, "email"), (FIXED, "fixed"), (PLAIN, "plain"),
                                        (LEGAL, "legal"), (MERGER_COVER, "legal")])
def test_detect_style_reads_the_text_only(text, style):
    assert R.detect_style(text) == style


def test_detect_style_takes_no_label():
    """The layout is a function of the text alone: no class, subclass, source or filename."""
    import inspect

    assert list(inspect.signature(R.detect_style).parameters) == ["text"]
    assert list(inspect.signature(R.body_html).parameters) == ["text", "style"]


def test_normalize_drops_cr_and_controls():
    assert R.normalize("a\r\nb\rc\x00d\x0be\tf﻿") == "a\nb\ncde\tf"


def test_bold_marks_and_redactions():
    assert R._inline("a **Bold** b") == "a <b>Bold</b> b"
    # redaction marks and asterisk rules stay as written
    assert R._inline("is [**] or [***] days") == "is [**] or [***] days"
    assert R._inline("*" * 20) == "*" * 20
    assert R._inline("<x> & y") == "&lt;x&gt; &amp; y"


def test_multiline_bold_title_is_split_per_line():
    _, body = R.body_html(LEGAL)
    assert "**" not in body.replace("[***]", "")
    assert '<div class="title"><b>CERTIFICATE OF AMENDMENT</b></div>' in body
    assert '<div class="title"><b>ACME CORP, INC.</b></div>' in body
    assert "[***]" in body


def test_cover_lines_between_titles_are_centred_and_toc_gets_leaders():
    blocks = [b for b in R._legal_blocks(R.normalize(MERGER_COVER)) if b[0] != "gap"]
    kinds = {s: k for k, s in blocks}
    assert kinds["dated as of April 15, 2021,"] == "title"
    assert kinds["among"] == "title"
    _, body = R.body_html(MERGER_COVER)
    assert '<div class="toc"><span>SECTION 1.02. Closing</span><i></i><span>2</span></div>' in body


def test_form_lines_after_a_title_are_not_centred():
    text = "FIRST NOTICE OF LOSS\n\nClaim Reference: 1\n\nPolicy Number: 2\n\nProduct: Household\n\nLoss: long"
    kinds = [k for k, _ in R._legal_blocks(text) if k != "gap"]
    assert kinds == ["title", "para", "para", "para", "para"]


def test_markdown_table_renders_as_a_table():
    _, body = R.body_html(TABLE)
    assert '<table class="t"><tr><td>Name</td><td>Jurisdiction</td></tr>' in body
    assert "---" not in body


def test_email_header_block():
    _, body = R.body_html("From: a@x.com\nTo: b@y.com\nSubject: Hi\n\nBody line\n  indented")
    assert "<th>From:</th><td>a@x.com</td>" in body
    assert '<div class="mailbody">Body line\n  indented</div>' in body


def test_unknown_style_is_refused():
    with pytest.raises(ValueError):
        R.body_html("x", "poster")


# ---------------------------------------------------------------------------
# fidelity: same words as doc_text
# ---------------------------------------------------------------------------


def _assert_faithful(text: str) -> None:
    style, body = R.body_html(text)
    assert R.visible_text(body) == R.fidelity_key(text, style)


@pytest.mark.parametrize("text", [EMAIL, FIXED, PLAIN, LEGAL, MERGER_COVER, TABLE])
def test_render_keeps_every_word(text):
    _assert_faithful(text)


@pytest.mark.parametrize("text", [
    "WHEREAS the parties agree.\n\n**Alpha   Beta** and more text here.",  # a gap inside a bold para
    "**ALPHA   BETA**",  # a gap inside a bold title
    "**SECTION 1. A  SECTION 2. B  SECTION 3. C**",  # a bold run-together table of contents
    "x **a   b** y   z",
])
def test_a_line_split_inside_a_bold_span_keeps_its_markers_paired(text):
    _assert_faithful(text)
    assert "**" not in R.visible_text(R.body_html(text, "legal")[1])


def test_unmarked_toc_still_splits_into_entries():
    blocks = R._legal_blocks("SECTION 1. Definitions  1  SECTION 2. Terms  4  SECTION 3. Price  9")
    assert [k for k, _ in blocks] == ["toc", "toc", "toc"]


@pytest.mark.parametrize("text", [
    "**Schedule**\n\n| a | b |\n-----\nx\n",   # a bare dash rule after a table is text, not a separator
    "**Schedule**\n\nIntro\n--- | ---\nafter\n",  # a pipe separator row outside a table is dropped
])
def test_table_separator_rows_follow_one_rule(text):
    _assert_faithful(text)


def test_fixture_rows_render_faithfully():
    for line in FIXTURES.read_text(encoding="utf-8").splitlines():
        _assert_faithful(json.loads(line)["doc_text"])


@pytest.mark.skipif(not SNAPSHOT_DEFAULT.exists(), reason="needs the data/parquet snapshot (run_all.py --phases P0)")
def test_every_snapshot_document_renders_faithfully():
    docs = R.load_documents(ROOT / "data" / "parquet")
    assert len(docs) == 3302
    bad = [d["document_id"] for d in docs if not _faithful(d["doc_text"])]
    assert bad == []


def _faithful(text: str) -> bool:
    style, body = R.body_html(text)
    return R.visible_text(body) == R.fidelity_key(text, style)


# ---------------------------------------------------------------------------
# blind safety
# ---------------------------------------------------------------------------


def test_footer_prints_identifiers_only():
    """The footer names the dataset, release, document_id and text hash: no label, no filename."""
    assert {f.name for f in dataclasses.fields(R.Ident)} == {"dataset", "release", "document_id", "text_sha256"}
    ident = _ident(text="hello")
    assert ident.footer_text() == (f"Org/mailroom-dataset · v10 · DOC-0123456789abcdef · "
                                   f"sha256 {R.text_sha256('hello')[:12]}")
    foot = R.footer_template(ident)
    assert 'class="pageNumber"' in foot and 'class="totalPages"' in foot


def test_page_carries_no_more_than_the_text_and_the_document_id():
    text = "CONSULTING AGREEMENT\n\nThis Consulting Agreement is entered into by Acme Corp."
    _, page = R.page_html(text, "DOC-0123456789abcdef")
    assert "<title>DOC-0123456789abcdef</title>" in page
    # nothing in the page but the stylesheet, the document_id and the text's own words
    for word in ("contract", "cuad", "merger", "insurance", "correspondence", "corporate", "subclass"):
        assert word not in page.lower().replace("consulting agreement", "")


def test_renders_table_has_no_label_column():
    assert set(R.renders_schema().names) == set(R.RENDERS_COLUMNS)
    assert set(R.RENDERS_COLUMNS) == {"document_id", "pdf", "page_count", "pdf_sha256", "text_sha256"}
    assert R.renders_features()["pdf"] == {"_type": "Pdf"}


# ---------------------------------------------------------------------------
# PDF bytes
# ---------------------------------------------------------------------------

FAKE_PDF = (b"%PDF-1.4\n1 0 obj <</Type /Pages /Kids [2 0 R 3 0 R]>>\n2 0 obj <</Type /Page>>\n"
            b"3 0 obj <</Type/Page /Parent 1 0 R>>\n4 0 obj <</Producer (Skia/PDF m158)\n"
            b"/CreationDate (D:20261202142150+00'00')\n/ModDate (D:20261202142151+00'00')>>\n%%EOF\n")


def test_pin_dates_keeps_length_and_pins_both():
    out = R.pin_dates(FAKE_PDF)
    assert len(out) == len(FAKE_PDF)
    assert out.count(R.PINNED_PDF_DATE) == 2
    assert b"2026" not in out
    assert R.pin_dates(out) == out


def test_page_count_counts_page_objects_not_the_pages_tree():
    assert R.page_count(FAKE_PDF) == 2


# ---------------------------------------------------------------------------
# corpus I/O and the renders config (no browser: fake PDFs in the index)
# ---------------------------------------------------------------------------


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), path)


def test_load_documents_joins_snapshot_ids_and_reads_v10_ids(tmp_path):
    snap = tmp_path / "snap"
    _write(snap / "default" / "train" / "t.parquet", [{"filename": "b.txt", "doc_text": "B", "prompt": ""},
                                                      {"filename": "a.txt", "doc_text": "A", "prompt": ""}])
    _write(snap / "default" / "test" / "t.parquet", [{"filename": "c.txt", "doc_text": "C", "prompt": ""}])
    _write(snap / "ground_truth" / "train" / "g.parquet", [{"filename": "a.txt", "document_id": "DOC-a"},
                                                           {"filename": "b.txt", "document_id": "DOC-b"}])
    _write(snap / "ground_truth" / "test" / "g.parquet", [{"filename": "c.txt", "document_id": "DOC-c"}])
    docs = R.load_documents(snap)
    assert docs == [{"document_id": "DOC-c", "split": "test", "doc_text": "C"},
                    {"document_id": "DOC-a", "split": "train", "doc_text": "A"},
                    {"document_id": "DOC-b", "split": "train", "doc_text": "B"}]
    assert all("filename" not in d for d in docs)

    v10 = tmp_path / "v10" / "parquet"
    _write(v10 / "default" / "train" / "t.parquet", [{"document_id": "DOC-z", "doc_text": "Z", "prompt": ""}])
    assert R.load_documents(tmp_path / "v10") == [{"document_id": "DOC-z", "split": "train", "doc_text": "Z"}]


@pytest.mark.parametrize("bad", ["../DOC-x", "a/b", "DOC-x.pdf", "..", "", "-x", "/abs"])
def test_load_documents_refuses_ids_that_are_not_safe_file_names(tmp_path, bad):
    _write(tmp_path / "parquet" / "default" / "train" / "t.parquet",
           [{"document_id": bad or None, "filename": "f.txt", "doc_text": "Z", "prompt": ""}])
    with pytest.raises(SystemExit, match="not safe file names" if bad else "no document_id"):
        R.load_documents(tmp_path)


def _fake_renders(out: Path, docs: list[dict]) -> None:
    (out / "pdf").mkdir(parents=True)
    index = {}
    for d in docs:
        pdf = FAKE_PDF + d["document_id"].encode()
        (out / "pdf" / f"{d['document_id']}.pdf").write_bytes(pdf)
        index[d["document_id"]] = {"document_id": d["document_id"], "split": d["split"],
                                   "text_sha256": R.text_sha256(d["doc_text"]), "pdf_sha256": R.sha256_bytes(pdf),
                                   "pages": 2, "bytes": len(pdf), "style": R.detect_style(d["doc_text"]),
                                   "renderer_version": R.RENDERER_VERSION, "chromium": "test",
                                   "dataset": "Org/ds", "release": "v10"}
    R._write_index(out, index)


DOCS = [{"document_id": "DOC-b", "split": "train", "doc_text": EMAIL},
        {"document_id": "DOC-a", "split": "train", "doc_text": LEGAL},
        {"document_id": "DOC-c", "split": "test", "doc_text": FIXED}]


def test_renders_config_is_split_aligned_sorted_and_byte_stable(tmp_path):
    out = tmp_path / "r"
    _fake_renders(out, DOCS)
    m1 = R.write_renders_config(out, DOCS)
    first = {k: (out / k).read_bytes() for k in m1["files"]}
    m2 = R.write_renders_config(out, DOCS)
    assert m1 == m2 and first == {k: (out / k).read_bytes() for k in m2["files"]}
    assert m1["rows"] == {"train": 2, "test": 1}
    assert m1["styles"] == {"email": 1, "fixed": 1, "plain": 0, "legal": 1}
    t = pq.read_table(out / "parquet" / "renders" / "train" / "train-00000-of-00001.parquet")
    assert t.schema.equals(R.renders_schema())
    rows = t.to_pylist()
    assert [r["document_id"] for r in rows] == ["DOC-a", "DOC-b"]
    assert rows[0]["pdf"]["path"] == "DOC-a.pdf" and rows[0]["pdf"]["bytes"].startswith(b"%PDF")
    assert rows[0]["text_sha256"] == R.text_sha256(LEGAL)
    info = json.loads((out / "parquet" / "renders" / "dataset_info.json").read_text())
    assert info["features"]["pdf"] == {"_type": "Pdf"}
    assert info["splits"]["test"]["num_examples"] == 1


def test_renders_config_shards_by_size(tmp_path):
    out = tmp_path / "r"
    _fake_renders(out, DOCS)
    one = max(len(FAKE_PDF + d["document_id"].encode()) for d in DOCS)  # one PDF fits, two do not
    R.write_renders_config(out, DOCS, shard_bytes=one)
    names = sorted(p.name for p in (out / "parquet" / "renders" / "train").iterdir())
    assert names == ["train-00000-of-00002.parquet", "train-00001-of-00002.parquet"]


def test_renders_config_refuses_a_pdf_over_the_shard_cap(tmp_path):
    out = tmp_path / "r"
    _fake_renders(out, DOCS)
    before = R.write_renders_config(out, DOCS)
    with pytest.raises(SystemExit, match="over the .*shard cap"):
        R.write_renders_config(out, DOCS, shard_bytes=len(FAKE_PDF))
    assert all(R.sha256_bytes((out / k).read_bytes()) == v for k, v in before["files"].items())


def test_renders_config_refuses_another_runs_release(tmp_path):
    out = tmp_path / "r"
    _fake_renders(out, DOCS)  # made for Org/ds v10
    with pytest.raises(SystemExit, match="release 'v10', not 'v9.5'"):
        R.write_renders_config(out, DOCS, dataset="Org/ds", release="v9.5")
    with pytest.raises(SystemExit, match="dataset 'Org/ds'"):
        R.write_renders_config(out, DOCS, dataset="Other/ds", release="v10")
    m = R.write_renders_config(out, DOCS, dataset="Org/ds", release="v10")
    assert (m["dataset"], m["release"]) == ("Org/ds", "v10")


def test_renders_manifest_is_dropped_before_the_config_is_rewritten(tmp_path, monkeypatch):
    out = tmp_path / "r"
    _fake_renders(out, DOCS)
    R.write_renders_config(out, DOCS)
    real = R.renders_features

    def boom():  # fail after the shards are written, before the manifest
        raise RuntimeError("interrupted")

    monkeypatch.setattr(R, "renders_features", boom)
    with pytest.raises(RuntimeError):
        R.write_renders_config(out, DOCS)
    assert not (out / "renders_manifest.json").exists()  # no manifest beside a partial config
    monkeypatch.setattr(R, "renders_features", real)
    assert R.write_renders_config(out, DOCS)["rows"] == {"train": 2, "test": 1}


def test_renders_config_refuses_a_stale_or_missing_render(tmp_path):
    out = tmp_path / "r"
    _fake_renders(out, DOCS)
    changed = [dict(DOCS[0], doc_text="edited")] + DOCS[1:]
    with pytest.raises(SystemExit, match="no current render"):
        R.write_renders_config(out, changed)
    (out / "pdf" / "DOC-a.pdf").write_bytes(b"tampered")
    with pytest.raises(SystemExit, match="changed on disk"):
        R.write_renders_config(out, DOCS)


def test_renders_config_checks_every_pdf_before_replacing_the_old_one(tmp_path):
    out = tmp_path / "r"
    _fake_renders(out, DOCS)
    before = R.write_renders_config(out, DOCS)
    (out / "pdf" / "DOC-c.pdf").write_bytes(b"tampered")  # the test split is written last
    with pytest.raises(SystemExit, match="changed on disk"):
        R.write_renders_config(out, DOCS)
    assert all(R.sha256_bytes((out / k).read_bytes()) == v for k, v in before["files"].items())


def test_index_is_replaced_whole(tmp_path):
    _fake_renders(tmp_path, DOCS)
    assert sorted(R._read_index(tmp_path)) == ["DOC-a", "DOC-b", "DOC-c"]
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


class _FakeRenderer:
    """Stands in for Chromium (``workers=1`` looks ``Renderer`` up as a module global)."""

    chromium_version = "fake-1"

    def __init__(self, *_a, **_k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def render(self, text, ident, style=None):
        return FAKE_PDF + f"{ident.document_id}|{ident.release}|{self.chromium_version}".encode(), R.detect_style(text)


def test_render_documents_reuse_rules_without_a_browser(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "Renderer", _FakeRenderer)
    kw = {"dataset": "Org/ds", "release": "v10", "progress": False}
    assert R.render_documents(DOCS, tmp_path, **kw)["rendered"] == 3
    assert R.render_documents(DOCS, tmp_path, **kw)["reused"] == 3
    assert R.render_documents(DOCS, tmp_path, **{**kw, "release": "v11"})["rendered"] == 3
    monkeypatch.setattr(_FakeRenderer, "chromium_version", "fake-2")
    assert R.render_documents(DOCS, tmp_path, **{**kw, "release": "v11"})["rendered"] == 3
    edited = [dict(DOCS[0], doc_text=EMAIL + " edited")] + DOCS[1:2]  # DOC-c leaves the input
    s = R.render_documents(edited, tmp_path, **{**kw, "release": "v11"})
    assert (s["rendered"], s["reused"]) == (1, 1)
    assert sorted(R._read_index(tmp_path)) == ["DOC-a", "DOC-b"]
    assert sorted(p.name for p in (tmp_path / "pdf").iterdir()) == ["DOC-a.pdf", "DOC-b.pdf"]
    (tmp_path / "pdf" / "DOC-a.pdf").write_bytes(b"tampered")
    assert R.render_documents(edited, tmp_path, **{**kw, "release": "v11"})["rendered"] == 1


def test_renderer_stops_playwright_when_start_fails(monkeypatch):
    pytest.importorskip("playwright")
    from playwright import sync_api

    events = []

    class FakeChromium:
        def launch(self, **kw):
            raise RuntimeError("no browser")

    class FakePw:
        chromium = FakeChromium()

        def stop(self):
            events.append("stop")

    class FakeCtx:
        def start(self):
            return FakePw()

    monkeypatch.setattr(sync_api, "sync_playwright", lambda: FakeCtx())
    with pytest.raises(RuntimeError, match="no browser"):
        R.Renderer(executable_path="/none").__enter__()
    assert events == ["stop"]


def test_renderer_stops_playwright_when_close_fails():
    events = []

    class Browser:
        def close(self):
            raise RuntimeError("close failed")

    class Pw:
        def stop(self):
            events.append("stop")

    r = R.Renderer(executable_path="/none")
    r._browser, r._pw = Browser(), Pw()
    with pytest.raises(RuntimeError, match="close failed"):
        r.__exit__()
    assert events == ["stop"] and r._pw is None and r._browser is None


def test_cli_never_publishes():
    with pytest.raises(SystemExit, match="never publishes"):
        R.main(["--publish"])


def test_cli_refuses_a_negative_limit(capsys):
    with pytest.raises(SystemExit):
        R.main(["--release", "v9.5", "--limit", "-1"])
    assert "--limit must be a positive number" in capsys.readouterr().err


def test_cli_requires_the_release(capsys):
    """The release is printed into every PDF, so it is never guessed from the config pin."""
    with pytest.raises(SystemExit) as exc:
        R.main(["--input", "/nonexistent"])
    assert exc.value.code == 2
    assert "--release is required" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Chromium (skips without Playwright and a browser)
# ---------------------------------------------------------------------------


def _renderer():
    pytest.importorskip("playwright.sync_api")
    try:
        r = R.Renderer().__enter__()
    except Exception as exc:  # noqa: BLE001 - any launch failure means no usable browser
        pytest.skip(f"no Chromium: {exc}")
    return r


@pytest.fixture(scope="module")
def renderer():
    r = _renderer()
    yield r
    r.__exit__(None, None, None)


def test_render_is_deterministic_and_titled(renderer):
    a, style = renderer.render(LEGAL, _ident(text=LEGAL))
    b, _ = renderer.render(LEGAL, _ident(text=LEGAL))
    assert style == "legal" and a == b
    assert a.startswith(b"%PDF") and R.page_count(a) == 1
    assert b"/Title (DOC-0123456789abcdef)" in a
    assert R.PINNED_PDF_DATE in a


def test_long_document_paginates(renderer):
    text = "\n\n".join(f"Section {i}. " + "The parties agree as follows. " * 40 for i in range(60))
    pdf, _ = renderer.render(text, _ident(text=text))
    assert R.page_count(pdf) > 5


def test_render_documents_reuses_current_renders(tmp_path, renderer):
    """Runs in spawned worker processes (this one already holds a Playwright loop)."""
    docs = [{"document_id": f"DOC-{i}", "split": "train", "doc_text": PLAIN + str(i)} for i in range(R.CHUNK + 1)]
    kw = {"dataset": "Org/ds", "workers": 2, "progress": False}
    s1 = R.render_documents(docs, tmp_path, release="v10", **kw)
    s2 = R.render_documents(docs, tmp_path, release="v10", **kw)
    assert (s1["rendered"], s2["rendered"], s2["reused"]) == (len(docs), 0, len(docs))
    s3 = R.render_documents(docs[:1], tmp_path, release="v11", **kw)
    assert s3["rendered"] == 1  # the footer changed, so the PDF must too
    assert sorted(p.name for p in (tmp_path / "pdf").iterdir()) == ["DOC-0.pdf"]  # the rest left the input
    index = R._read_index(tmp_path)
    index["DOC-0"]["chromium"] = "0.0.0"  # rendered by another Chromium build
    R._write_index(tmp_path, index)
    assert R.render_documents(docs[:1], tmp_path, release="v11", **kw)["rendered"] == 1
