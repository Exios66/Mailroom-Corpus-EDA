#!/usr/bin/env python3
"""Write src/mailroom_eda/revision_data/cms_carrier_rerender.jsonl (150 regenerated carrier notices).

Needs a claims-data-eda checkout whose warehouse is built (``make run`` there), and runs with
that checkout's Python (it has duckdb). Input: the v9.3.1 base fetched by
``build_v9_4_dedup_labels.py --fetch-base``. Offline and deterministic; ``--check`` compares.

    ../claims-data-eda/.venv/bin/python scripts/build/build_cms_carrier_rerender.py \\
        --claims-repo ../claims-data-eda
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "data" / "v9_3_1" / "base" / "ground_truth_hardened.jsonl"
OUT = ROOT / "src" / "mailroom_eda" / "revision_data" / "cms_carrier_rerender.jsonl"

#: Gold text that states the outcome, for the seven claims whose outcome changes:
#: ``(old, new)`` replacements in ``keywords`` and ``subject_matter``.
REWORD = {
    "carrier:887263386154906": [('"approved"', '"partial"'), ("approving a Part B", "partly approving a Part B")],
    "carrier:887533385769536": [('"approved"', '"denied"'), ("an approved Part B", "a denied Part B")],
    "carrier:887783389153463": [('"approved"', '"partial"'), ("approved claim", "partly approved claim")],
    "carrier:887893388434375": [('"approved"', '"partial"'), ("approved claim", "partly approved claim")],
    "carrier:887953389285318": [("coverage approved", "coverage partial"),
                                ("determination approved", "determination partial")],
    "carrier:887103388874951": [('"approved"', '"partial"'), ("approved claim", "partly approved claim")],
    "carrier:887533386749226": [('"approved"', '"partial"'), ("approved claim", "partly approved claim")],
}


#: The two places an old label states the payment, and the printed total and first allowed amount.
PAID_KEYWORD = re.compile(r'"(\$[\d,.]+) paid"')
PAID_SUMMARY = re.compile(r"with payment of (\$[\d,]+\.\d\d)\.$")
TOTAL = re.compile(r"Claim total paid by Medicare: (\$\S+)")
FIRST_ALLOWED = re.compile(r" 1\. HCPCS \S+ +allowed (\$\S+)")


def correct_payment(key: str, keywords: str, summary: str, text: str) -> tuple[str, str]:
    """State the printed total as the payment.

    Many old labels gave the first service line's *allowed* amount instead. Any other wrong
    amount is refused, so a new kind of error is looked at and not overwritten.
    """
    k, s = PAID_KEYWORD.search(keywords), PAID_SUMMARY.search(summary)
    if not (k and s):
        return keywords, summary
    total, allowed = TOTAL.search(text).group(1), FIRST_ALLOWED.search(text).group(1)
    if k.group(1) != s.group(1) or k.group(1) not in (total, allowed):
        raise SystemExit(f"{key}: payment {k.group(1)} / {s.group(1)}, printed total {total}, allowed {allowed}")
    return (PAID_KEYWORD.sub(lambda _: f'"{total} paid"', keywords),
            PAID_SUMMARY.sub(lambda _: f"with payment of {total}.", summary))


def build(claims_repo: Path) -> str:
    """The revision file's text."""
    sys.path.insert(0, str(claims_repo / "src"))
    import duckdb
    from claims_pipeline import dataset, render

    base = [json.loads(ln) for ln in BASE.read_text(encoding="utf-8").split("\n") if ln]
    rows = sorted((r for r in base if r["expected_subclass"] == "carrier"), key=lambda r: r["filename"])
    con = duckdb.connect(str(claims_repo / "data" / "warehouse.duckdb"), read_only=True)
    claims = {c["claim_key"]: c for c in dataset.fetch_claims(con, [r["source_document_id"] for r in rows])}
    out, reworded = [], set()
    for r in rows:
        key, old = r["source_document_id"], r["gt_fields"]
        text, truth = render.render(claims[key])
        new = {"coverage_determination": truth["coverage_determination"],
               "denial_reasons": json.dumps(truth["denial_reasons"], ensure_ascii=False),
               "damages_description": truth["damages_description"],
               "keywords": old["keywords"], "subject_matter": old["subject_matter"]}
        for a, b in REWORD.get(key, []):
            hit = [k for k in ("keywords", "subject_matter") if a in new[k]]
            if not hit:
                raise SystemExit(f"{key}: {a!r} is in neither keywords nor subject_matter")
            for k in hit:
                new[k] = new[k].replace(a, b)
            reworded.add(key)
        new["keywords"], new["subject_matter"] = correct_payment(key, new["keywords"], new["subject_matter"], text)
        if (truth["coverage_determination"] != "approved") != (key in REWORD):
            raise SystemExit(f"{key}: outcome {truth['coverage_determination']} and REWORD disagree")
        # the other gold values must still be what the renderer states
        for k in ("claim_number", "policy_number", "insurer", "insured_party", "claim_type", "date_of_loss",
                  "date_filed"):
            if str(old[k]) != str(truth[k]):
                raise SystemExit(f"{key}: {k} {old[k]!r} != source {truth[k]!r}")
        if float(old["claimed_amount"]) != float(truth["claimed_amount"]):
            raise SystemExit(f"{key}: claimed_amount {old['claimed_amount']} != source {truth['claimed_amount']}")
        out.append(json.dumps({
            "filename": r["filename"], "document_id": r["document_id"],
            "source_file": claims[key]["source_file"], "source_line": claims[key]["source_line"],
            "old_content_sha256": r["content_sha256"], "doc_text": text,
            "gt_fields": {k: v for k, v in new.items() if v != old[k]}}, ensure_ascii=False, sort_keys=True))
    if reworded != set(REWORD):
        raise SystemExit(f"never applied: {sorted(set(REWORD) - reworded)}")
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--claims-repo", type=Path, default=ROOT.parent / "claims-data-eda")
    ap.add_argument("--check", action="store_true", help="exit 1 when the committed file differs")
    args = ap.parse_args()
    text = build(args.claims_repo.resolve())
    if args.check:
        ok = OUT.exists() and OUT.read_text(encoding="utf-8") == text
        print("up to date" if ok else f"{OUT} is stale")
        return 0 if ok else 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {text.count(chr(10))} notices to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
