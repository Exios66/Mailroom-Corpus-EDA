# v10 gold corrections: date_filed, claimed_amount, insurer, entity_name, intent

Proposed on 2026-12-17 (insurer and intent added 2026-12-18) from the v9.4 dedup stage (`data/v9_4/stage`, 3,292 rows, built on
v9.3.1), which the v10 build reads, by `python -m mailroom_eda.labeling.gold_fixes propose`. **Nothing here changes gold
yet.** Every row has `decided_by` blank. A correction counts only after the
person who accepts it signs it with their own initials (see "How to accept").

| File | Rows | What it holds |
|---|---:|---|
| `v10_gold_corrections.csv` | 1,532 | proposed corrections, in the `gold-corrections.csv` format |
| `v10_gold_corrections_review.csv` | 169 | corporate names that need a person to decide; no value is proposed |
| `v10_gold_corrections.json` | | the counts below |

## Why

The first strict-review calibration (`docs/plans/v10-strict-label-review.md`,
PR #78) rejected 31 gold labels that were wrong, not just badly quoted, in five
fields. Most faults come from how a source was converted, so every row from
that source has it, not just the rows sampled. One intent label is a single
ruling.

## date_filed: 600 corrections to absence

The 600 CMS DE-SynPUF notices (carrier, inpatient, outpatient and pde, 150
each) print no filing, receipt or processing date. The gold copied a service
date instead:

| Subclass | Gold copied | Rows | Same date already in `date_of_loss` |
|---|---|---:|---|
| carrier | `Service end date` | 150 | `Service start date` |
| outpatient | `Service end date` | 150 | `Service start date` |
| inpatient | `Discharge date` | 150 | `Admission date` |
| pde | `Date of service` | 150 | `Date of service` |

Each correction sets `date_filed` to `schema_documented_absence`. Its `reason`
records the printed line and date the old gold copied, so the service-date
detail stays on record. `date_of_loss` already holds the start of service and
is not changed. The 300 auto and 200 property claims print a real filing date
(`Date filed`, `Date of report (recorded)`, `Date of Report`) and keep it.

## claimed_amount: 450 corrections to absence

The carrier, inpatient and outpatient notices print only `Claim total paid by
Medicare`. That is what Medicare paid after the deductible and coinsurance.
They never print a billed, submitted or claimed charge. In 440 rows the gold is
exactly that paid total. In the other 10 rows the notice prints `N/A` and the
gold is `0.0`. A paid amount is not a claimed amount, so all 450 are set to
`schema_documented_absence`.

Not changed:

- **pde (150):** `Total drug cost` is the cost of the fill, which is what the
  pharmacy claims.
- **auto (300):** `Claimed amount` / `Claim amount` is printed.
- **property (200):** `Estimated Damage` is printed.

`fields.yaml` moves insurance `claimed_amount` from `never_absent` to
`absent_ok`, because the field can now be absent for this reason.

A separate paid-amount field would keep the Medicare figure as a label. That is
a schema change owned by `llm-dojo-scoring`, so it is not part of this
proposal.

## insurer: 350 corrections (150 to the printed name, 200 to absence)

The calibration rejected 3 insurer labels. Both faults run through a whole
subclass:

| Subclass | Printed | Old gold | Correction | Rows |
|---|---|---|---|---:|
| pde | `Insurer: CMS Medicare Part D` | `CMS Medicare` | `CMS Medicare Part D` | 150 |
| property | no insurer; `Product: SynthCountryA01 Property Household/Building Insurance` | the product name | `schema_documented_absence` | 200 |

The labelled lines of the property FNOL bundles name only the insurance product
and an intake web address, not the company that insures the policy. A product is
not an insurer, so the field is absent there. (Correction, 2026-12-25: 8 bundles do
name the company, in the claimant's declaration, and
[`v9_4_label_proposals.csv`](v9_4_label_proposals.csv) proposes that name for each.) `fields.yaml` moves insurance `insurer`
from `never_absent` to `absent_ok` for this reason.

Not changed: carrier, inpatient and outpatient print `Insurer: CMS Medicare`
(the gold matches), and every auto claim's gold matches its printed
`Insurer:` or `Insurance company:` line (`BDR Mutual Insurance Company`, or the
single-letter company codes such as `B` that the source prints).

## intent: 1 ruling

| Document | Old gold | Now | Why |
|---|---|---|---|
| `DOC-b45741bb56a18cd7` | `meeting_invite` | `update` | The top message is a status reply ("He and I talked. You can stop bothering him for now.") to a question about whether Cliff is available. It invites no one to a meeting; only the subject `Re: Meetings next week` mentions one. |

The other 9 rejected intent labels were rejected because the calibration's
evidence quote was the email header, not because the label is wrong. They are a
calibration-setup fault and are not corrected.

## entity_name: 131 corrections, 169 for a person

The field asks for the name **copied as printed**. Each gold name is compared
with the document's printed names. The comparison ignores case, punctuation
and the usual abbreviations (`Inc`/`Incorporated`, `Corp`/`Corporation`,
`Co`/`Company`, `&`/`and`).

| Outcome | Rows | Rule |
|---|---:|---|
| kept | 106 | the gold is printed as it is (spacing aside) |
| corrected: case | 16 | e.g. `BrooQLy Inc.` → `BrooQly Inc.` |
| corrected: punctuation | 61 | e.g. `VERINT SYSTEMS INC` → `Verint Systems Inc.`, `Invea Therapeutics, Inc` → `Invea Therapeutics, Inc.` |
| corrected: wording | 54 | e.g. `AMEDICA Corp` → `Amedica Corporation` (the abbreviation is not printed) |
| needs a person: another party is defined | 70 | the document defines a different `(the "Company")`, e.g. a successor (Great Western) |
| needs a person: not printed | 62 | the gold (usually EDGAR's conformed filer name) is not in the text in any form |
| needs a person: printed with a different legal form | 26 | e.g. gold `Loar Holdings, LLC`, printed `Loar Holdings Inc.`; or the suffix is never printed |
| needs a person: many entities | 11 | the document prints 13–64 organizations and nothing singles one out (e.g. the SunGard power of attorney) |
| no gold (left for labeling) | 38 | `entity_name` is empty and has no presence code |

How the printed form is chosen, in order:

1. the form the document defines as its party;
2. a form with its legal suffix;
3. a form with regular spacing;
4. a form that is not all capitals;
5. the first form.

An abbreviation keeps its period (`Inc.`). A sentence-ending period is dropped.

All five entity_name rejections from the calibration are covered:

| Document | Calibration finding | Here |
|---|---|---|
| `DOC-446d3ab19af75e7d` | `BrooQLy Inc.` mis-cased | corrected to `BrooQly Inc.` |
| `DOC-aa86ac0376fca667` | `VERINT SYSTEMS INC` | corrected to `Verint Systems Inc.` |
| `DOC-682c23dbd8bbf541` | `Invea Therapeutics, Inc` lost its period | corrected to `Invea Therapeutics, Inc.` |
| `DOC-c25b86b17a69c402` | successor named instead of the Company | needs a person: defines `Great Western Bancorporation, Inc.` |
| `DOC-e3c40449f930c4e6` | one name from a list of about 65 | needs a person: 64 organizations printed |

`v10_gold_corrections_review.csv` lists the gold, the reason, the defined
parties and the most-printed candidates. It has blank `decision`, `decided_by`
and `note` columns. To resolve a row, write the answer as a correction row
(`gold_now` = the printed name, or `presence_now` = `schema_documented_absence`).

## Accepted

On 2026-12-18 all 1,532 proposals were signed `JJB`, on the user's approval
(the insurer and intent rulings were made at the user's direction), and
checkpointed to the private staging repo at commit
`e1146266b9758afd21b298ac5ac3a236ecc17d1a`. Its `gold-corrections.csv` holds
1,539 rows: these 1,532 and the 7 intent corrections from 2026-11-06. All 1,539
apply to the v9.4 stage with their `gold_was` still matching. The 169 names in
`v10_gold_corrections_review.csv` are not decided.

## How to accept

1. Read the proposals.
2. Restore the labels root from the private staging repo (`review_portal
   --restore-revision <sha>`). The 7 intent corrections accepted on
   2026-11-06 are in its `gold-corrections.csv`. `adopt` refuses to start a
   new file unless you pass `--new-file`, because a new file would replace the
   staged one at the next checkpoint.
3. Copy the ones you accept into the labels root, signed with your own
   initials. You can do one field at a time:

   ```bash
   PYTHONPATH=src .venv/bin/python -m mailroom_eda.labeling.gold_fixes adopt \
     --initials <yours> --field date_filed --field claimed_amount
   ```

   This writes `docs/reports/audits/v10_labels/gold-corrections.csv`. That
   file is gitignored and backed up to the private staging repo by the next
   checkpoint.

4. The ingest applies each signed row as an override, with provenance
   `override:gold_correction:<initials>`. The build refuses a row whose
   `gold_was` no longer matches the row it targets.

A correction to absence clears the value. It writes
`schema_documented_absence` to both `gt_<class>` and the legacy
`ground_truth` `gt_fields`/`gt_presence`. Gate 6 accepts that presence change
only when it matches the override. As with all labels, nothing goes into the
blind `default` config.

## Regenerate

```bash
PYTHONPATH=src .venv/bin/python -m mailroom_eda.labeling.gold_fixes propose \
  --stage data/v9_4/stage --out docs/reports/audits
```
