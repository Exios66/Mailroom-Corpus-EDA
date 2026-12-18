<div align="center">

<picture>
  <source media="(max-width: 640px)" srcset="docs/assets/readme/hero-mobile.svg"/>
  <img src="docs/assets/readme/hero.svg" alt="Mailroom Corpus EDA: a bar chart of the five document classes in the v9.3 corpus beside the seven analysis phases P0 to P6" width="100%"/>
</picture>

<br/>

[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](pyproject.toml)
[![Corpus v9.3](https://img.shields.io/badge/corpus-v9.3-6C63FF?style=for-the-badge)](src/mailroom_eda/config.py)
[![Seven phases](https://img.shields.io/badge/analysis-P0–P6-22C55E?style=for-the-badge)](run_all.py)
[![Dataset](https://img.shields.io/badge/🤗_HF-mailroom--dataset-FFD21E?style=for-the-badge)](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset)

[![Hub](https://img.shields.io/badge/🏛️_hub-Digital--Mailroom-000?style=flat-square)](https://github.com/LLM-Mailroom-Services/Digital-Mailroom)
[![Report site](https://img.shields.io/badge/📈_interactive-report_site-555?style=flat-square)](https://exios66.github.io/Mailroom-Corpus-EDA/)
[![Summary](https://img.shields.io/badge/📑_findings-SUMMARY__REPORT-555?style=flat-square)](reports/SUMMARY_REPORT.md)

**[Quickstart](#quickstart)** · **[How it works](#how-it-works)** · **[Corpus](#corpus-at-a-glance)** · **[Reports](#reports)** · **[Publishing](#hf-hub-interface)** · **[Where it fits](#where-it-fits)**

</div>

---

<!-- readme-v2.1 -->
<details>
<summary><b>📑 Contents</b></summary>

- [🔬 What is this?](#what-this-does)
- [🤔 When to reach for it](#when-to-reach-for-it)
- [🚀 Quickstart](#quickstart)
- [📊 Corpus at a glance](#corpus-at-a-glance)
- [🧭 How it works](#how-it-works)
- [📑 Reports](#reports)
- [🗂️ Dataset cards](#dataset-cards)
- [🤗 HF Hub interface](#hf-hub-interface)
- [🔎 Key findings](#key-findings)
- [📜 Publishing contracts](#publishing-contracts)
- [✅ Testing and documentation](#testing-and-documentation)
- [🌌 Where it fits](#where-it-fits)
- [❓ FAQ](#faq)
- [🙏 Built on](#built-on)
- [🤝 Contributing, security and license](#contributing-security-and-license)

</details>

<a id="what-this-does"></a>

## 🔬 What is this?

The corpus analysis and publishing source for the Mailroom constellation:
inspect document composition and provenance, identify quality gaps, produce
static and interactive reports, and stage cast-safe exports through the
centralized Hugging Face helpers.

The loader pins **mailroom-dataset v9.3.1**: tag and data commit `bac8d66d`,
**3,302 documents across five classes and 55 strata**.
The pin is defined in [`src/mailroom_eda/config.py`](src/mailroom_eda/config.py);
consumer repositories keep their own explicit revisions. The frozen v8
[`mailroom-corpus`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-corpus)
baseline remains a separate dataset.

Browse the committed [summary](reports/SUMMARY_REPORT.md) and
[interactive report site](https://exios66.github.io/Mailroom-Corpus-EDA/)
without rebuilding the analysis. This project is a virtual, nonbuilt uv
member when imported into Digital-Mailroom; its source repository owns the
analysis and publication helpers.

<div align="center">
<picture>
  <source media="(max-width: 640px)" srcset="docs/assets/readme/stats-mobile.svg"/>
  <img src="docs/assets/readme/stats.svg" alt="By the numbers: 3,302 documents in the v9.3 pin, five document classes, 55 strata, 13,753 CUAD spans, seven analysis phases and 59 figures" width="100%"/>
</picture>
</div>

<a id="when-to-reach-for-it"></a>

## 🤔 When to reach for it

| ✅ Reach for it when… | ↪️ Look elsewhere when… |
| :--- | :--- |
| You want to know what is in `mailroom-dataset` before trusting a model trained or evaluated on it | You want to train or score a model. Training lives in [mailroom-ml](https://github.com/LLM-Mailroom-Services/mailroom-ml) and metrics in [llm-dojo-scoring](https://github.com/Exios66/llm-dojo-scoring) |
| You need to publish to the Hugging Face Hub with cast-safe metadata, safe JSONL line boundaries and SHA-256 verification | You only want to read the data. Download the pinned revision from the Hub; public reads need no token |
| You want reproducible figures and tables from a pinned corpus revision | You want to analyze the frozen v8 baseline. The analysis reads v9.3; v8 is the separate [`mailroom-corpus`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-corpus) dataset, with its tooling archived under `scripts/archive/v8/` |

<a id="quickstart"></a>

<a id="quick-start"></a>
<a id="getting-started"></a>

## 🚀 Quickstart

<div align="center">
<img src="docs/assets/readme/terminal.svg" alt="Animated terminal: clone, create the Python 3.13 venv, install the pinned requirements, list the commands, fetch the corpus and run the full analysis" width="90%"/>
</div>

The project declares Python **3.12+**. Its pinned standalone
[`requirements.txt`](requirements.txt) targets **Python 3.13**; use that
interpreter for the reproducible setup below.

```bash
git clone https://github.com/Exios66/Mailroom-Corpus-EDA.git
cd Mailroom-Corpus-EDA
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# Read-only command discovery, then download the pinned public corpus.
.venv/bin/python run_all.py --help
.venv/bin/python run_all.py --phases P0

# Full analysis writes local reports and staged exports; it does not publish.
.venv/bin/python run_all.py

# Once data exists, regenerate just the figures (comma-separated phases).
.venv/bin/python run_all.py --phases P3,P4
```

Public corpus reads do not require `HF_TOKEN`. Publication is a separate,
explicit operation. `data/` is gitignored; `reports/` contains committed
canonical results. Interactive Plotly HTML includes per-render UUIDs, so
inspect regenerated figures as scratch output rather than replacing the
committed reports incidentally.

<a id="corpus-at-a-glance"></a>

## 📊 Corpus at a glance

<div align="center">
<img src="docs/assets/readme/tui.svg" alt="Terminal dashboard: the five document classes with counts and shares of the 3,302-document v9.3 corpus, beside a log of what the analysis produced" width="90%"/>
</div>

<div align="center">

| Metric | Value |
|:---|:---|
| **Documents** | 3,302 |
| **Doc Types** | 5 (insurance_claim, contract, correspondence, merger_agreement, corporate_record) |
| **Strata** | 55 |
| **Imbalance Ratio** | 7.2× |
| **CUAD Spans** | 13,753 |
| **Offset Match** | 100% |

</div>

<div align="center">

| Class | Count | % |
|:---|---:|---:|
| `insurance_claim` | 1,100 | 33.3% |
| `correspondence` | 1,000 | 30.3% |
| `contract` | 600 | 18.2% |
| `corporate_record` | 450 | 13.6% |
| `merger_agreement` | 152 | 4.6% |

</div>

<a id="how-it-works"></a>
<a id="pipeline-run_allpy"></a>

## 🧭 How it works

<div align="center">
<picture>
  <source media="(max-width: 640px)" srcset="docs/assets/readme/flow-mobile.svg"/>
  <img src="docs/assets/readme/flow.svg" alt="Seven analysis phases, P0 to P6, from fetching the pinned corpus to the correspondence intent audit, and the reports they leave under reports/ and docs/" width="100%"/>
</picture>
</div>

`run_all.py` executes seven phases. Reports and exports remain local unless
you invoke a publishing command explicitly.


<div align="center">

| Phase | What | Output |
|:---|:---|:---|
| **P0** | Corpus download + manifest validation | `data/parquet/**` |
| **P1** | Structural integrity & provenance audit | `reports/tables/integrity_report.json` |
| **P2** | Composition: strata, imbalance, provenance | `strata_counts.csv`, `imbalance_metrics.json` |
| **P3** | Static PNG figures + EDA tables | `reports/figures/`, `reports/tables/` |
| **P4** | Interactive Plotly HTML figures | `reports/figures_interactive/` |
| **P5** | Cast-safe JSONL + parquet staging helpers | `data/staging/` |
| **P6** | Correspondence intent coverage & provenance audit | `reports/SUMMARY_REPORT.json` |

</div>

Only a complete, error-free seven-phase run writes `reports/SUMMARY_REPORT.json`.
Subset runs and `--no-interactive` leave the full summary untouched.

<a id="reports"></a>

## 📑 Reports

| Artifact | Description |
|:---|:---|
| [`reports/SUMMARY_REPORT.md`](reports/SUMMARY_REPORT.md) | Narrative summary of all findings |
| [`reports/figures/`](reports/figures/) | 36 static PNGs (text/token, CUAD, MAUD, claims, correspondence, imbalance, temporal, metadata, and 31–36: label quality, annotation provenance, routing, context bands, quality watchlist, split coverage) |
| [`reports/figures_interactive/`](reports/figures_interactive/) | 23 Plotly HTML figures (the five new ones, 31–34 and 36, load plotly.js from a CDN, ~10–25 KB each; 35 is static only) |
| [`reports/index.html`](reports/index.html) | The [live report site](https://exios66.github.io/Mailroom-Corpus-EDA/), built by `scripts/reports/generate_index.py` and published to `gh-pages` with `scripts/reports/deploy_site.py --push` |
| [`reports/tables/`](reports/tables/) | CSV/JSON tables |

<a id="dataset-cards"></a>

## 🗂️ Dataset cards

<details>
<summary><b>The five source corpora and their cards</b></summary>

Per-source documentation for the corpora integrated into [`mailroom-dataset`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset) lives in [`docs/dataset-cards/`](docs/dataset-cards/):

| Corpus | Doc Type | Count | Card |
|:---|:---|---:|:---|
| CUAD contracts + SEC EDGAR EX-10 | `contract` | 600 | [View →](docs/dataset-cards/cuad-contracts.md) |
| MAUD merger agreements | `merger_agreement` | 152 | [View →](docs/dataset-cards/maud-merger-agreements.md) |
| S-1 + EDGAR corporate records | `corporate_record` | 450 | [View →](docs/dataset-cards/s1-corporate-records.md) |
| Enron correspondence | `correspondence` | 1,000 | [View →](docs/dataset-cards/enron-correspondence.md) |
| CMS DE-SynPUF + GNOTHEIA + BDR + INSURBIAS insurance claims | `insurance_claim` | 1,100 | [View →](docs/dataset-cards/cms-desynpuf-insurance-claims.md) |

</details>

<a id="hf-hub-interface"></a>

## 🤗 HF Hub interface

The upload/publish helpers previously living in `llm-entity-extraction` (pruned from the monorepo in DMR-079; standalone repo only) are centralized here:

| Module | Purpose |
|:---|:---|
| `src/mailroom_eda/hf_interface.py` | Hub client (upload, sha256 verify, repo mgmt) |
| `src/mailroom_eda/dataset_export.py` | Cast-safe metadata (KANBAN-076), JSONL line-boundary safety (KANBAN-088), parquet staging |
| `src/mailroom_eda/docclass_uploader.py` | Docclass v7 publish, surgical card rendering, blind-label strip, GT leak guard |
| `src/mailroom_eda/intent_backfill.py` | Correspondence intent hydration (issue #5): cross-walk, Enron/AESLC sha256 join, LLM pass |
| `src/mailroom_eda/token_budget.py` | Token estimation & budget coverage |

<a id="cli-commands"></a>

### CLI commands

<details>
<summary>v9 build/publish, intent backfill & verification</summary>

```bash
# v9 mailroom-dataset build — stage-only by default
.venv/bin/python scripts/build/build_v9.py

# ...and publish to https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset
HF_TOKEN=hf_... .venv/bin/python scripts/build/build_v9.py --publish

# Correspondence intent backfill (issue #5; needs OPENROUTER_API_KEY for LLM pass)
.venv/bin/python scripts/backfill/backfill_intent.py --check
.venv/bin/python scripts/backfill/backfill_intent.py --join-only
.venv/bin/python scripts/backfill/backfill_intent.py            # full Phases 1-5

# Byte-verify a local export against the Hub
.venv/bin/python scripts/publish/verify_hf.py --repo Lucius-Morningstar/mailroom-dataset \
    --jsonl data/ground_truth_hardened.jsonl
```

</details>

> Frozen v8 tooling (build_v8 / publish_hardened / reconcile_gt_v8 /
> publish_docclass / export_docclass) is archived under
> `scripts/archive/v8/`; the one-time v9 EDGAR/draw sourcing lives under
> `scripts/archive/v9-acquisition/`. See [the script index](scripts/README.md).

<a id="key-findings"></a>

## 🔎 Key findings

- **Merger agreements are longest**: mean ~89k chars ≈ 22k tokens (heuristic) — **max ~252k chars ≈ 63k heuristic tokens**; budget for the actual tokenizer, prompt overhead and output, and chunk long agreements where needed
- **Insurance claims uniformly short**: ~690 chars, σ=953 — six LOB subtypes (carrier/inpatient/outpatient/pde + property/auto)
- **Token budget**: 77% ≤4k, 90% ≤16k, 93% ≤32k, 99.8% ≤131k
- **CUAD**: 509 annotated contracts × 41 clause types; 13,753 spans, 100% exact offset (91 v9 EX-10 contracts carry no CUAD spans)
- **MAUD**: 152 agreements × 22 tasks; 3 tasks annotated on every agreement
- **Insurance**: 13/13 fields 100% filled; coverage determination fully populated
- **Correspondence**: intent 100% hydrated (1,000/1,000, four provenance paths incl. v9 `heuristic`); sentiment-labeled subset

<a id="publishing-contracts"></a>

## 📜 Publishing contracts

All Hub writes go through `mailroom_eda.hf_interface`, `dataset_export` and
the version-specific builders. Preserve uniform string metadata, JSONL line
boundaries, blind-config label separation, revision pins and SHA-256 checks.
Use the [script index](scripts/README.md) and
[revision plans](docs/plans/) for the exact build and publish sequence;
legacy v8 helpers target the frozen baseline, not the v9 dataset by default.

<a id="testing-and-documentation"></a>

## ✅ Testing and documentation

```bash
.venv/bin/python -m pip install "pytest>=8.0" "openpyxl==3.1.5" "ruff==0.17.7"
.venv/bin/python -m pytest tests/
.venv/bin/ruff check .
```

Full-corpus tests need the P0 snapshot. Taxonomy integration tests also need
the sibling llm-mailroom checkout described in [AGENTS.md](AGENTS.md); these
are not dependency-free tests. For the read-only corpus coverage audit:

```bash
.venv/bin/python scripts/audit/coverage_matrix.py --check
```

| Reference | Purpose |
| :--- | :--- |
| [Dataset cards](docs/dataset-cards/) | Sources, annotations and licenses |
| [Summary report](reports/SUMMARY_REPORT.md) | Committed findings and corpus counts |
| [Scripts](scripts/README.md) | Build, audit, backfill and verification commands |
| [Agent and contributor rules](AGENTS.md) | Publishing, determinism and report policy |

<a id="where-it-fits"></a>

## 🌌 Where it fits

<div align="center">
<picture>
  <source media="(max-width: 640px)" srcset="docs/assets/readme/constellation-mobile.svg"/>
  <img src="docs/assets/readme/constellation.svg" alt="Data-flow map of the Mailroom constellation with Mailroom-Corpus-EDA highlighted: it publishes the dataset to the Hugging Face Hub, and consumer repositories keep their own explicit revisions" width="100%"/>
</picture>
</div>

| | Neighbour | Relationship |
| :---: | :--- | :--- |
| 🏛️ | [`Digital-Mailroom`](https://github.com/LLM-Mailroom-Services/Digital-Mailroom) | The integration hub. It imports this repository as a virtual, nonbuilt uv member |
| 🤗 | [`mailroom-dataset`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset) | The corpus published through this repository's centralized helpers, pinned here at v9.3 |
| 🧠 | [`llm-mailroom`](https://github.com/Exios66/llm-mailroom) | The pipeline. It keeps its own explicit dataset revision, and the taxonomy integration tests here need a sibling llm-mailroom checkout |
| 🥋 | [`llm-dojo-scoring`](https://github.com/Exios66/llm-dojo-scoring) | The scoring engine in the same constellation; this repository does not redefine metrics |

<a id="faq"></a>

## ❓ FAQ

<details>
<summary><b>Do I need a Hugging Face token?</b></summary>

Not to read. Public corpus reads work without `HF_TOKEN`; publication is a separate, explicit operation (for example `build_v9.py --publish`) and is the only step that needs one.

</details>

<details>
<summary><b>Will running the analysis publish anything?</b></summary>

No. `run_all.py` writes local reports and staged exports only. Reports and exports remain local unless you invoke a publishing command explicitly.

</details>

<details>
<summary><b>Which revision does the analysis read?</b></summary>

**mailroom-dataset v9.3.1**: tag and data commit `bac8d66d`, pinned in [`src/mailroom_eda/config.py`](src/mailroom_eda/config.py). Consumer repositories keep their own explicit revisions.

</details>

<details>
<summary><b>Why did my figures change when the data did not?</b></summary>

Interactive Plotly HTML embeds per-render UUIDs, so every regeneration differs byte for byte. Treat regenerated figures as scratch output rather than replacing the committed reports incidentally.

</details>

<details>
<summary><b>Why are some tests skipped?</b></summary>

Full-corpus tests need the P0 snapshot (`run_all.py --phases P0`), and taxonomy integration tests need a sibling llm-mailroom checkout as described in [AGENTS.md](AGENTS.md).

</details>

<a id="built-on"></a>

## 🙏 Built on

The analysis and publishing stack:

| Project | What it does here |
| :--- | :--- |
| [pandas](https://pandas.pydata.org/) · [PyArrow](https://arrow.apache.org/docs/python/) · [NumPy](https://numpy.org/) | Parquet loading, composition tables and integrity checks |
| [SciPy](https://scipy.org/) | Composition statistics behind the imbalance and strata analysis |
| [Matplotlib](https://matplotlib.org/) · [seaborn](https://seaborn.pydata.org/) · [squarify](https://github.com/laserson/squarify) · [Plotly](https://plotly.com/python/) | The static PNG and interactive HTML figures |
| [🤗 Hub client](https://github.com/huggingface/huggingface_hub) | Corpus download and the centralized publish helpers |
| [tiktoken](https://github.com/openai/tiktoken) | Optional exact token counts (`token_budget.estimate_tokens_tiktoken`); the committed budget tables use a 4-chars-per-token heuristic |
| The source corpora | CUAD, SEC EDGAR, MAUD, S-1 filings, Enron, CMS DE-SynPUF and the claim sets credited in the [dataset cards](docs/dataset-cards/) |

<a id="contributing-security-and-license"></a>

## 🤝 Contributing, security and license

| | |
| :--- | :--- |
| **Contributing** | Read [`AGENTS.md`](AGENTS.md) for the publishing, determinism and report policy. All Hub writes go through the centralized helpers, never ad-hoc upload code. The hub [contributing guide](https://github.com/LLM-Mailroom-Services/Digital-Mailroom/blob/main/CONTRIBUTING.md) covers the card workflow and the import into Digital-Mailroom. |
| **Security** | Report vulnerabilities, including leaked tokens, privately as described in the hub [security policy](https://github.com/LLM-Mailroom-Services/Digital-Mailroom/blob/main/SECURITY.md), which covers this package. |
| **License** | The code is under the [MIT License](LICENSE). Each source corpus keeps its own license; see the [dataset cards](docs/dataset-cards/). If you use the dataset or this audit code, please cite it with [`CITATION.cff`](CITATION.cff) (GitHub's "Cite this repository" button). |

---

<div align="center">

**[Digital-Mailroom](https://github.com/LLM-Mailroom-Services/Digital-Mailroom)** ·
**[llm-mailroom](https://github.com/Exios66/llm-mailroom)** ·
**[llm-dojo-scoring](https://github.com/Exios66/llm-dojo-scoring)** ·
**[The-Mailroom](https://github.com/Exios66/The-Mailroom)** ·
**[local-mailroom-sandbox](https://github.com/Exios66/local-mailroom-sandbox)** ·
**[Mailroom-Corpus-EDA](https://github.com/Exios66/Mailroom-Corpus-EDA)** ·
**[mailroom-ml](https://github.com/LLM-Mailroom-Services/mailroom-ml)**

<sub>Mailroom Corpus EDA · one of the Mailroom constellation's independent source repositories, with shared interfaces.</sub>
<br/>
<sub>Core packages integrate in Digital-Mailroom; mailroom-ml is a standalone contractor.</sub>
<br/>
<sub>📊 <i>Know your corpus before you trust your model.</i> · Artwork: <a href="docs/assets/readme/README.md">design and regeneration</a></sub>

</div>
