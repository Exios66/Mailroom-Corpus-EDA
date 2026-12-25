# Document renders: a PDF beside every `doc_text`

**Status:** the renderer and the staging CLI are in this repository (`mailroom_eda.doc_render`,
`scripts/build/render_documents.py`). Nothing is published. The renders ship in **v9.5**: the
v9.4 repair release plus one new `renders` config, so that every document can be read by a
model that takes page images or PDFs as well as by a text-only one. v9.4 is kept for the label
repairs and is not changed by this plan.

## Release: v9.5

| | |
|---|---|
| base | the published v9.4 release (`data/v9_4/release`), built from the dedup stage on **v9.3.1** |
| change | adds the `renders` config; every other config is byte-identical to v9.4 |
| SemVer (Hub CHANGELOG rules) | minor: a new config, no rows added or removed, no label changed |
| footer release | `v9.5` |

The v9.4 stage must be built on v9.3.1, not on v9.3. v9.3.1 restored the Enron mail headers
(`Date`, `From`, `To`, `Cc`, `Subject`, `X-From` ...) in the 1,000 correspondence texts, and a
render prints exactly the text it is given. On v9.3 text those documents lose their headers and
most of them print in the `plain` or `legal` layout; on v9.3.1 text all 1,000 print as emails.
PR #77 builds v9.4 on v9.3.1 (`build_v9_4_dedup_labels.py --fetch-base`, output
`data/v9_4/stage`), and `build_v9_4_release.py` turns that into `data/v9_4/release`. The texts are
the same in both; only the release has the repaired and added labels, so v9.5 must copy the release.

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
Lucius-Morningstar/mailroom-dataset · v9.5 · DOC-dc7f18df501aec90 · sha256 0a24bf58a8cc        page 1 of 102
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

`.venv/bin/python scripts/build/render_documents.py --input <parquet root> --out <dir> --release <tag>` writes:

* `<out>/pdf/<document_id>.pdf`: one file per document;
* `<out>/index.jsonl`: per document, the text and PDF sha256, page count, size, layout, renderer
  and Chromium version, dataset and release. A rerun reuses every render whose inputs match,
  and an interrupted run resumes where it stopped;
* `<out>/parquet/renders/<split>/<split>-0000k-of-0000n.parquet`: columns `document_id`,
  `pdf` (a `datasets.Pdf` feature, `{bytes, path}`), `page_count`, `pdf_sha256`, `text_sha256`.
  The splits match `default`, rows are in `document_id` order, and a shard holds at most 256 MB
  of PDF (a single larger PDF is refused). It uses `v10_build.PARQUET_OPTIONS`, so the same PDFs
  give byte-identical parquet;
* `<out>/parquet/renders/dataset_info.json` and `<out>/renders_manifest.json` (the sha256 of
  every file, row and page counts, layout counts, renderer and Chromium versions).

The config only takes renders made for this run's dataset and release. A run for a new release
re-renders every PDF in `<out>` over the old ones before it writes the config, so copy the old
output elsewhere first if you need to keep it, and use one `<out>` per release. Run one writer
per `<out>` at a time: two overlapping runs can replace each other's shards. The old manifest is removed before the
config is rewritten and the new one is written last, so a manifest only ever sits next to the
complete config it hashes: after an interrupted run, no manifest means rerun.

The input may be the snapshot (`data/parquet`) or a release stage such as `data/v9_4/release`.
In both, `default` has no `document_id`; ids are joined from `ground_truth` by `filename`,
which is then dropped. A v10 stage's `default` carries `document_id` and is read directly.
Each `document_id` names a file, so ids other than letters, digits, `_` and `-` are refused.
`--release` is required: it is printed into every PDF, so it is never taken from the config pin.

### Measured on the v9.3.1 snapshot (2026-12-16, 4 CPUs, Chromium 158)

3,302 documents, 41,428 pages, 237 MB of PDF, rendered in 2 min 20 s with `--workers 4` (with
a test suite running beside it). The `renders` config is 186 MB of parquet (train 168 MB in one
shard, test 18 MB). Layouts: 1,000 `email`, 939 `fixed`, 50 `plain` and 1,313 `legal`; every
correspondence document prints as an email. The 152 merger agreements make up most of the
pages; one runs to 102 pages. All 3,302 renders keep the words of their `doc_text`.

On the v9.3 text (2026-12-02) the same run gave 41,223 pages and 240 `email`, 974 `fixed`,
534 `plain` and 1,554 `legal`, and a re-render of 61 documents in fresh processes matched every
PDF byte for byte. v9.4 removes 10 duplicate rows, so the v9.5 numbers will be slightly lower.

## Shipping it in v9.5 (not done here)

1. Build the v9.4 stage on v9.3.1 (PR #77):
   `.venv/bin/python scripts/build/build_v9_4_dedup_labels.py --fetch-base`, then
   `.venv/bin/python scripts/audit/verify_v9_4_conformance.py`. Gate (b2) checks that the restored headers are
   kept. Then build and verify the release (`scripts/build/build_v9_4_release.py`,
   `scripts/audit/verify_v9_4_release.py`), and publish v9.4 first.
2. `.venv/bin/python scripts/build/render_documents.py --input data/v9_4/release --out data/v9_5/renders --release v9.5`.
3. Build the v9.5 stage: a copy of `data/v9_4/release` plus `data/v9_5/renders/parquet/renders/` as
   the `renders` config. Add `renders` to the card's `configs:` list (after `default`) and to
   `manifest.txt`'s sha table, and note it in the Hub CHANGELOG under `v9.5`.
4. Teach `release_verify` the new config before freezing: declare `renders` in `EXTRA_CONFIGS`, because
   an undeclared config fails, and add its invariant. Every `default` row has exactly one
   `renders` row with the same `document_id` and split; its `text_sha256` is the sha256 of that
   row's `doc_text`; its `pdf_sha256` is the sha256 of its `pdf.bytes`; `renders` carries only
   the five columns above.
5. Publish with a human and `HF_TOKEN` through the centralized helpers, tag `v9.5`, then
   `verify_release.py --tag v9.5 --freeze`, review the diff and commit the spec.

Open questions for v9.5: whether `bundles`/`streams`/`fixtures` rows get renders too, and
whether to ship page images (PNG) for vision models as well as PDFs. Most models that take
images want pages, not PDFs; the renderer can produce both, but page images would make the
config many times larger. A reader can rasterise the PDFs (for example with `pdf2image`).

## Running it

```bash
pip install playwright && playwright install chromium     # or: --chromium /path/to/chrome
.venv/bin/python run_all.py --phases P0                    # fetch the snapshot
.venv/bin/python scripts/build/render_documents.py --release v9.3 --workers 4
.venv/bin/python scripts/build/render_documents.py --release v9.3 --document-id DOC-dc7f18df501aec90   # -> data/renders/partial
.venv/bin/python -m pytest tests/test_doc_render.py
```
