# Document renders: a PDF beside every `doc_text`

**Status:** the renderer and the staging CLI are in this repository (`mailroom_eda.doc_render`,
`scripts/build/render_documents.py`). Nothing is published. Shipping the `renders` config is a
decision for the next major release (v10 or later), made when that release is cut.

## What it is

The corpus is text only. A reader checking a label, or a model that takes page images, has no
way to see what a document looked like. The renderer prints each `doc_text` to a US Letter PDF
laid out like its kind of document:

| layout | chosen when (from the text alone) | looks like |
|---|---|---|
| `email` | the text opens with mail header lines (`Subject:`, `From:`, `Date:` ...) | a printed email: bold header block, rule, body as written |
| `fixed` | a rule line of 20+ `=`/`-`, or three aligned `Label:   value` lines, in the first 60 lines | a fixed-width system printout (claim notices, decision letters, old plain-text filings) |
| `plain` | every one of the first 150 non-empty lines is at most 100 characters, and no markdown | a hard-wrapped message or memo, line breaks kept |
| `legal` | everything else | Times 12 pt: centred all-caps titles and cover lines, justified paragraphs, `**bold**` as bold, markdown tables as tables, a dotted-leader table of contents |

Every page has one grey footer line in the bottom margin, outside the document body:

```
Lucius-Morningstar/mailroom-dataset · v10 · DOC-dc7f18df501aec90 · sha256 0a24bf58a8cc        page 1 of 102
```

The footer shows the dataset, the release, the `document_id`, the first 12 hex digits of the
text's sha256 (the `content_sha256` rule), and the page number. The PDF's Title metadata is
the `document_id`.

## Rules

* **Blind.** A render goes beside the blind `default` config, so it may not reveal a label.
  The layout is chosen from the text alone. The renderer never sees `filename` (some filenames
  name the class: `contract_104_merger_agreement.txt`), the class, the subclass or the source
  corpus. The footer and the `renders` table carry only the identifiers above.
  `tests/test_doc_render.py` checks the function signatures, the footer fields and the table
  columns.
* **Same words.** Layout changes, words do not. The visible text of every render equals
  `doc_text` up to whitespace. In the `legal` layout only, the markdown markers it interprets
  are dropped as well: `**`, a leading `#`, table pipes and separator rows. Redaction marks such
  as `[***]` and asterisk rules stay as written. The test holds all 3,302 snapshot rows to this
  rule.
* **Deterministic.** Chromium writes the print time into `/CreationDate` and `/ModDate`. Both
  are pinned to `D:20000101000000+00'00'`, which has the same byte length, so no xref offset
  moves. With the same text, identifiers, fonts and Chromium build, the PDF bytes are the same.
  The manifest records `renderer_version` and the Chromium version. Bump `RENDERER_VERSION`
  for any change that alters a PDF.

## Output

`scripts/build/render_documents.py --input <parquet root> --out <dir> --release <tag>` writes:

* `<out>/pdf/<document_id>.pdf`: one file per document;
* `<out>/index.jsonl`: per document, the text and PDF sha256, page count, size, layout, renderer
  and Chromium version, dataset and release. A rerun reuses every render whose inputs match,
  and an interrupted run resumes where it stopped;
* `<out>/parquet/renders/<split>/<split>-0000k-of-0000n.parquet`: columns `document_id`,
  `pdf` (a `datasets.Pdf` feature, `{bytes, path}`), `page_count`, `pdf_sha256`, `text_sha256`.
  The splits match `default`, rows are in `document_id` order, and a shard holds at most 256 MB
  of PDF. It uses `v10_build.PARQUET_OPTIONS`, so the same PDFs give byte-identical parquet;
* `<out>/parquet/renders/dataset_info.json` and `<out>/renders_manifest.json` (the sha256 of
  every file, row and page counts, layout counts, renderer and Chromium versions).

The input may be the v9.x snapshot (`data/parquet`, whose `default` has no `document_id`; ids
are joined from `ground_truth` by `filename`, which is then dropped) or a v10 stage
(`data/v10/stage`, whose `default` carries `document_id`).

### Measured on the v9.3 snapshot (2026-12-02, 4 CPUs, Chromium 158)

3,302 documents, 41,223 pages, 233 MB of PDF, rendered in 1 min 49 s with `--workers 4`.
The `renders` config is 176 MB of parquet (train 159 MB in one shard, test 17 MB). Layouts:
974 `fixed`, 534 `plain`, 240 `email` and 1,554 `legal`. The 152 merger agreements make up
most of the pages; one runs to 102 pages. A re-render of 61 documents in fresh processes
matched every PDF byte for byte.

## Shipping it in a release (not done here)

1. Build the release stage (`python -m mailroom_eda.v10_build --out data/v10/stage ...`).
2. `scripts/build/render_documents.py --input data/v10/stage --out data/v10/renders --release v10`.
3. Copy `data/v10/renders/parquet/renders/` into the stage as the `renders` config: add it to
   `v10_build.CONFIGS` after `default`, to the card's `configs:` list, and to
   `release_specs/<tag>.json` on `--freeze`. Add a conformance gate: every `default`
   `document_id` has exactly one `renders` row, and its `text_sha256` equals the sha256 of that
   row's `doc_text`.
4. Publish with the release's own runbook (`publish_v10.py`, a human, `--confirm`).

Open questions for that release: whether `bundles`/`streams`/`fixtures` rows get renders too,
and whether to ship page images (PNG) for vision models as well as PDFs. The renderer can
produce both, but page images would make the config many times larger.

## Running it

```bash
pip install playwright && playwright install chromium     # or: --chromium /path/to/chrome
.venv/bin/python run_all.py --phases P0                    # fetch the snapshot
.venv/bin/python scripts/build/render_documents.py --workers 4
.venv/bin/python scripts/build/render_documents.py --document-id DOC-dc7f18df501aec90   # -> data/renders/partial
.venv/bin/python -m pytest tests/test_doc_render.py
```
