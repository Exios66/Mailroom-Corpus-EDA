# CMS carrier claims printed as approved that the source does not show as approved

Checked on 2026-12-30 against `mailroom-dataset` v9.3.1. **The published releases still have this fault. It is fixed in
the staging build that v10 is made from** (see "The fix").

Seven of the 150 CMS carrier claims print `COVERAGE DETERMINATION: APPROVED`, and their gold label says `approved`.
The CMS source file shows six of them as partly denied and one as fully denied.

**The gold label matches the document in all seven.** The mistake is in the document text. The renderer that made
these notices wrote "approved" on every claim without reading the line processing codes. Do not correct only the
label: it would then contradict the text a model reads.

| Document | Claim | Split | Source outcome | Line codes | Denied and unpaid lines |
|---|---|---|---|---|---|
| `DOC-6356fdf0e6dd934d` | `carrier:887103388874951` | test | partial | A, O, O, C, C | 4, 5 |
| `DOC-92a550d5acefb6b7` | `carrier:887263386154906` | train | partial | N, C | 2 |
| `DOC-aa59b745ab58fb9f` | `carrier:887533385769536` | train | denied | C | 1 |
| `DOC-bad3244b0ba40b77` | `carrier:887953389285318` | train | partial | A, C, A | 2 |
| `DOC-c89c9134db9e8f1e` | `carrier:887783389153463` | train | partial | A, C | 2 |
| `DOC-d5d6261d51f109c5` | `carrier:887533386749226` | test | partial | C, A | 1 |
| `DOC-dc32c958122a08d5` | `carrier:887893388434375` | train | partial | A, A, C, A | 3 |

[`cms_carrier_outcomes.csv`](cms_carrier_outcomes.csv) adds the source file and line number for each claim.

## How the outcome is read

Each carrier line has a CMS processing code (`LINE_PRCSG_IND_CD`). Codes `B`, `C`, `D`, `N` and `P` are denials. A line
counts as denied when it has one of those codes and Medicare paid nothing. A claim is `denied` when every line is
denied, `partial` when some are, and `approved` otherwise. The rule is
in the claims-data-eda
[data dictionary](https://github.com/Exios66/claims-data-eda/blob/main/docs/DATA_DICTIONARY.md).

The other 143 carrier claims are approved under the same rule. The 450 inpatient, outpatient and prescription claims
cannot be checked, because their source files record no decision. Their printed "approved" is the renderer's wording.

## Effect

- A model that answers `approved` on these seven is scored as correct, and it is right about the text it was given.
  Scores do not need to be recalculated.
- The dataset has no CMS example of a denied or partly denied claim, although the source has many: 18,527 denied
  and 244,084 partly denied out of 4,741,335 carrier claims in Sample 1.

## The fix

The v9.4 staging build, which v10 reads, replaces all 150 carrier notices with the current claims-data-eda rendering
(`src/mailroom_eda/cms_carrier_rerender.py`). All 150 change, not just the seven, because the new notice also prints each
service line's outcome; seven odd-looking notices would give the answer away.

| Notices | What changes besides the line outcomes |
|---:|---|
| 7 | Outcome, denial reason, keywords and summary now follow the source: 6 partial, 1 denied |
| 9 | Still approved, with nothing paid: the total prints `$0.00` instead of `N/A`, and the notice says no payment was due |
| 2 | Still approved: an empty second service line the old renderer dropped is printed, and the line count in the description follows |
| 132 | Nothing in the notice |

Apart from the payments below, every other label stays as it was, and so do document ids and splits. Rebuild the replacement file with
`scripts/build/build_cms_carrier_rerender.py` (`--check` compares it).

**Payments in the labels.** In v9.3.1, 53 of the 150 rows (four of the seven above and 49 approved ones) state the wrong
payment in `keywords` and `subject_matter`. The old labels took the first service line's allowed amount instead of the
total Medicare paid. All 53 now state the total the notice prints.

The standalone
[`cms-desynpuf-insurance-claims`](https://huggingface.co/datasets/Lucius-Morningstar/cms-desynpuf-insurance-claims)
v2.0 already prints and labels outcomes from the source.
