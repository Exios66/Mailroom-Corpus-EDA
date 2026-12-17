"""Central configuration for the Mailroom Corpus EDA."""
from __future__ import annotations

import hashlib
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt

# Canonical dataset (v9 of the mailroom corpus family; standalone successor
# of the frozen v8 `mailroom-corpus` baseline). Pinned tip sha for
# reproducible pulls; see docs for the v8/v9 lineage. (hub#57: re-pinned
# 2026-09-14 to the live tip 46a4d3c2 — the prior a7067844 pin was stale.
# Re-pinned again 2026-09-26 to ed7576b6 — the v9.1 quality revision,
# mailroom-issues#196 Phase B: weak-indirect-signal removal, row-level GT
# presence codes, context-window bands. Zero identity/content drift; row
# set unchanged. See mailroom_eda.v9_1_revision.
# Re-pinned 2026-10-01 to the Hub tag v9.1 (bc9eab28), the docs commit that
# sits on ed7576b6. Same 3,302 rows; bc9eab28 is the current tag.
# Re-pinned 2026-10-06 to the Hub tag v9.2 (670e8bc6), the docs/card commit
# that sits on the v9.2 data commit d49f60a4 (plan
# docs/plans/v9.2-relations-provenance-revision.md, mailroom_eda.v9_2_revision):
# six-regime annotation provenance, relation producer + gt_fields mirror SSOT,
# build-internal `_published` removal, GT-registry single-sourcing. Zero
# row-set/identity/content drift from v9.1; row set unchanged (3,302).)
# Re-pinned 2026-11-07 UTC to the Hub tag v9.3 (ccd040f6), the docs/card commit on the
# v9.3 data commit 7fd99b40: the corporate presence layer (6889230c) plus the merger
# routing amendment (mailroom_eda.v9_3_merger_routing). Row set unchanged (3,302).
# Re-pinned 2026-12-17 UTC to the Hub tag v9.3.1 (bac8d66d, data and tag on one commit): the
# 1,000 correspondence doc_texts get their Enron mail header back (mailroom_eda.
# correspondence_headers). Rows, ids and labels unchanged. Hub main carries later docs-only
# commits (cc7e1c02, c4528016: card, CHANGELOG, manifest sha refresh); the tag is not moved.
REPO_ID = "Lucius-Morningstar/mailroom-dataset"
REPO_TAG = "v9.3.1"
REPO_REVISION = "bac8d66d650863218d70a243530835558054ca1f"
REPO_DATA_REVISION = "bac8d66d650863218d70a243530835558054ca1f"
REPO_URL = f"https://huggingface.co/datasets/{REPO_ID}"
HF_USERNAME = "Lucius-Morningstar"

# Frozen v8 baseline of the corpus family — the lineage parent of
# `mailroom-dataset` (2,000 rows, pinned at eafe1ab4). Legacy v8 tooling
# (build_v8, reconcile_gt_v8, the v7-era docclass_uploader) targets THIS repo,
# never REPO_ID.
V8_REPO_ID = "Lucius-Morningstar/mailroom-corpus"

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
DATA_DIR = ROOT / "data"
PARQUET_DIR = DATA_DIR / "parquet"
FIG_DIR = ROOT / "reports" / "figures"
TABLE_DIR = ROOT / "reports" / "tables"
REPORT_DIR = ROOT / "reports"
INTERACTIVE_FIG_DIR = ROOT / "reports" / "figures_interactive"

MANIFEST_PATH = DATA_DIR / "manifest.txt"
# v9 ships the hardened ground-truth sidecar instead of the legacy merged
# JSONL; P1 jsonl-parity audits against this file (doc_text + metadata +
# labels, 3,302 rows).
JSONL_PATH = DATA_DIR / "ground_truth_hardened.jsonl"
HF_EXPORT_DIR = DATA_DIR / "hf_export"

DOC_TYPES = ["contract", "merger_agreement", "corporate_record", "correspondence", "insurance_claim"]
TYPE_COLORS = {
    "contract": "#4C72B0",
    "merger_agreement": "#DD8452",
    "corporate_record": "#55A868",
    "correspondence": "#C44E52",
    "insurance_claim": "#8172B3",
}

TOKEN_BUDGETS = [4_096, 8_192, 16_384, 32_768, 65_536, 131_072, 200_000]
CHARS_PER_TOKEN = 4  # heuristic; tiktoken o200k used for accurate estimates

RANDOM_STATE = 42


def split_rule(filename: str, encoding: str = "utf-8") -> str:
    """Family split rule: md5(filename) % 10 == 0 -> test else train."""
    h = hashlib.md5(filename.encode(encoding)).hexdigest()
    return "test" if int(h, 16) % 10 == 0 else "train"


def setup_matplotlib() -> None:
    mpl.use("Agg")
    plt.rcParams.update(
        {
            "figure.dpi": 150,
            "savefig.dpi": 150,
            "savefig.bbox": "tight",
            "axes.grid": True,
            "grid.alpha": 0.3,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "font.size": 10,
            "axes.titlesize": 11,
            "figure.facecolor": "white",
        }
    )


def ensure_dirs() -> None:
    for d in (DATA_DIR, FIG_DIR, TABLE_DIR, REPORT_DIR, INTERACTIVE_FIG_DIR):
        d.mkdir(parents=True, exist_ok=True)


# CUAD clause types (41 clauses from CUAD v1)
CUAD_CLAUSES = [
    "Document Name", "Parties", "Agreement Date", "Effective Date", "Expiration Date",
    "Governing Law", "Anti-Assignment", "Audit Rights", "Cap On Liability", "Change Of Control",
    "Competitive Restriction Exception", "Covenant Not To Sue", "Exclusivity",
    "Insurance", "Ip Ownership Assignment", "Irrevocable Or Perpetual License", "Joint Ip Ownership",
    "License Grant", "Liquidated Damages", "Minimum Commitment", "Most Favored Nation",
    "Non-Compete", "Non-Disparagement", "Non-Transferable License", "Notice Period To Terminate Renewal",
    "No-Solicit Of Customers", "No-Solicit Of Employees", "Post-Termination Services",
    "Price Restrictions", "Renewal Term", "Revenue/Profit Sharing", "Rofr/Rofo/Rofn",
    "Source Code Escrow", "Termination For Convenience", "Third Party Beneficiary",
    "Uncapped Liability", "Unlimited/All-You-Can-Eat-License", "Volume Restriction",
    "Warranty Duration", "Affiliate License-Licensee", "Affiliate License-Licensor",
]

# MAUD task categories
MAUD_CATEGORIES = {
    "Conditions to Closing": [
        "Accuracy of Target R&W Closing Condition",
        "MAE Definition",
        "Tail Period & Acquisition Proposal Details",
        "Absence of Litigation Closing Condition",
        "Compliance with Covenant Closing Condition",
        "Intervening Event Definition",
    ],
    "Covenants": [
        "Ordinary course covenant",
        "Negative interim operating covenant",
        "Fiduciary exception to COR covenant",
        "Fiduciary exception:  Board determination (no-shop)",
        "Breach of Meeting Covenant",
        "Breach of No Shop",
    ],
    "No-Shop / FTR": [
        "No-Shop",
        "Agreement provides for matching rights in connection with COR",
        "Agreement provides for matching rights in connection with FTR",
        "FTR Triggers",
        "Limitations on FTR Exercise",
    ],
    "Definitions": [
        "Superior Offer Definition",
        "Knowledge Definition",
        "General Antitrust Efforts Standard",
        "Type of Consideration",
        "Specific Performance",
    ],
}
