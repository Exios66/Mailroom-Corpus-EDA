# v10: strict review of proposed ground-truth labels

Status: built and tested. **Nothing has been spent.** The calibration run is the next step
and needs the maintainer's initials and a cap.

## Why

Every label the v10 campaign generates must meet its field's specification: type, format,
vocabulary, absence policy and meaning. It must also be accurate to the document. The
campaign already checks evidence and groundedness in code and requires two models to
agree. Those checks cannot see a value that is printed in the document and fits the type
but answers the wrong question:

- the recipient given as the sender;
- the filing date given as the date of loss;
- a deductible given as the claimed amount;
- a name cut short;
- a plausible label the text does not support.

A strict reviewer reads the whole document and the field's full specification, and
catches these.

## What it does

`mailroom_eda.labeling.strict_review` sends each proposed label through three stages. A
person still promotes it.

1. **Precheck (free).** `verify.check_field` checks that the evidence is verbatim and the
   value is grounded for its type. The field's absence policy must allow the proposed
   status: `never_absent` takes no absence, and an `evidence_only` field cannot be absent
   on silence. A failure is a rejection, and no model is called.
2. **Strict reviewer (paid).** Claude Opus 5.5 (`claude-opus-5-5`, effort `high`) reads
   the whole document and, for each proposal, the field's full specification:
   - the `fields.yaml` entry;
   - the Dojo scoring type, with a rule for what a correct value of that type looks like;
   - the closed vocabulary, including head/tail list items;
   - the absence policy;
   - the field's note;
   - the corporate subclass description;
   - the CUAD categories and families and the MAUD consideration mapping where they apply.

   It grades five named checks (`spec_conforms`, `right_field`, `evidence_supports`,
   `exact_and_complete`, `absence_justified`) and returns `accept` or `reject` with the
   deciding quote. The answer is constrained to a JSON schema (structured outputs).
3. **Verdict enforced in code.** `final_verdict` accepts only when every applicable check
   passes, the reply finished normally, and the reviewer model itself served it. Each of
   these is a rejection:
   - a refusal;
   - a truncated reply;
   - a missing review;
   - an `n_a` where the status does not allow it;
   - a reply served by a refusal fallback (`fallbacks: "default"` is on, but a fallback
     model is uncalibrated).

What the reviewer may never do:

- **Write, fix or suggest a label.** A wrong value is rejected and goes back to the
  human queue.
- **Judge a candidate by contrast with a rival.** Two candidates for the same field (an
  `adjudicate` row) go in separate requests, so each is judged on its own.
- **Sign anything off.** Promotion into ground truth still needs a person's verdict, saved
  under that person's own initials through the existing `fields.csv` / review-portal flow.
  `strict_review.csv` tells that person which candidates survived and why the others did
  not.

## Calibration gate

The reviewer may not review campaign proposals until `calibrate` passes. `review` refuses
to run without a passing `calibration.json` whose prompt sha matches today's reviewer. The
sha covers the charter, the type and absence rules, the schema, the model, the effort and
`fields.yaml`, so any change means a new calibration.

The calibration set is built from the release itself (v9.3.1 at the time of writing):

- **Gold labels**, each with its evidence located in the text:
  - insurance claims: claim and policy numbers, insurer, insured party, loss and filing
    dates, claimed amount;
  - correspondence: `intent`;
  - corporate records: `entity_name`.
- **Seeded errors.** Each one passes the deterministic precheck, so only the reviewer can
  catch it:
  - a value moved over from another field of the same type;
  - another date or amount printed in the same document;
  - a truncated name;
  - a different vocabulary label.

| Bar | Value |
|---|---|
| Seeded errors rejected | ≥ 95 % |
| Gold labels accepted | ≥ 80 % (some gold is itself imperfect) |
| Minimum seeded errors / gold labels | 40 / 40 |

`calibration.json` lists every missed seed and every rejected gold label. Read the rejected
gold first: they may be gold errors worth a v10 correction rather than reviewer mistakes.

Calibrating on the v9.3.1 snapshot, 20 documents per class (`--plan-only`):

| | |
|---|---|
| Requests / documents / proposals | 140 / 60 / 399 |
| Typical cost | about **$9.80** |
| Worst case (every reply at `max_tokens`, nothing cached) | $115 |

Each request reserves its worst case before it is sent, so a run never passes its cap. A
cap of about $15 covers a calibration.

