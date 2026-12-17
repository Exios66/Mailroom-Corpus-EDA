"""P3/P4 — label-quality, provenance and split-coverage views (figures 31-36).

The first thirty figures describe *what* the corpus contains. This module
describes *how trustworthy the labels are* — the v9.1-v9.3 quality layer that
the earlier figures never surfaced:

  31  gt_presence        field x doc_type presence codes (populated / documented
                         absence / pending / unlabeled / not applicable); applicable
                         corporate entity fields the published map omits count as
                         unlabeled, so fill is not overstated (issue #40)
  32  annotation_method  the six annotation regimes per doc_type, plus
                         annotation_confidence per regime
  33  routing flow       doc_type -> expected_specialist -> annotation_method
  34  context window     context_window_band share per doc_type
  35  watchlist          rows needing owner attention: near-empty text (#63) and
                         sentinel values coded `populated` (#62)
  36  split coverage     test share per stratum vs the 10% md5 target; strata
                         with no test rows

Every figure reads the published snapshot only (no label edits), writes a
static PNG (P3) and — for the interactive set — a new Plotly HTML (P4) that
loads plotly.js from the CDN instead of embedding 4 MB per file. The data
behind each figure is also written to reports/tables/ so the site can show it.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from .config import DOC_TYPES, FIG_DIR, INTERACTIVE_FIG_DIR, TABLE_DIR, TYPE_COLORS
from .download import load_default, load_ground_truth
from .gt_presence import CORPORATE_SUBCLASS_ENTITY_KEYS, UNLABELED, core_applicable_for_subclass
from .integrity import _align_configs

PRESENCE_ORDER = ["populated", "schema_documented_absence", "pending_annotation", UNLABELED, "not_applicable"]
PRESENCE_COLORS = {
    "populated": "#2E9E6B",
    "schema_documented_absence": "#E0A030",
    "pending_annotation": "#D1495B",
    UNLABELED: "#8E3B8E",
    "not_applicable": "#C9CDD6",
}
METHOD_ORDER = ["source_native", "verified_join", "human_annotated", "llm_zero_shot", "heuristic", "synthetic"]
METHOD_COLORS = {
    "source_native": "#3B6FB6",
    "verified_join": "#2E9E6B",
    "human_annotated": "#7A4FB5",
    "llm_zero_shot": "#D1495B",
    "heuristic": "#E0A030",
    "synthetic": "#8C929E",
}
BAND_ORDER = ["<=4k", "<=16k", "<=32k", ">32k"]
BAND_COLORS = {"<=4k": "#2E9E6B", "<=16k": "#3B6FB6", "<=32k": "#E0A030", ">32k": "#D1495B"}

NEAR_EMPTY_CHARS = 200
TEST_SHARE_TARGET = 0.10
SENTINELS = frozenset({"n/a", "na", "none", "null", "unknown", "nan", "-", "tbd"})


# ---------------------------------------------------------------------------
# Frames (pure — unit-tested without the snapshot)
# ---------------------------------------------------------------------------
def unlabeled_applicable_keys(doc_type: str, subclass: object, codes: dict) -> list[str]:
    """Applicable corporate entity fields the published map omits.

    Under the v9.3 dojo regime an applicable-but-blank entity field is UNLABELED
    and is dropped from ``gt_presence`` (absent key = not labeled, see
    ``gt_presence.row_gt_presence``). Counting only the published keys would
    hide those cells and overstate fill, so they are surfaced as ``unlabeled``:
    the subclass's applicable core keys plus its own extension keys.
    """
    if doc_type != "corporate_record":
        return []
    applicable = set(core_applicable_for_subclass(subclass)) | set(CORPORATE_SUBCLASS_ENTITY_KEYS.get(subclass, ()))
    return sorted(applicable - set(codes))


def presence_frame(gt: pd.DataFrame) -> pd.DataFrame:
    """Long frame: one row per (doc_type, field, code) with counts and share.

    Codes are the published ``gt_presence`` values plus ``unlabeled`` for
    applicable corporate entity fields the published map omits.
    """
    rows = []
    subclasses = gt["expected_subclass"] if "expected_subclass" in gt else [None] * len(gt)
    for doc_type, subclass, raw in zip(gt["expected"], subclasses, gt["gt_presence"]):
        codes = raw if isinstance(raw, dict) else json.loads(raw) if isinstance(raw, str) and raw else {}
        for field, code in codes.items():
            rows.append((doc_type, field, code))
        for field in unlabeled_applicable_keys(doc_type, subclass, codes):
            rows.append((doc_type, field, UNLABELED))
    long = pd.DataFrame(rows, columns=["doc_type", "field", "code"])
    if long.empty:
        return pd.DataFrame(columns=["doc_type", "field", "code", "n", "share"])
    out = long.value_counts().rename("n").reset_index()
    out["share"] = out["n"] / out.groupby(["doc_type", "field"])["n"].transform("sum")
    return out.sort_values(["doc_type", "field", "code"]).reset_index(drop=True)


def applicable_fill(presence: pd.DataFrame) -> pd.DataFrame:
    """field x doc_type: share of *applicable* rows that are populated (NaN = n/a)."""
    app = presence[presence["code"] != "not_applicable"]
    tot = app.groupby(["field", "doc_type"])["n"].sum()
    pop = app[app["code"] == "populated"].groupby(["field", "doc_type"])["n"].sum()
    fill = (pop.reindex(tot.index).fillna(0) / tot).unstack("doc_type")
    return fill.reindex(columns=[d for d in DOC_TYPES if d in fill.columns])


def provenance_frame(gt: pd.DataFrame) -> pd.DataFrame:
    """doc_type x annotation_method counts in the canonical regime order."""
    ct = pd.crosstab(gt["expected"], gt["annotation_method"].astype(str))
    cols = [m for m in METHOD_ORDER if m in ct.columns] + [m for m in ct.columns if m not in METHOD_ORDER]
    return ct.reindex(index=[d for d in DOC_TYPES if d in ct.index], columns=cols, fill_value=0)


def band_frame(gt: pd.DataFrame) -> pd.DataFrame:
    """doc_type x context_window_band row share."""
    ct = pd.crosstab(gt["expected"], gt["context_window_band"].astype(str), normalize="index")
    return ct.reindex(index=[d for d in DOC_TYPES if d in ct.index],
                      columns=[b for b in BAND_ORDER if b in ct.columns], fill_value=0)


def split_coverage_frame(gt: pd.DataFrame) -> pd.DataFrame:
    """One row per stratum: train / test counts, test share and gap flag."""
    g = gt.groupby(["expected", "expected_subclass"])["split"]
    out = pd.DataFrame({
        "n": g.size(),
        "test": g.apply(lambda s: int((s == "test").sum())),
    }).reset_index().rename(columns={"expected": "doc_type", "expected_subclass": "subclass"})
    out["train"] = out["n"] - out["test"]
    out["test_share"] = out["test"] / out["n"]
    out["no_test_rows"] = out["test"] == 0
    return out.sort_values(["doc_type", "n"], ascending=[True, False]).reset_index(drop=True)


def _is_sentinel(v: object) -> bool:
    return isinstance(v, str) and v.strip().lower() in SENTINELS


def watchlist_frame(blind: pd.DataFrame, gt: pd.DataFrame) -> pd.DataFrame:
    """Rows needing owner attention. Read-only — never edits labels.

    - ``near_empty_text``: doc_text under NEAR_EMPTY_CHARS characters (issue #63)
    - ``sentinel_coded_populated``: a GT field holds a placeholder such as
      ``N/A`` while gt_presence codes it ``populated`` (issue #62)
    """
    blind, gt = _align_configs(blind, gt)
    chars = blind["doc_text"].fillna("").str.len().to_numpy()
    rows = []
    for i, r in enumerate(gt.itertuples(index=False)):
        base = {"document_id": r.document_id, "doc_type": r.expected,
                "subclass": r.expected_subclass, "split": r.split, "chars": int(chars[i])}
        if chars[i] < NEAR_EMPTY_CHARS:
            rows.append({**base, "issue": "near_empty_text", "field": "doc_text",
                         "detail": f"{chars[i]} chars (< {NEAR_EMPTY_CHARS})", "ref": "#63"})
        raw = r.gt_presence
        codes = json.loads(raw) if isinstance(raw, str) and raw else (raw if isinstance(raw, dict) else {})
        for field, code in codes.items():
            if code == "populated" and field in gt.columns and _is_sentinel(getattr(r, field, None)):
                rows.append({**base, "issue": "sentinel_coded_populated", "field": field,
                             "detail": f"value {getattr(r, field)!r} coded populated", "ref": "#62"})
    cols = ["issue", "ref", "document_id", "doc_type", "subclass", "split", "chars", "field", "detail"]
    return pd.DataFrame(rows, columns=cols).sort_values(["issue", "doc_type", "chars"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Static figures (P3)
# ---------------------------------------------------------------------------
def fig_gt_presence(presence: pd.DataFrame) -> None:
    """31 — applicable-field fill heatmap + presence-code mix per doc_type."""
    import matplotlib.pyplot as plt

    fill = applicable_fill(presence)
    mix = presence.groupby(["doc_type", "code"])["n"].sum().unstack("code", fill_value=0)
    mix = mix.reindex(index=[d for d in DOC_TYPES if d in mix.index],
                      columns=[c for c in PRESENCE_ORDER if c in mix.columns], fill_value=0)
    mix = mix.div(mix.sum(axis=1), axis=0)

    fig, (ax0, ax1) = plt.subplots(1, 2, figsize=(14, max(7.5, 0.24 * len(fill) + 1.5)), gridspec_kw={"width_ratios": [1.25, 1]})
    data = fill.to_numpy(dtype=float)
    im = ax0.imshow(np.ma.masked_invalid(data), cmap="RdYlGn", vmin=0, vmax=1, aspect="auto")
    ax0.set_xticks(range(fill.shape[1]), [c.replace("_", "\n") for c in fill.columns], fontsize=8)
    ax0.set_yticks(range(fill.shape[0]), fill.index, fontsize=8)
    for (i, j), v in np.ndenumerate(data):
        if not np.isnan(v):
            ax0.text(j, i, f"{v:.0%}", ha="center", va="center", fontsize=6.5,
                     color="white" if v < 0.35 or v > 0.85 else "black")
    ax0.set_title("Populated share of applicable rows (blank = not applicable)")
    ax0.grid(False)
    fig.colorbar(im, ax=ax0, fraction=0.035, pad=0.02)

    left = np.zeros(len(mix))
    for code in mix.columns:
        ax1.barh(mix.index, mix[code], left=left, color=PRESENCE_COLORS[code], label=code.replace("_", " "))
        left += mix[code].to_numpy()
    ax1.set_xlim(0, 1)
    ax1.xaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f"{x:.0%}"))
    ax1.set_title("Presence-code mix across all label fields")
    ax1.legend(fontsize=8, loc="lower center", bbox_to_anchor=(0.5, -0.22), ncol=2, frameon=False)
    ax1.invert_yaxis()
    fig.suptitle("31 · Ground-truth presence (gt_presence)", fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "31_gt_presence.png")
    plt.close(fig)


def fig_annotation_provenance(gt: pd.DataFrame) -> None:
    """32 — annotation regime per doc_type + confidence per regime."""
    import matplotlib.pyplot as plt

    prov = provenance_frame(gt)
    conf = pd.to_numeric(gt["annotation_confidence"], errors="coerce")
    fig, (ax0, ax1) = plt.subplots(1, 2, figsize=(14, 5.5))
    left = np.zeros(len(prov))
    for m in prov.columns:
        ax0.barh(prov.index, prov[m], left=left, color=METHOD_COLORS.get(m, "#999"), label=m)
        left += prov[m].to_numpy()
    for i, total in enumerate(left):
        ax0.text(total + 15, i, f"{int(total):,}", va="center", fontsize=8)
    ax0.invert_yaxis()
    ax0.set_xlabel("documents")
    ax0.set_title("Annotation regime per document class")
    ax0.legend(fontsize=8, frameon=False)

    methods = [m for m in prov.columns if conf[gt["annotation_method"] == m].notna().any()]
    data = [conf[gt["annotation_method"] == m].dropna().to_numpy() for m in methods]
    bp = ax1.boxplot(data, orientation="horizontal", patch_artist=True, widths=0.6)
    for patch, m in zip(bp["boxes"], methods):
        patch.set_facecolor(METHOD_COLORS.get(m, "#999"))
        patch.set_alpha(0.75)
    ax1.set_yticks(range(1, len(methods) + 1), methods)
    ax1.set_xlabel("annotation_confidence")
    ax1.set_title("Confidence by regime")
    fig.suptitle("32 · Annotation provenance (§20 regimes)", fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "32_annotation_provenance.png")
    plt.close(fig)


def fig_routing(gt: pd.DataFrame) -> None:
    """33 — class -> specialist routing with the annotation regime behind it."""
    import matplotlib.pyplot as plt

    ct = pd.crosstab([gt["expected"], gt["expected_specialist"]], gt["annotation_method"])
    ct = ct.reindex(columns=[m for m in METHOD_ORDER if m in ct.columns], fill_value=0)
    order = [(d, s) for d in DOC_TYPES for (dd, s) in ct.index if dd == d]
    ct = ct.reindex(order)
    labels = [f"{d}  →  {s}" for d, s in ct.index]
    fig, ax = plt.subplots(figsize=(12, 4.2))
    left = np.zeros(len(ct))
    for m in ct.columns:
        ax.barh(labels, ct[m], left=left, color=METHOD_COLORS[m], label=m)
        left += ct[m].to_numpy()
    ax.invert_yaxis()
    ax.set_xlabel("documents")
    ax.legend(fontsize=8, ncol=3, frameon=False, loc="lower right")
    ax.set_title("33 · Routing: class → expected_specialist, coloured by annotation regime", fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "33_routing_provenance.png")
    plt.close(fig)


def fig_context_window(gt: pd.DataFrame) -> None:
    """34 — context_window_band share per doc_type."""
    import matplotlib.pyplot as plt

    bands = band_frame(gt)
    counts = gt["expected"].value_counts()
    fig, ax = plt.subplots(figsize=(11, 4.2))
    left = np.zeros(len(bands))
    for b in bands.columns:
        vals = bands[b].to_numpy()
        ax.barh(bands.index, vals, left=left, color=BAND_COLORS[b], label=b)
        for i, v in enumerate(vals):
            if v >= 0.06:
                ax.text(left[i] + v / 2, i, f"{v:.0%}", ha="center", va="center", fontsize=8, color="white")
        left += vals
    ax.set_yticks(range(len(bands)), [f"{d} (n={counts[d]:,})" for d in bands.index])
    ax.invert_yaxis()
    ax.set_xlim(0, 1)
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f"{x:.0%}"))
    ax.legend(title="tokens", fontsize=8, ncol=4, frameon=False, loc="lower center", bbox_to_anchor=(0.5, -0.32))
    ax.set_title("34 · Context-window band per class (gt_fields.context_window_band)", fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "34_context_window_bands.png")
    plt.close(fig)


def fig_watchlist(watch: pd.DataFrame, blind: pd.DataFrame, gt: pd.DataFrame) -> None:
    """35 — data-quality watchlist: near-empty rows by subclass + text-length strip."""
    import matplotlib.pyplot as plt

    blind, gt = _align_configs(blind, gt)
    corr = gt["expected"] == "correspondence"
    chars = blind.loc[corr.to_numpy(), "doc_text"].fillna("").str.len()
    near = watch[watch["issue"] == "near_empty_text"]
    sent = watch[watch["issue"] == "sentinel_coded_populated"]

    fig, (ax0, ax1) = plt.subplots(1, 2, figsize=(14, 5))
    by_sub = near.groupby(["doc_type", "subclass"]).size().sort_values()
    ax0.barh([f"{d}/{s}" for d, s in by_sub.index], by_sub.to_numpy(), color="#D1495B")
    for i, v in enumerate(by_sub.to_numpy()):
        ax0.text(v + 0.5, i, str(v), va="center", fontsize=8)
    ax0.set_xlabel(f"rows with < {NEAR_EMPTY_CHARS} chars of doc_text")
    ax0.set_title(f"Near-empty documents: {len(near)} rows (issue #63)")

    ax1.hist(np.log10(chars.clip(lower=1)), bins=50, color=TYPE_COLORS["correspondence"], alpha=0.8)
    ax1.axvline(np.log10(NEAR_EMPTY_CHARS), color="black", ls="--", lw=1)
    ax1.text(np.log10(NEAR_EMPTY_CHARS), ax1.get_ylim()[1] * 0.92, f"  {NEAR_EMPTY_CHARS} chars", fontsize=8)
    ax1.set_xlabel("log10(characters) — correspondence")
    ax1.set_ylabel("rows")
    ax1.set_title(f"Correspondence length; {len(sent)} sentinel values coded populated (#62)")
    fig.suptitle("35 · Data-quality watchlist (read-only; owner decisions pending)", fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "35_quality_watchlist.png")
    plt.close(fig)


def fig_split_coverage(cov: pd.DataFrame) -> None:
    """36 — test share per stratum vs the 10% target."""
    import matplotlib.pyplot as plt

    cov = cov.sort_values(["doc_type", "n"], ascending=[True, True]).reset_index(drop=True)
    fig, ax = plt.subplots(figsize=(11, max(6, 0.2 * len(cov))))
    colors = [TYPE_COLORS.get(d, "#999") for d in cov["doc_type"]]
    ax.barh(range(len(cov)), cov["test_share"], color=colors, alpha=0.85)
    for i, r in cov.iterrows():
        mark = "  ✕ no test rows" if r["no_test_rows"] else ""
        ax.text(r["test_share"] + 0.005, i, f"{int(r['test'])}/{int(r['n'])}{mark}", va="center", fontsize=6.5,
                color="#D1495B" if r["no_test_rows"] else "#333")
    ax.axvline(TEST_SHARE_TARGET, color="black", ls="--", lw=1, label="10% target (md5 rule)")
    ax.set_yticks(range(len(cov)), [f"{d[:12]}/{s}" for d, s in zip(cov["doc_type"], cov["subclass"])], fontsize=6.5)
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f"{x:.0%}"))
    ax.set_xlabel("test share of stratum")
    ax.legend(fontsize=8, loc="lower right")
    n_gap = int(cov["no_test_rows"].sum())
    ax.set_title(f"36 · Split coverage per stratum — {n_gap} of {len(cov)} strata have no test rows",
                 fontweight="bold")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "36_split_coverage.png")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Interactive figures (P4) — new files, plotly.js from the CDN
# ---------------------------------------------------------------------------
def _save_html(fig, name: str) -> str:
    path = INTERACTIVE_FIG_DIR / f"{name}.html"
    # Fill whatever frame embeds the chart (site card, or a full browser tab).
    fig.update_layout(template="plotly_white", margin={"l": 40, "r": 20, "t": 60, "b": 40}, height=None, autosize=True)
    # Fixed div id keeps re-renders byte-stable (unlike figures 04-30, see HUB-008).
    fig.write_html(str(path), include_plotlyjs="cdn", full_html=True, div_id=name,
                   default_width="100%", default_height="100vh", config={"responsive": True})
    page = path.read_text(encoding="utf-8")
    path.write_text(page.replace("<head>", "<head><style>html,body{margin:0;overflow:hidden}</style>", 1),
                    encoding="utf-8")
    return str(path)


def html_gt_presence(presence: pd.DataFrame) -> str:
    import plotly.graph_objects as go

    fill = applicable_fill(presence)
    detail = presence.pivot_table(index=["field", "doc_type"], columns="code", values="n", fill_value=0)
    hover = []
    for f in fill.index:
        row = []
        for d in fill.columns:
            if (f, d) in detail.index:
                c = detail.loc[(f, d)]
                row.append("<br>".join(f"{k.replace('_', ' ')}: {int(c.get(k, 0)):,}" for k in PRESENCE_ORDER))
            else:
                row.append("")
        hover.append(row)
    fig = go.Figure(go.Heatmap(
        z=fill.to_numpy(dtype=float), x=list(fill.columns), y=list(fill.index), colorscale="RdYlGn",
        zmin=0, zmax=1, customdata=hover, texttemplate="%{z:.0%}",
        hovertemplate="<b>%{y}</b> · %{x}<br>populated (applicable): %{z:.1%}<br>%{customdata}<extra></extra>",
        colorbar={"title": "filled", "tickformat": ".0%"}))
    fig.update_layout(title="31 · Ground-truth presence — populated share of applicable rows",
                      yaxis={"autorange": "reversed"})
    return _save_html(fig, "31_gt_presence")


def html_annotation_provenance(gt: pd.DataFrame) -> str:
    import plotly.graph_objects as go

    prov = provenance_frame(gt)
    fig = go.Figure()
    for m in prov.columns:
        fig.add_bar(y=prov.index, x=prov[m], name=m, orientation="h", marker_color=METHOD_COLORS.get(m),
                    hovertemplate=f"<b>%{{y}}</b><br>{m}: %{{x:,}} docs<extra></extra>")
    fig.update_layout(barmode="stack", title="32 · Annotation regime per document class",
                      xaxis_title="documents", yaxis={"autorange": "reversed"})
    return _save_html(fig, "32_annotation_provenance")


def html_routing_sankey(gt: pd.DataFrame) -> str:
    import plotly.graph_objects as go

    types = [d for d in DOC_TYPES if d in set(gt["expected"])]
    specs = sorted(gt["expected_specialist"].astype(str).unique())
    methods = [m for m in METHOD_ORDER if m in set(gt["annotation_method"])]
    nodes = types + specs + methods
    idx = {n: i for i, n in enumerate(nodes)}
    links = [(idx[d], idx[s], int(n), TYPE_COLORS.get(d, "#999") + "88")
             for (d, s), n in gt.groupby(["expected", "expected_specialist"]).size().items()]
    links += [(idx[s], idx[m], int(n), METHOD_COLORS.get(m, "#999") + "88")
              for (s, m), n in gt.groupby(["expected_specialist", "annotation_method"]).size().items()]
    src, dst, val, col = (list(c) for c in zip(*links))
    node_col = [TYPE_COLORS.get(n) or METHOD_COLORS.get(n) or "#555" for n in nodes]
    fig = go.Figure(go.Sankey(
        node={"label": [n.replace("_specialist", " ▸") for n in nodes], "customdata": nodes, "color": node_col,
                  "pad": 14, "thickness": 16, "hovertemplate": "%{customdata}: %{value:,}<extra></extra>"},
        link={"source": src, "target": dst, "value": val, "color": col,
                  "hovertemplate": "%{source.customdata} → %{target.customdata}: %{value:,}<extra></extra>"}))
    fig.update_layout(title="33 · Class → specialist → annotation regime")
    return _save_html(fig, "33_routing_sankey")


def html_context_window(gt: pd.DataFrame) -> str:
    import plotly.graph_objects as go

    ct = pd.crosstab(gt["expected"], gt["context_window_band"].astype(str))
    ct = ct.reindex(index=[d for d in DOC_TYPES if d in ct.index],
                    columns=[b for b in BAND_ORDER if b in ct.columns], fill_value=0)
    share = ct.div(ct.sum(axis=1), axis=0)
    fig = go.Figure()
    for b in share.columns:
        fig.add_bar(y=share.index, x=share[b], name=b, orientation="h", marker_color=BAND_COLORS[b],
                    customdata=ct[b], texttemplate="%{x:.0%}",
                    hovertemplate=f"<b>%{{y}}</b><br>{b}: %{{customdata:,}} docs (%{{x:.1%}})<extra></extra>")
    fig.update_layout(barmode="stack", title="34 · Context-window band per class",
                      xaxis={"tickformat": ".0%"}, yaxis={"autorange": "reversed"})
    return _save_html(fig, "34_context_window_bands")


def html_split_coverage(cov: pd.DataFrame) -> str:
    import plotly.express as px

    df = cov.assign(stratum=cov["doc_type"] + " / " + cov["subclass"])
    fig = px.scatter(df, x="n", y="test_share", color="doc_type", color_discrete_map=TYPE_COLORS,
                     hover_name="stratum", hover_data={"train": True, "test": True, "n": True,
                                                       "test_share": ":.1%", "doc_type": False},
                     symbol="no_test_rows", symbol_map={True: "x", False: "circle"}, log_x=True)
    fig.add_hline(y=TEST_SHARE_TARGET, line_dash="dash", annotation_text="10% target")
    fig.update_traces(marker={"size": 11, "opacity": 0.85})
    fig.update_layout(title="36 · Test share per stratum vs size (✕ = no test rows)",
                      xaxis_title="stratum size (log)", yaxis={"title": "test share", "tickformat": ".0%"})
    return _save_html(fig, "36_split_coverage")


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------
def _frames(blind: pd.DataFrame, gt: pd.DataFrame) -> dict:
    return {
        "presence": presence_frame(gt),
        "coverage": split_coverage_frame(gt),
        "watchlist": watchlist_frame(blind, gt),
    }


def save_tables(gt: pd.DataFrame, frames: dict) -> dict:
    TABLE_DIR.mkdir(parents=True, exist_ok=True)
    out = {
        "gt_presence_by_field.csv": frames["presence"],
        "annotation_provenance.csv": provenance_frame(gt).reset_index(),
        "context_window_bands.csv": band_frame(gt).round(4).reset_index(),
        "split_coverage_by_stratum.csv": frames["coverage"].round(4),
        "data_quality_watchlist.csv": frames["watchlist"],
    }
    for name, df in out.items():
        df.to_csv(TABLE_DIR / name, index=False, lineterminator="\n")
    return {k: len(v) for k, v in out.items()}


def summary(frames: dict) -> dict:
    """Headline numbers for SUMMARY_REPORT / the site."""
    w, cov, pres = frames["watchlist"], frames["coverage"], frames["presence"]
    codes = pres.groupby("code")["n"].sum()
    return {
        "near_empty_rows": int((w["issue"] == "near_empty_text").sum()),
        "sentinel_coded_populated": int((w["issue"] == "sentinel_coded_populated").sum()),
        "strata_without_test_rows": int(cov["no_test_rows"].sum()),
        "strata_total": len(cov),
        "presence_codes": {k: int(v) for k, v in codes.items()},
    }


def run_static(blind: pd.DataFrame | None = None, gt: pd.DataFrame | None = None, save: bool = True) -> dict:
    """Write figures 31-36; with ``save=False`` the quality CSVs are skipped (summary still computed)."""
    blind = load_default() if blind is None else blind
    gt = load_ground_truth() if gt is None else gt
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    frames = _frames(blind, gt)
    fig_gt_presence(frames["presence"])
    fig_annotation_provenance(gt)
    fig_routing(gt)
    fig_context_window(gt)
    fig_watchlist(frames["watchlist"], blind, gt)
    fig_split_coverage(frames["coverage"])
    return {"tables": save_tables(gt, frames) if save else {}, "quality": summary(frames)}


def run_interactive(gt: pd.DataFrame | None = None) -> dict:
    gt = load_ground_truth() if gt is None else gt
    INTERACTIVE_FIG_DIR.mkdir(parents=True, exist_ok=True)
    pres, cov = presence_frame(gt), split_coverage_frame(gt)
    return {
        "31_gt_presence": html_gt_presence(pres),
        "32_annotation_provenance": html_annotation_provenance(gt),
        "33_routing_sankey": html_routing_sankey(gt),
        "34_context_window_bands": html_context_window(gt),
        "36_split_coverage": html_split_coverage(cov),
    }


if __name__ == "__main__":
    from .config import setup_matplotlib

    setup_matplotlib()
    print(run_static())
    print(run_interactive())
