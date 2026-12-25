# AGENTS.md — Mailroom-Corpus-EDA

Exploratory data analysis (and the centralized HF upload helpers) for the
[`Lucius-Morningstar/mailroom-dataset`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset)
corpus (v1, canonically **v9** of the mailroom corpus family) — **3,302** legal
documents across 5 doc_types (insurance_claim, merger_agreement, contract,
correspondence, corporate_record), 55 strata. Canonical Hub tag **`v9.3.1`**
(`bac8d66d…`, tag and data on one commit — the correspondence email headers restored; rows, ids
and labels unchanged from `v9.3` (`ccd040f6…` / data `7fd99b40…`, the corporate presence layer
plus the merger routing amendment) it patches); standalone successor of the
frozen v8 `mailroom-corpus` baseline (2,000 rows, `eafe1ab4` — never
destroyed).

The standalone `Exios66/Mailroom-Corpus-EDA` repository is authoritative
for corpus acquisition, EDA, dataset labels, and centralized HF publishing.
Digital-Mailroom consumes it at `packages/mailroom-corpus-eda` as a virtual
uv member (no build).

## Source ownership & downstream imports

- Author and review corpus changes in this standalone repository first.
  Import merged standalone changes into Digital-Mailroom with its governed
  `scripts/sync_packages.py pull --squash` workflow, then re-baseline the
  sync cursor. Never hand-edit a downstream mirror or author the same fix
  independently on both surfaces.
- `Exios66/llm-dojo-scoring` owns scoring metrics and corporate schema;
  this producer's dependency-free registry is a provenance-pinned mirror
  with explicit parity checks, not a second source of scoring doctrine.
- `Exios66/llm-mailroom` owns the pipeline; the standalone
  `local-mailroom-sandbox` owns offline execution and Modal/vLLM serving;
  `The-Mailroom` owns the visualizer. Changes to those concerns originate
  in their respective standalone repositories before hub imports.
- Corpus releases are published via the centralized HF helpers below.
  Code imports do not authorize corpus rebuilds, data regeneration, or
  publication. Digital-Mailroom import/release runbooks live in its root
  `AGENTS.md`, `docs/wiki/Sub-Package-Sync.md`, and `docs/wiki/Releases.md`.

## Layout