## Key and spend

- **Key.** The user's own Anthropic key: `GYM_ANTHROPIC_API_KEY`, else `ANTHROPIC_API_KEY`.
  Requests go to `https://api.anthropic.com` through the official `anthropic` SDK (the new
  `review-llm` extra). A Claude Code session's `ANTHROPIC_BASE_URL` is ignored on purpose.
  The key reaches only a new cloud session: an environment variable added to the
  environment is not visible inside a session that was already running.
- **Run flags.** As on every paid labeling command, a run needs `--initials` (2–6 capital
  letters), `--cap-usd` and a wall-clock limit (`spend.require_run_flags`).
- **Records.** Every verdict and call is journaled with the initials, the prompt sha and
  the cost (`verdicts.jsonl`, `calls.jsonl`). A re-run resumes and never pays for a
  proposal twice.

## Commands

```bash
# what a reviewer is told about one field (free)
PYTHONPATH=src .venv/bin/python -m mailroom_eda.labeling.strict_review spec --class correspondence --field sender

# calibrate (plan first, then the paid run)
PYTHONPATH=src .venv/bin/python -m mailroom_eda.labeling.strict_review calibrate \
  --stage data/v9_3_1/base --out docs/reports/audits/v10_strict_review/calibration --plan-only
PYTHONPATH=src .venv/bin/python -m mailroom_eda.labeling.strict_review calibrate \
  --stage data/v9_3_1/base --out docs/reports/audits/v10_strict_review/calibration \
  --initials XX --cap-usd 15

# review a chunk's proposals (refused until the calibration passes)
PYTHONPATH=src .venv/bin/python -m mailroom_eda.labeling.strict_review review \
  --stage data/v9_3_1/base --fields-csv docs/reports/audits/v10_labels/<chunk>/fields.csv \
  --calibration docs/reports/audits/v10_strict_review/calibration/calibration.json \
  --out docs/reports/audits/v10_labels/<chunk>/strict_review --initials XX --cap-usd 10
```

## Next steps

1. In a new session, where the key is visible: run `calibrate --plan-only`, then the paid
   calibration with the maintainer's initials and a cap. Read the rejected gold and the
   missed seeds.
2. If the gate passes, review the finished chunks' `fields.csv` proposals.
3. Wire `strict_verdict` into the review portal, so "Accept verified in batch" can only
   take candidates that passed strict review. That is a follow-up change and is not in
   this PR.
4. Extend the calibration set to the campaign's own fields (contract and merger entities,
   correspondence sender and recipient) once the first reviewed chunk's human verdicts
   exist as gold.

## First calibration: 2026-12-17, JJB, $15 cap, v9.3.1

Output: `docs/reports/audits/v10_strict_review/calibration/` (`calibration.json`,
`verdicts.jsonl`, `calls.jsonl`, `strict_review.csv`).

**Run.** 140 requests. Spent **$3.55**. Every reply ended normally, and every reply was
served by `claude-opus-5-5`, with no fallback.

**Seeded errors.** Caught 221 of 221 (100 %), across every kind.

**Gold.** Accepted 128 of 178 (71.9 %), below the 80 % bar, so **the gate did not pass**.
`review` stays refused.

The 50 rejected gold labels are not the reviewer being too strict. They fall into two groups.

**The calibration's own construction**, to be fixed before the next run:

- `intent` (9): the evidence quote given was the first 300 characters of the message, its
  headers. The reviewer correctly said the quote does not support the label.
- `claimed_amount` (10): the gold value is stored normalized (`6650.0`). The money rule
  asks for the amount as printed (`$6,650.00`).

**Gold that misses the v10 specification.** These are candidates for the v10 corrections
list, each to be confirmed by a person:

- `date_filed` (13): the value is the service or discharge date. These CMS documents print
  no filing date.
- `claimed_amount` (9): the value is the amount Medicare paid, not the amount claimed.
- `insurer` (3): "CMS Medicare" where the document prints "CMS Medicare Part D" (2), and a
  product name given as the insurer (1).
- `entity_name` (5): case or punctuation that differs from the printed name (3), a
  successor company given instead of the defined party (1), and one name picked from a list
  of about 65 registrants (1).
- `intent` (1): a status reply labeled `meeting_invite`.

The bar stays where it is. A gold label counts against the reviewer only once a person
has confirmed it is correct.
