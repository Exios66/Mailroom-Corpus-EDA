# v10 class corrections

`v10_class_corrections.csv` lists documents whose **class** label is wrong, with one row per
label field the correction changes. The user accepted both entries on 2026-12-02 after reading
the evidence below. `decided_by` is blank: the user writes their own initials there.
An agent never fills it.

Nothing applies this list yet. `gold-corrections.csv` (in the gitignored labels root) corrects
only registered `gt_fields` values, and its ingest refuses a field such as `expected`.
Before the v10 build can use this list, it needs a class-override path:

- change `expected`, `expected_subclass` and `expected_specialist`, plus the new class's
  required fields (an `intent` for correspondence);
- give the row the new class's `gt_presence` keys, and drop its CUAD `cuad_clause_labels`;
- record `override:class_correction:<initials>` provenance;
- have a conformance gate accept exactly these changes and refuse a `gold_was` that no longer
  matches the row.

## How they were found

A four-model classification run disagreed with the gold label on these two documents only. Both
labels are CUAD `source_native`: the class comes from the category of the filing the text was
cut from, not from what the text is. A scan of all 600 contract rows found no other contract
that opens as a press release or as a short certificate.

| document_id | split | was | now | evidence |
|---|---|---|---|---|
| DOC-de4b2c50ee34d69c | train | contract / Outsourcing | correspondence / press_release (intent `press_communication`) | an EX-99 press release (1,952 chars): "United National Bancorp Enters Into Outsourcing Agreement with the BISYS Group, Inc. Bridgewater, NJ -- February 18, 1999 … announced today", CEO quotes, media and investor contacts. All four models said correspondence. |
| DOC-16075386cdd1bfd0 | train | contract / Agency Agreements | corporate_record / officer_certificate | "EXHIBIT I TO SCHEDULE A … AGENTS' CERTIFICATE" (3,886 chars): an unsigned form certifying broker-dealer and Regulation D compliance under an agency agreement; blank signature lines, party "[ ]". Three of four models said corporate_record. The subclass is the closest fit (the agents sign it, not an officer); confirm it or use `other`. |