- `src/mailroom_eda/` — the EDA + HF library (imports as `mailroom_eda`)
  - `config.py` — paths, doc types, colors, token budgets, matplotlib setup
  - `download.py` — corpus acquisition (HF snapshot) + manifest parsing
  - `integrity.py` — P1 structural integrity & provenance audit
  - `composition.py` — P2 strata / imbalance / provenance / metadata coverage
  - `visualizations.py` — P3 static PNG figures (36, incl. 31–36 from `visualizations_quality`) + EDA tables
  - `visualizations_interactive.py` — P4 Plotly HTML figures (23)
  - `visualizations_quality.py` — figures 31–36 (P3 PNG + P4 HTML): gt_presence, annotation
    regimes, class → specialist → regime routing, context bands, the read-only data-quality
    watchlist (#62/#63) and per-stratum split coverage; their HTML loads plotly.js from a CDN
    with a fixed div id, so unlike 04–30 they re-render byte-identically and may be regenerated
  - `hf_interface.py` — centralized Hub client (upload, sha256 verify)
  - `release_verify.py` — post-publication release checks: invariants every release must
    meet on the Hub, plus a frozen per-tag spec in `release_specs/<tag>.json` (aggregates only)
  - `dataset_export.py` — cast-safe JSONL (KANBAN-076/088), parquet staging, manifests
  - `v9_4_revision.py` — v9.4 STAGING: exact-dup removal, placeholder scrub,
    verified LLM CUAD/intent label ingest (approved labeler `LABEL_MODEL` =
    `Qwen/Qwen3-32B-FP8` only, held until it passes expert calibration)
    (`scripts/build/build_v9_4_dedup_labels.py`, `scripts/audit/verify_v9_4_conformance.py`).
    The dedup build reads the published v9.3.1 tag (`--fetch-base` → `data/v9_3_1/base`) so the
    restored email headers survive, and writes `data/v9_4/stage`, the input of the release build below. That stage is also the v10
    labeling campaign's input (`campaign.yaml` `stage_sha256`). The campaign follows the newest
    release: when `v9_4_revision.BASE_TAG` moves, rebuild the stage and re-pin it in the same change
    (`test_stage_matches_the_campaign_pin` enforces it)
  - `v9_4/` — the v9.4 RELEASE CANDIDATE, built from that stage, which it only reads
    (spec `docs/plans/v9.4-repair-revision-proposal.md`). `build.py` writes `data/v9_4/release`: signed
    corrections and proposals, rule repairs, labels from CUAD, MAUD and the email headers, nine added
    configs, the card and `label_changes.jsonl`. `--preview` also applies unsigned proposals and writes
    `data/v9_4/preview`, which can never be published. Every label change goes through `core.Edits`, so
    it is logged with rule, basis and signer. `verify.py` re-derives every gate from the files.
    `conformance.py` holds the written definitions as checks. A person decides
    `docs/reports/audits/v9_4_label_proposals.csv` (`accept`, `reject` or `amend`): never fill in a
    decision or a signer for them. Nothing here publishes
    (`scripts/build/build_v9_4_release.py`, `scripts/audit/verify_v9_4_release.py`)
  - `labeling/` — v10 label-completion playbook (OpenRouter or Modal): field registry,
    prompts, pinned provider routing, spend gate, campaign chunks and gates; start at
    `labeling/campaigns/v10/runbook.md`. `labeling/integrations/` is the cross-repo runbook for
    new document types and expanded labeling (lockstep table, drift checks, checklists,
    candidate types, `check-class`).
    `labeling/strict_review.py` is the strict reviewer: prechecks, a calibrated Claude reviewer on
    the user's own Anthropic key that accepts or rejects (never writes) proposed labels against
    each field's full spec, gated by a calibration on gold labels plus seeded errors
    (`docs/plans/v10-strict-label-review.md`). `labeling/gold_fixes.py` proposes corrections of
    wrong gold (CMS `date_filed`/`claimed_amount` to absence, corporate `entity_name` as printed)
    for a person to sign (`docs/reports/audits/v10_gold_corrections.md`)
  - `docclass_uploader.py` — docclass v7 publish, surgical card render, leak guard
  - `intent_backfill.py` — correspondence intent hydration (issue #5):
    cross-walk, Enron/AESLC sha256 join, constrained LLM pass, provenance
  - `doc_render.py` — document renders: each `doc_text` printed to a US Letter PDF laid out like
    its kind of document (email / fixed-width printout / plain / legal), a footer in the bottom
    margin with dataset · release · `document_id` · text sha256 · page n of N, and the `renders`
    parquet config (`datasets.Pdf`). Blind: the layout comes from the text alone, never from
    `filename` or a label. Same words as `doc_text`, byte-deterministic PDFs. Staging only
    (`scripts/build/render_documents.py`; plan `docs/plans/document-renders.md`)
  - `token_budget.py` — token estimation & budget coverage
  - `identity.py` — P0 document identity (document_id, content hashes,
    source provenance — cast-safe, absence is '')
  - `eval_contract.py` — P1 evaluation-contract derivations (§59 routing,
    §57–58 stage, §31 review/retry, §43 provenance) + closed vocabularies
    (fixture kinds, calibration quartet, matter/group, failure stages)
  - `matter.py` — P2 grouping derivations (§14A: header threads — verified
    absent here; subject+custodian+window reconstruction; never-mix guard)
  - `bundles.py` — P2 §14 synthetic bundle-family generator (flagged
    scaffold over real anchors; publish rides §84)
  - `fixtures.py` — §68–§72A fixture content (calibration quartet at live
    bands, arbiter scenarios, failure-stage matrix; publish rides §84)
- `scripts/` — CLI wrappers, organized by purpose:
  - `build/build_v9.py` — build + publish the v9 `mailroom-dataset`
  - `build/render_documents.py` — render every document to PDF and stage the `renders` config
    (needs the `render` extra and a Chromium; never publishes)
  - `publish/verify_hf.py` — byte-verify a local export against the Hub
  - `publish/verify_release.py` — verify a published release on the Hub against its
    frozen spec (`--all` for every release; `--freeze` after a new publish)
  - `audit/` — `baseline_audit.py`, `coverage_matrix.py` (→
    `docs/reports/audits/docclass_coverage_matrix.*`), `expansion_priorities.py`
    (→ `docs/reports/audits/docclass_expansion_priorities.*`)
  - `reports/` — `generate_index.py` (the live site, `--check` for freshness),
    `generate_summary_md.py`, `check_site_links.py`, `deploy_site.py` (data-driven report generators;
    both read the release pin from `SUMMARY_REPORT.json` `_meta`, never hard-code it)
  - `backfill/backfill_intent.py` — correspondence intent hydration (issue #5)
  - `archive/v8/` — frozen `mailroom-corpus` tooling (build_v8,
    publish_hardened, reconcile_gt_v8, publish_docclass, export_docclass)
  - `archive/v9-acquisition/` — one-time v9 EDGAR/draw sourcing
  - `_bootstrap.py` — shared repo-root + `src/` path bootstrap for all CLIs
- `run_all.py` — 7-phase pipeline (P0 download → P6 intent coverage audit)
- `reports/` — generated artifacts (figures/, figures_interactive/, tables/, SUMMARY_REPORT.md,
  index.html). `reports/` IS the live site https://exios66.github.io/Mailroom-Corpus-EDA/:
  it is served from `gh-pages`, published by hand with `scripts/reports/deploy_site.py --push`
  from a clean main checkout (it publishes the committed bytes and never re-runs the pipeline).
  This repository does not use GitHub Actions for CI: run the tests and the site checks
  (`generate_index.py --check`, `check_site_links.py`) locally. After a full run, regenerate the
  summary and site: `scripts/reports/generate_summary_md.py`, then `generate_index.py`.
  - ALL of `reports/` is tracked in full per human directive (HUB-008) — never
    prune it and never commit regenerated variants of `figures_interactive/`:
    each Plotly HTML embeds a random per-render div UUID, so regenerated
    figures can never be byte-identical. The committed files are the canonical
    upstream bytes; treat local regeneration as scratch output only.

## Labeling results staging & private checkpoints (where the results live)

- **Private Hub staging repo**: `Lucius-Morningstar/mailroom-dataset-v10-staging` —
  the durable staging surface for v10 labeling results. Every paid unit of
  command-line work auto-checkpoints (chunk run, adjudicate, gate approval, route
  ping) — the portal's own **Save is local only** (immutable receipts under
  `review_bundle/portal/`) and staging is advanced by the portal review's explicit
  Checkpoint request (`POST /api/checkpoint`, server started with
  `--hf-checkpoint`). That upload commits the labels root (packets, receipts, journals, decisions
  signed off by initials) plus `campaign/approved.yaml` into that private repo;
  every uploaded file is sha-verified and the commit is immutable. Provenance is
  human: agents accelerate (per-label picker, bulk "Accept verified in batch",
  next-pending) but never forge initials — a decision is staged with its reviewer's
  own initials and one human Save. Restore is the mirrored flow:
  `PYTHONPATH=src python -m mailroom_eda.labeling.review_portal --restore-revision <sha>`. The checklist the flow enforces:
  `require HF_TOKEN to stage`, refuse a public staging repo, never touch `REPO_ID`,
  never build a blind config from label files (code:
  `src/mailroom_eda/labeling/checkpoint.py`, tests:
  `tests/test_review_checkpoint_recovery.py`, card written on every checkpoint).
  A pending `--no-checkpoint` flag skips only that command's upload; a later
  checkpoint scans the whole labels root, so discard-outcome runs live OUTSIDE it
  (e.g. `docs/reports/audits/v10_labeling_verify/`) and stage as journal evidence
  without advancing staging.
- **Local backup staging repo**: `/Users/luciusjmorningstar/Downloads/labels-staging`
  = `https://github.com/Exios66/labels-staging` (branch `main`). Autoresearch loop
  state and experiment results are backed up per session under `YYYY-MM-DD-session-N/`
  (`SUMMARY.md`, `spend-ledger.csv`, `manifest.sha256`, the loop TSVs, gate.json /
  decisions.csv per chunk, pilot review packets, smoke-fixture manifests, and the
  coverage oracle snapshot `coverage/docclass-coverage-*.json`). Read-only access is
  public; the reviewer-facing notice is in that repo's README.
- **Results bundled in this repo**: `docs/reports/audits/v10_labels/` holds the live
  chunk journals (calls/runs/gates), the *-review-data.json review packets the
  portal serves, and the coverage matrix output
  (`docs/reports/audits/docclass_coverage_matrix.json`, written by
  `scripts/audit/coverage_matrix.py` WITHOUT `--check`; `--check` reads only and
  prints its summary). The
  labeling interfaces to all three surfaces: `labeling doctor`, the review portal
  (module entry `mailroom_eda.labeling.review_portal --labels-root docs/reports/audits/v10_labels`),
  and `docs/labeler-review-viewer.md` "Agent interface (machine)" (`GET /api/contract`).


## Commands

```bash
.venv/bin/python run_all.py                      # full pipeline P0-P6
.venv/bin/python run_all.py --phases P3 P4       # figures only
.venv/bin/python scripts/backfill/backfill_intent.py --check
.venv/bin/python scripts/build/build_v9.py --help
.venv/bin/python scripts/audit/coverage_matrix.py --check
PYTHONPATH=src .venv/bin/python -m mailroom_eda.labeling doctor   # labeling readiness, no paid call
.venv/bin/python scripts/build/render_documents.py --input data/v9_4/release --out data/v9_5/renders --release v9.5 --workers 4    # PDFs + renders config
.venv/bin/python scripts/build/build_v9_4_release.py --fetch-sources   # v9.4 candidate -> data/v9_4/release (--preview: unsigned proposals too)
.venv/bin/python scripts/audit/verify_v9_4_release.py --require-publish-ready   # its gates; fails while a proposal is undecided
```

**Release verification** (after every Hub publish or tag move, before re-pinning
`config.py`):

```bash
.venv/bin/python scripts/publish/verify_release.py --tag v9.4 --freeze   # new release: review the printed diff, commit the spec
.venv/bin/python scripts/publish/verify_release.py --all                 # re-verify every frozen release on the Hub
MAILROOM_LIVE_HUB=1 .venv/bin/python -m pytest tests/test_release_verify.py   # same, as tests
```

Invariants (code) cover every release:
- the manifest sha table matches the served bytes and lists every served file;
- the card maps each of the five configs, and each declared extra one, to exactly its own `parquet/<config>/{train,test}/*`;
- a declared extra config (`release_verify.EXTRA_CONFIGS`: v9.4's `blind`, `documents`, `gt_*`, `cuad_clauses`,
  `maud_answers`) has the right rows and agrees with `ground_truth`; `blind` holds no other column than id and text;
- `label_changes.jsonl`, where a release ships it, names only documents and fields the release has;
- every config has rows in both splits, and all of a config's shards share one schema;
- blind `default` has only its four columns, its `metadata` is a struct, and no key in it is a label or shaped like one, in both splits;
- the md5 split rule holds;
- `default` and `ground_truth` have the same row sets and their content hashes agree;
- `document_id` is unique;
- every routed row names a class and a specialist, with exactly one specialist per class;
- the sidecar JSONL is line-safe and matches the parquet row counts;
- the Hub's own card validation passes.

The spec (data) pins the tag's commit, row counts, columns, class and subclass counts, routing,
`gt_fields` keys, blind metadata keys, provenance and every file's sha256. A fact the spec does not
pin is itself a failure.

`--freeze` refuses in five cases:
- the tag already has a spec (unless `--refreeze`; it then prints the diff against that spec);
- any invariant fails;
- routing differs from today's `taxonomy.yaml` registry;
- the release adds a blind metadata key (unless `--allow-new-blind-keys`, after checking the key reveals no label);
- the release has `manifest_coverage` findings (a served file the manifest does not hash) and no
  `--accept-findings REASON`. Only those may be accepted, for an immutable, published release
  (v9.2: its manifest does not hash the five `dataset_info.json` files); a sha mismatch, a label
  leak, a split, identity or routing failure never can.

Older releases keep the routing their spec pins: v9.2 routes merger agreements to
`contracts_specialist`, so it can be re-verified but never re-frozen.

Re-pinning `REPO_TAG` without freezing its spec fails `test_the_pinned_release_has_a_frozen_spec`.

**Summary writes**: `reports/SUMMARY_REPORT.json` is written only by a
full-pipeline run (all seven phases). `--phases` subset runs — and
`--no-interactive`, whose summary would be missing the P4 section — leave the
summary untouched; per-phase results print to stdout only. (HUB-009: subset
runs used to clobber the full-corpus summary with phase-partial stats.)

## Conventions

- **Data never commits**: `data/` and `.venv/` are gitignored; `data/parquet`
  is re-fetched from the Hub by `download.py`.
- **HF uploads** use the centralized modules in `mailroom_eda.hf_interface`
  / `dataset_export` / `docclass_uploader` — never ad-hoc upload code.
  Metadata must be cast-safe (uniform keys, string-typed), JSONL must be
  line-boundary-safe (U+2028/U+2029/NEL), and labels NEVER ride in the blind
  `default` config.
- **Interactive HTML figures** are TRACKED IN FULL per human directive
  (HUB-008): each Plotly HTML embeds a random per-render div UUID, so
  regenerating can never be byte-identical — the committed files are the
  canonical upstream bytes; treat local regeneration as scratch only.
- **Intent backfill** (issue #5): never hand-edit `data/backfill/intent_labels.jsonl`;
  re-run `scripts/backfill/backfill_intent.py` (checkpointed — the LLM pass skips rows
  already in the sidecar). The canonical vocabulary is the closed 8-class set
  in `intent_backfill.CANONICAL_INTENTS`; `other` is the explicit fallback,
  never null.
- **Split rule**: md5(filename) % 10 == 0 → test (90/10), stable across rebuilds.
- **Determinism**: `RANDOM_STATE = 42`; rebuilds of JSONL/parquet must be
  byte-identical (sorted rows, deterministic order).

## Cursor Cloud specific instructions

The default Cloud Agent image ships Python 3.12 without `python3.12-venv`, so
`python3 -m venv` fails until that package is installed (`ensurepip` is
missing). Use a repo-local `.venv`. Cloud Agent `install` starts at the
workspace root, not this checkout, so locate `Mailroom-Corpus-EDA` first
(typically `/agent/repos/Mailroom-Corpus-EDA`). The checkout parent is not
always writable; create the sibling taxonomy clone with `sudo` before
`git init`.

```bash
sudo apt-get update
sudo apt-get install -y python3.12-venv
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt 'pytest>=8.0' 'openpyxl==3.1.5' 'ruff==0.17.7'
sudo mkdir -p ../llm-mailroom
sudo chown "$(id -u):$(id -g)" ../llm-mailroom
git init ../llm-mailroom
git -C ../llm-mailroom remote get-url origin >/dev/null 2>&1 || git -C ../llm-mailroom remote add origin https://github.com/Exios66/llm-mailroom.git
git -C ../llm-mailroom fetch --depth 1 origin 9e8f30b279e7626c056b03511f823105760f80d7
git -C ../llm-mailroom checkout --force --detach FETCH_HEAD
.venv/bin/python -m pytest tests/
.venv/bin/python run_all.py --phases P0
.venv/bin/python scripts/audit/coverage_matrix.py --check
```

`pytest`, `openpyxl` and `ruff` are dev extras (`pyproject.toml`) absent from `requirements.txt`;
without `openpyxl` collection fails on `tests/test_labeling_review_packet.py`. Without the
sibling pin, `test_mailroom_contract_fixture` and
`test_expected_specialist_matches_live_taxonomy_yaml` cannot read
`../llm-mailroom/src/config/taxonomy.yaml`. The pin is `llm-mailroom`
tag `v0.9.2` at `9e8f30b279e7626c056b03511f823105760f80d7` (2026-11-06; the
full suite passes against it). The previous pin was `main` at
`cb960a2c1ab323a7d9cb1ebf9e9aaf77652ca622` (2026-10-17); the older pin
`417d5a0814cb14f5c3834c063045c9a8c7801cfb` predates the routing change and
fails three routing tests. `main` routes `merger_agreement` to
`merger_agreement_specialist`; `eval_contract` aligns that routing as of
2026-10-17 (live-taxonomy alignment — see the D6 amendment in
`docs/plans/v9.2-relations-provenance-revision.md`), so these tests expect
`merger_agreement_specialist`. The 152 published merger
`expected_specialist` values (and the 8 bundle, 8 stream and 4 fixture rows
built on them) read `merger_agreement_specialist` as of the 2026-11-06 v9.3
amendment (`mailroom_eda.v9_3_merger_routing`; the `v9.3` tag was re-pointed
to include it). Every class now routes to its own specialist.

`run_all.py --phases P0` fetches the public
`Lucius-Morningstar/mailroom-dataset` snapshot into gitignored `data/`
(3,302 rows at the v9.3.1 commit `bac8d66d`). Publishing needs `HF_TOKEN`.
Reading the public snapshot does not. Full-corpus tests skip until that
snapshot exists. `tests/test_contract.py::test_mailroom_contract_snapshot`
asserts the v9.3 schema (35 top-level columns; 36-key `gt_fields` union: v9.2's 34 plus the
corporate `entity_name` and `record_type`) and
registers the five quality-revision meta keys (`clause_count`, `maud_label_count`,
`gt_presence`, `token_estimate`, `context_window_band`) via `GT_META_KEYS`,
so the §64 checker skips them instead of failing on the B2/B4 additions.
`scripts/audit/coverage_matrix.py --check` is the read-only corpus audit.

## HF facts (verified 2026-12-16 UTC, dataset v1 / corpus v9.3.1)

Patch release on `v9.3`: the 1,000 correspondence `doc_text`s get their own Enron mail header
back (`Date`, `From`, `To`, `Cc`, `Subject`, `X-From`, `X-To`, `X-cc`, verbatim from the CMU
maildir). Built by `mailroom_eda.correspondence_headers`.

- Repo: `Lucius-Morningstar/mailroom-dataset`, tag `v9.3.1` (tag object `fd574531`) at commit
  `bac8d66d650863218d70a243530835558054ca1f` (2026-12-06), which is also `main`. The Hub
  branch `correspondence-headers-v9.3` (`cb1e8c98`, first published 2026-11-29) serves
  byte-identical files.
- Same 3,302 rows, `document_id`s, splits and labels as v9.3. On the restored rows and on the
  2 bundle and 8 stream rows that copy them, `content_sha256`, `normalized_text_sha256`,
  `token_estimate` and `context_window_band` are recomputed. New sidecars
  `header_restoration.jsonl` (1,000 rows) and `header_restoration_refused.jsonl` (empty).
- Frozen spec: `src/mailroom_eda/release_specs/v9.3.1.json`; `verify_release.py --all` passes
  for v9.2, v9.3 and v9.3.1.
- Hub `main` is two docs-only commits on top of the tag (2026-12-17): `cc7e1c02` (the card
  and CHANGELOG call v9.3.1 a tag; they called it a branch) and
  `c4528016728e4b75d6f05d1abf870ca87326851d` (the CHANGELOG says v9.3.1 changes correspondence
  text, so results are not comparable with v9.3). Each re-hashes the files in `manifest.txt`.
  The tag is not moved, so the frozen spec still holds.
- `config.py` pins `REPO_TAG="v9.3.1"`, `REPO_REVISION` = `REPO_DATA_REVISION` = `bac8d66d…`.
  The trial namespace is `public-v9.3.1:`; the labeling smoke fixtures are re-recorded on it.
- Matter threads: with the headers back, subject reconstruction finds a subject on 974 of the
  1,000 emails (498 on v9.3) and threads 40 rows; the published matter relations still hold the
  23 rows threaded on the v9.3 text. Reconciling them is a label change for a later release.
- Builds that start from v9.3 must start from v9.3.1 instead, or they drop the headers. The
  v9.4 dedup stage does: `v9_4_revision.BASE_STAGE_DIR` is `data/v9_3_1/base`, fetched and
  sha-checked by `build_v9_4_dedup_labels.py --fetch-base`.

## HF facts (verified 2026-11-07 UTC, dataset v1 / corpus v9.3)

Labels-only revision of v9.2; same 3,302 rows (train 2,979 / test 323),
`document_id`s and text. The blind `default` files are byte-identical to v9.2.
Release notes: the Hub `CHANGELOG.md` (source
`docs/dataset-cards/mailroom-dataset-CHANGELOG.md`).

- Repo: `Lucius-Morningstar/mailroom-dataset`, tag `v9.3`, docs/card commit
  `ccd040f6a1b6b414bdefd161cdc622b68f6dacf8`, data commit
  `7fd99b406ab1b627f43602dd6a3af5fb5b7a3ac5`. The tag was re-pointed on its
  release day (2026-11-06/07) to include the amendment and the card; first
  data commit `6889230c`.
- Corporate presence layer (`mailroom_eda.v9_3_revision`): the v9.2.1 label
  repair (`entity_name`, `record_type`, grounded `subject_matter`, cleaned
  `keywords`, 12 subclass re-assignments) plus 37 per-subclass corporate
  `gt_presence` keys; `labels_version` in `manifest.txt`.
- Merger routing amendment (`mailroom_eda.v9_3_merger_routing`): the 152 merger
  agreements and their 8 bundle, 8 stream and 4 fixture rows route to
  `merger_agreement_specialist`. Every class routes to its own specialist.
- Known gaps (`tests/test_gt_quality.py` pins them): the 91 EX-10 contracts'
  CUAD clauses, and `keywords` on 411 corporate records = `[record type,
  entity]` only.
- Card: `license: other` / `mixed-per-source`; source in
  `docs/dataset-cards/mailroom-dataset.md`.
- `config.py` pins `REPO_TAG="v9.3"`, `REPO_REVISION=ccd040f6…`,
  `REPO_DATA_REVISION=7fd99b40…`.

## HF facts (verified 2026-10-06, dataset v1 / corpus v9.2 quality revision)

Code-only revision of the v9.1 tip below (relations & provenance
completion; plan doc `docs/plans/v9.2-relations-provenance-revision.md`).
No new document sourcing; zero row-set/identity/content drift
(`document_id`, `content_sha256`, `doc_text`, every metadata key
byte-identical). Built + published by `mailroom_eda.v9_2_revision` /
`scripts/build/build_v9_2_quality_revision.py`.

- Repo: `Lucius-Morningstar/mailroom-dataset`, tag `v9.2`, docs/card commit
  `670e8bc6f8d82221f741d5da479ee88bed8cac4a`, data commit
  `d49f60a402ccc090617db58a8593aa971d63a2ff` (revises v9.1 tip `bc9eab28…` /
  data `ed7576b6…` below; same 3,302 rows, train 2,979 / test 323).
- **C1 — annotation provenance SSOT**: published `annotation_method` now
  carries all six §20 regimes instead of only `source_native` + `synthetic`
  — `verified_join` 162 · `llm_zero_shot` 637 · `human_annotated` 96 ·
  `synthetic` 1,100 · `heuristic` 646 · `source_native` 661. `annotation_source`
  aligns to the published `source_corpus` (SEC EDGAR EX-10 contracts move to
  `sec_edgar`; CUAD 600→509, EDGAR 450→541); `annotation_model` =
  `deepseek-chat` on the 637 LLM rows, `annotation_reviewer` = `human` on
  the 96 manual rows.
- **C2 — `_published` removal**: the undocumented build-internal `_published`
  migration column no longer ships; GT parquet is now **35** top-level
  columns (was 36). The nested `gt_fields` union is **34** keys (32 scalar +
  2 matter lists: `relationships`, `related_document_ids`). Staging rejects
  any `_`-prefixed key.
- **C3 — relations completion**: `related_document_ids` is now populated on
  the 23 heuristic matter rows (9 subject threads, all-pairs `document_id`
  targets); the nested `gt_fields.relationships` / `related_document_ids`
  mirrors are canonical copies of the top-level columns (the permanent-`[]`
  split-brain is gone).
- **C4 — `source_revision` override gate** extended to SEC EDGAR EX-10
  contracts, aligning with `source_corpus` (zero live effect today).
- **C5 — GT registry single-sourced**: `release_sections.GT_SCALAR_KEYS`
  (32) / `LEGACY_V7_GT_KEYS` (27) replace three stale inline 27-key lists.
- Workstream S (bundles/streams/fixtures column overlay) is **deferred to
  v9.3** (decision D8).
- `config.py` now pins `REPO_TAG="v9.2"`, `REPO_REVISION=670e8bc6…`,
  `REPO_DATA_REVISION=d49f60a4…`.

## HF facts (verified 2026-09-26, dataset v1 / corpus v9.1 quality revision)

The v9.1 facts below describe the tip the v9.2 revision above revises in
place (same repo, same 3,302 rows) — kept for the pre-C-series schema
(36-column GT parquet, `_published`-bearing, single-regime provenance).

Code-only revision of the v9 tip below (mailroom-issues#196 Phase B —
"Modal + LLM-ingestion formatting"; plan doc
`docs/plans/v9.1-data-quality-hf-revision.md`). No new document sourcing;
zero row-set/identity/content drift (`document_id`, `content_sha256`,
`doc_text`, every pre-existing `gt_fields`/`metadata` key byte-identical).
Built + published by `mailroom_eda.v9_1_revision` /
`scripts/build/build_v9_1_quality_revision.py`.

- Repo: `Lucius-Morningstar/mailroom-dataset`, tip `ed7576b676343e0b402ec5412cded301e629bdee`
  (revises v9 tip `46a4d3c2…` below; same 3,302 rows, train 2,979 / test 323).
- **B1 — weak-indirect signal removal**: `metadata.clause_count` /
  `metadata.maud_label_count` (a direct function of the hidden clause-label
  GT — non-zero leaked "this doc has labeled clauses" to anything scoring
  the blind `default` config) removed from blind metadata; now GT-only in
  `gt_fields.clause_count` / `gt_fields.maud_label_count`.
- **B2 — row-level GT presence codes** (`mailroom_eda.gt_presence`, single-
  sourced with `scripts/audit/coverage_matrix.py`): every row's `gt_fields`
  gained `gt_presence` (JSON) — one of `populated` / `schema_documented_absence`
  / `pending_annotation` / `not_applicable` per label-bearing field. Verified
  **zero `genuine_gap`** at publish time. Live distribution: `populated`
  22,591 · `schema_documented_absence` 2,020 · `not_applicable` 41,338 ·
  `pending_annotation` 91 (the 91 SEC EDGAR EX-10 `contract.cuad_clause_labels`
  rows — issue #30 — now honestly diagnosed as blocked on the Modal/vLLM
  clause-pass credential, not silently `{}`/100%-eligible).
- **B4 — context-window budget bands**: `gt_fields.token_estimate` /
  `gt_fields.context_window_band` (`<=4k` 2,530 · `<=16k` 428 · `<=32k` 120 ·
  `>32k` 224 rows).
- `docclass_uploader.GT_SCALAR_KEYS` extended with the 5 new fields
  (`clause_count`, `maud_label_count`, `gt_presence`, `token_estimate`,
  `context_window_band`) now that they are live on the Hub — `config.py`'s
  `REPO_REVISION` is re-pinned to this tip.
- `bundles` / `streams` / `fixtures` configs and sidecars are byte-identical
  to the v9 tip — read-only inputs, never restaged by this revision.

## HF facts (verified 2026-09-13, dataset v1 / corpus v9)

The v9 facts below describe the tip the v9.1 quality revision above revises
in place (same repo, same 3,302 rows) — kept for the pre-revision schema
(`ground_truth`'s 29-key `gt_fields` set, before B1/B2/B4).

- Repo: `Lucius-Morningstar/mailroom-dataset` (v1, canonically v9; data tip
  `46a4d3c2…`). 3,302 rows (train 2,979 / test 323): insurance_claim 1,100
  (carrier/inpatient/outpatient/pde 600 CMS DE-SynPUF + property 200 GNOTHEIA
  + auto 150 BDR motor + 150 INSURBIAS/§36), correspondence 1,000,
  contract 600 (509 CUAD + 91 SEC EDGAR EX-10), corporate_record 450,
  merger_agreement 152 — 55 strata. Lineage: standalone successor of
  `Lucius-Morningstar/mailroom-corpus` (frozen v8 baseline, 2,000 rows,
  `eafe1ab4` — never destroyed); old `docclass-merged` repo DELETED.
- Configs: `default` (blind, 4 cols) + `ground_truth` (36 top-level cols incl.
  identity/provenance/matter + a `gt_fields` JSON column carrying the 29-key
  §84 complete-GT label set — the EDA layer expands it via
  `download._expand_gt_fields`) + `bundles` (50) + `streams` (62) +
  `fixtures` (32). Sidecars: `ground_truth_hardened.jsonl`,
  `bundles.jsonl`, `streams.jsonl`, `fixtures.jsonl`, `manifest.txt`.
- Split: train 2,979 / test 323 on both configs; filename sets equal.
- v9 expansion (tracking epic #18): correspondence +650 (intent hydrated via
  §20/§43 subject-line heuristics — new `intent_source = heuristic`
  provenance), corporate records +411, contract +91 (EX-10 — no CUAD
  clause annotations), insurance +150 (INSURBIAS narratives + §36 workflow
  docs). The v8 synthetic LOB expansion (property/auto) and the §84 hardened
  columns carry over.
- Correspondence intent (issue #5 + v9): 1,000/1,000 rows carry a canonical
  8-class intent; sources 637 llm_zero_shot + 162 aeslc_join + 105 heuristic
  + 96 manual; 25 flagged_review; all 8 classes in the test split (85 rows).
- Related: `enron-correspondence-dedup`, `mailroom-cuad-contracts-full`,
  `mailroom-s1-corporate-records`, `mailroom-maud-contracts`.

License note: the corpus card is CC-BY-4.0; v8 additions are Apache-2.0
(GNOTHEIA) + MIT (BDR); INSURBIAS is CC-BY-4.0. XpertSystems ins001/ins007/
hlt015 samples are CC-BY-NC-4.0 and were excluded.

## HF facts (verified 2026-09-02, schema v8 — historical baseline)

The v8 facts below describe the frozen baseline repo
(`Lucius-Morningstar/mailroom-corpus`), which remains pinned at `eafe1ab4`
for lineage and is superseded by `mailroom-dataset` above.

- Repo: `Lucius-Morningstar/mailroom-corpus` (v8, 2,000 rows; data tip
  `bba2f750`; hardened release rebuilt on v8 at `eafe1ab4`).
- Composition: insurance_claim 950 (carrier/inpatient/outpatient/pde 600 CMS
  DE-SynPUF + property 200 GNOTHEIA + auto 150 BDR motor),
  contract 509, correspondence 350, merger_agreement 152,
  corporate_record 39.
- Configs: `default` (blind, 4 cols) + `ground_truth` (60 cols incl. labels,
  intent provenance `intent_source`/`intent_confidence`/`intent_status`, AND
  the §84 hardened columns — identity/hashes, evaluation contract,
  matter/group) + `bundles` (38 cols, 50 rows) + `streams` (39 cols, 62 rows
  — §27–§29/§48 STREAM tier: `RUN-SIM-001` interleaved ingress stream over
  the bundle matters, 12 no-matter distractors) + `fixtures` (30 cols, 32
  rows). Built via `scripts/archive/v8/publish_hardened.py` (HUB-022) on
  the v8 base:
  v7 `document_id`s unchanged (0 drift), v8 LOB rows carry their own
  `source_corpus`/`annotation_source` (GNOTHEIA/BDR) + pinned
  `source_revision` via `metadata.source_dataset` / `.source_revision`
  (identity / eval_contract precedence: class map stays authoritative except
  the insurance LOB override — never churn published document_ids).
- Split: train 1,792 / test 208 on both configs; filename sets equal.
- v8 insurance LOB expansion (HUB-028): property rows from
  `gratex/GNOTHEIA-synthetic-insurance-dataset` (Apache-2.0) — FNOL bundles
  stratified by loss event, determination `pending` (no adjudication in
  source); auto rows from
  `bdr-ai-org/insurance-motor-claims-decision-v1` (MIT) — decision letters
  stratified by accident type × APPROVE/REVIEW/REJECT (all reject rows
  included), feature-grounded denial reasons, adjuster pseudonyms. Full GT
  conformance: all 950 insurance rows carry intent/subject/keywords +
  provenance (CMS template-derived backfill); claimed_amount recovered from
  doc text on 10 v7 gap rows; 3 train-only outpatient `:2` date gaps
  documented as source-N/A; test-split nullification enforced (zero empty
  class-relevant keys).
- v7 intent hydration (issue #5): 350/350 correspondence rows carry a
  canonical 8-class intent (payment_demand, notice, analysis, request, update,
  meeting_invite, press_communication, other); 96 manual + 254 llm_zero_shot
  (deepseek-chat, OpenRouter), 162 sha256-exact-body AESLC/Enron joins,
  1 flagged_review. All 8 classes present in the test split.
- Related: `enron-correspondence-dedup`, `mailroom-cuad-contracts-full`,
  `mailroom-s1-corporate-records`, `mailroom-maud-contracts`.

License note: the corpus card is CC-BY-4.0; v8 additions are Apache-2.0
(GNOTHEIA) + MIT (BDR). XpertSystems ins001/ins007/hlt015 samples are
CC-BY-NC-4.0 and were excluded; INSURBIAS (CC-BY-4.0) is deferred to v9
(narratives only, no decision GT).

See the `huggingface` opencode skill for the full Hub-interfacing workflow.