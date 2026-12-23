---
pretty_name: Mailroom Dataset
license: other
license_name: mixed-per-source
license_link: https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset#sources-and-licenses
language:
- en
task_categories:
- text-classification
- token-classification
task_ids:
- multi-class-classification
- named-entity-recognition
annotations_creators:
- expert-generated
- machine-generated
language_creators:
- found
multilinguality:
- monolingual
source_datasets:
- Lucius-Morningstar/enron-correspondence-dedup
- theatticusproject/cuad
- bdr-ai-org/insurance-motor-claims-decision-v1
- feihuangfh/INSURBIAS
- gratex/GNOTHEIA-synthetic-insurance-dataset
size_categories:
- 1K<n<10K
tags:
- legal
- contracts
- correspondence
- insurance
- corporate-records
- evaluation
- arxiv:2103.06268
- arxiv:2301.00876
configs:
- config_name: default
  data_files:
  - split: train
    path: parquet/default/train/*
  - split: test
    path: parquet/default/test/*
- config_name: ground_truth
  data_files:
  - split: train
    path: parquet/ground_truth/train/*
  - split: test
    path: parquet/ground_truth/test/*
- config_name: bundles
  data_files:
  - split: train
    path: parquet/bundles/train/*
  - split: test
    path: parquet/bundles/test/*
- config_name: streams
  data_files:
  - split: train
    path: parquet/streams/train/*
  - split: test
    path: parquet/streams/test/*
- config_name: fixtures
  data_files:
  - split: train
    path: parquet/fixtures/train/*
  - split: test
    path: parquet/fixtures/test/*
---

# Mailroom Dataset

{{rows}} real and synthetic business documents across five classes (contracts, merger agreements, correspondence, insurance claims and corporate records) for **evaluating** document triage: classification, routing, field extraction, grouping and recovery. Documents arrive *blind*; ground truth is kept in a separate config so a model under test never sees a label.

**Current release: v9.4** (Hub tag [`v9.4`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset/tree/v9.4)). Pin a tag in evaluations; `main` moves.

<!-- v9.4:classes -->

## Quick start

```python
import json
from datasets import load_dataset

repo = "Lucius-Morningstar/mailroom-dataset"
docs = load_dataset(repo, "default", revision="v9.4")["test"]       # documents
gold = load_dataset(repo, "ground_truth", revision="v9.4")["test"]  # labels, identity, eval contract
gold_by_name = {r["filename"]: r for r in gold}

# The model sees text and prompt only: filename and metadata can reveal answers.
# Keep each filename beside its prediction, outside the model input, for the join.
for name, doc in zip(docs["filename"], docs.select_columns(["doc_text", "prompt"])):
    prediction = my_model(doc["doc_text"], doc["prompt"])          # your model here
    row = gold_by_name[name]
    labels = json.loads(row["gt_fields"])                           # gt_fields is a JSON string
    presence = json.loads(labels["gt_presence"])                    # per-field presence code
    # score prediction against row["expected"], labels and presence
```

## Configs

| config | rows | contents |
|---|---:|---|
| `default` | {{rows}} | `filename`, `doc_text`, `prompt`, `metadata`. No label columns, but see the metadata caveat under [Bias and limitations](#bias-and-limitations). |
| `ground_truth` | {{rows}} | class and subclass, `gt_fields` (JSON), identity and hashes, the evaluation contract, matter grouping and provenance |
| `bundles` | {{bundles}} | synthetic multi-document families built over real anchor documents (flagged `synthetic_constructed`) |
| `streams` | {{streams}} | one interleaved ingress stream (`RUN-SIM-001`) over the bundle matters, with 12 unrelated distractors |
| `fixtures` | {{fixtures}} | recovery and adversarial cases: calibration quartet, arbiter scenarios, failure stages |

<details><summary><code>ground_truth</code> columns (35)</summary>

| group | columns |
|---|---|
| labels | `expected`, `expected_subclass`, `gt_fields` |
| identity | `document_id`, `content_sha256`, `normalized_text_sha256`, `source_corpus`, `source_document_id`, `source_filename`, `source_revision` |
| evaluation contract | `expected_specialist`, `expected_stage`, `review_expected`, `review_reason`, `retry_expected`, `expected_post_retry_state` |
| provenance | `annotation_source`, `annotation_method`, `annotation_model`, `annotation_prompt_version`, `annotation_confidence`, `annotation_reviewer`, `annotation_timestamp` |
| matter and grouping | `matter_id`, `matter_construction`, `group_id`, `group_role`, `thread_position`, `thread_size`, `thread_evidence`, `relationships`, `related_document_ids` |
| other | `filename`, `prompt`, `split` |

`gt_fields` holds the class's label fields plus `gt_presence`, `token_estimate`, `context_window_band` (`<=4k`, `<=16k`, `<=32k`, `>32k`), `clause_count` and `maud_label_count`. CUAD and MAUD clause annotations are in `cuad_clause_labels` and `maud_clause_labels`.

Absence is an empty string: v9.4 replaced the `"nan"` placeholder that earlier releases left in six fields of the GNOTHEIA and BDR insurance rows. The `"N/A"` dates on 3 CMS outpatient claims are the source's own marker; keep them.

</details>

### Presence codes

Every label-bearing field in `gt_presence` carries one code, so a blank value is never ambiguous:

| code | meaning | cells |
|---|---|---:|
| `populated` | a real expected value | {{presence_populated}} |
| `schema_documented_absence` | the field applies, but this document has none (e.g. `denial_reasons` on an approved claim) | {{presence_schema_documented_absence}} |
| `pending_annotation` | not labeled yet (the {{pending_cuad}} SEC EDGAR EX-10 contracts' CUAD clauses) | {{presence_pending_annotation}} |
| `not_applicable` | the class never carries this field | {{presence_not_applicable}} |

A field missing from `gt_presence` is **unlabeled**. Scorers should exclude it from both sides, so neither a filled nor an empty prediction counts. On corporate records, the per-subclass entity fields from `llm-dojo-scoring`'s corporate-record schema stay unlabeled until they are annotated.

## Splits

A row is in `test` when `md5(filename) % 10 == 0` (≈10%). The rule is stable across releases. The splits are an evaluation partition for reproducible sampling, not a training/validation design: this is not a training corpus.

## Sources and licenses

| class | source | rows | license |
|---|---|---:|---|
| contract | CUAD v1 ([`theatticusproject/cuad`](https://huggingface.co/datasets/theatticusproject/cuad)) | {{src_cuad}} | CC BY 4.0 |
| contract | SEC EDGAR EX-10 exhibits | {{src_ex10}} | public SEC filings; company-authored, not US-government works (see below) |
| merger_agreement | MAUD v1 (Zenodo 7500064) | {{src_maud}} | CC BY 4.0 |
| corporate_record | SEC EDGAR S-1 / 8-K exhibits | {{src_corporate}} | public SEC filings; company-authored, not US-government works (see below) |
| correspondence | Enron, deduplicated ([`enron-correspondence-dedup`](https://huggingface.co/datasets/Lucius-Morningstar/enron-correspondence-dedup)) | {{src_enron}} | research use; contains real names |
| insurance_claim | CMS DE-SynPUF (synthetic Medicare claims) | {{src_cms}} | US public domain |
| insurance_claim | GNOTHEIA synthetic property FNOL | {{src_gnotheia}} | Apache-2.0 |
| insurance_claim | BDR motor-claim decisions | {{src_bdr}} | MIT |
| insurance_claim | INSURBIAS claim narratives | {{src_insurbias}} | CC BY 4.0 |

The licensing is mixed, so the Hub metadata says `mixed-per-source`. CC BY 4.0 covers this compilation and its labels; each document keeps its source's terms, as listed above. SEC EDGAR filings are free to access and reuse under the SEC's [public-access terms](https://www.sec.gov/about/webmaster-frequently-asked-questions), but the companies wrote them, so they are not US-government works and this card does not claim they are in the public domain. The Enron emails are released for research use and contain real names. CC BY-NC sources were excluded.

## Annotation

Labels come from six regimes, recorded per row in `annotation_method`:

| `annotation_method` | rows | what it means |
|---|---:|---|
| `synthetic` | {{am_synthetic}} | generated with the document (insurance sources) |
| `source_native` | {{am_source_native}} | the source corpus's own expert labels (CUAD, MAUD) |
| `heuristic` | {{am_heuristic}} | deterministic rules over the document or its metadata |
| `llm_zero_shot` | {{am_llm_zero_shot}} | `deepseek-chat` zero-shot (correspondence intent), with confidence and status |
| `verified_join` | {{am_verified_join}} | exact sha256 body match to AESLC/Enron gold |
| `human_annotated` | {{am_human_annotated}} | a person's label |

Correspondence intent uses a closed 8-class vocabulary: `payment_demand`, `notice`, `analysis`, `request`, `update`, `meeting_invite`, `press_communication`, `other`. All eight occur in the test split.

## Personal information

The correspondence class is real Enron email: it contains the names and addresses of real people. Use it for evaluation only, and do not use it to profile individuals. The insurance claims are synthetic or anonymized; contracts, mergers and corporate records are public filings.

## Bias and limitations

- Contracts, mergers and corporate records are US public-company filings; other jurisdictions are rare.
- The insurance claims are synthetic and simpler than real claim files.
- {{intent_machine}} of the {{src_enron}} correspondence intents are machine labels ({{intent_llm}} `llm_zero_shot`) or heuristics ({{intent_heuristic}}); {{intent_human}} are human or exact gold joins. `intent_source` and `intent_status` say which, and {{intent_flagged}} rows are `flagged_review`.
- On {{corp_keywords_only}} SEC EDGAR corporate records, `keywords` holds only the record type and the entity name. The v9.2.1 repair removed the exhibit, form, accession and CIK strings that filled it before. Treat these keywords as not yet labeled.
- Corporate-record `entity_name` is the EDGAR filer name, not always the string printed in the document (about a quarter differ, mostly `Co.` vs `Company`).
- **Blind metadata is not fully blind.** Some source fields in `default`'s `metadata` give away the answer without reading the text: the subclass (`category`, `lob`, `claim_subtype`, `exhibit_description`), the class (which keys are non-empty, and source-style filenames such as `carrier:…`), insurance `claim_number` (`source_row_id`), and on the {{src_maud}} merger agreements the per-category MAUD annotation counts (`maud_categories`). To score a model fairly, give it `doc_text` and `prompt` only. v10 removes metadata and filenames from the blind config.

## Versions

| tag | change |
|---|---|
| [`v9.4`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset/tree/v9.4) | {{removed}} duplicate documents removed ({{base_rows}} → {{rows}} rows), listed in `dedup_removed.jsonl`; `"nan"` placeholders in insurance labels emptied; every other row, `document_id` and text unchanged from v9.3.1 |
| [`v9.3.1`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset/tree/v9.3.1) | Correspondence `doc_text` gets each email's own `Date` / `From` / `To` / `Cc` / `Subject` / `X-From` / `X-To` / `X-cc` header back, verbatim from the CMU maildir; text hashes and token fields recomputed; rows, ids and labels unchanged |
| [`v9.3`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset/tree/v9.3) | Corporate records gain per-subclass presence keys; merger agreements route to `merger_agreement_specialist` (labels only; rows and text unchanged). Labels are versioned separately (`labels_version` in `manifest.txt`). |
| `v9.2.1` (branch) | Corporate-record label repair: `entity_name`, `record_type`, grounded `subject_matter` |
| [`v9.2`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset/tree/v9.2) | Six-regime annotation provenance; `related_document_ids` populated; build-internal column removed |
| [`v9.1`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset/tree/v9.1) | Label-derived counts moved out of the blind config; presence codes; context-window bands |
| v9 | 3,302 rows: correspondence, corporate records, EX-10 contracts and insurance narratives added to the v8 base |
| v8 | [`mailroom-corpus`](https://huggingface.co/datasets/Lucius-Morningstar/mailroom-corpus), 2,000 rows (frozen at `eafe1ab4`) |

Releases v9 to v9.3.1 keep the row set and `document_id`s unchanged; v9.4 removes {{removed}} duplicate rows and keeps every other `document_id`. Document text is unchanged except in v9.3.1, which restores the email headers of the 1,000 correspondence documents. Release notes: [`CHANGELOG.md`](CHANGELOG.md). Byte checksums for every file are in this revision's [`manifest.txt`](manifest.txt).

<!-- v9.4:changes -->

## Citation

```bibtex
@misc{mailroom_dataset,
  title        = {Mailroom Dataset: An Evaluation and Ingress Simulation Corpus for Legal Document Triage},
  author       = {Morningstar, Lucius},
  year         = {2026},
  howpublished = {Hugging Face: \url{https://huggingface.co/datasets/Lucius-Morningstar/mailroom-dataset}}
}
```

Please also cite the source corpora you use: CUAD ([arXiv:2103.06268](https://arxiv.org/abs/2103.06268)) and MAUD ([arXiv:2301.00876](https://arxiv.org/abs/2301.00876)).

Issues and pull requests: [Exios66/Mailroom-Corpus-EDA](https://github.com/Exios66/Mailroom-Corpus-EDA).
