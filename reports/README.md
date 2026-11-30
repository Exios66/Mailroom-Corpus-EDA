<div align="center">

# 📁 Corpus EDA Reports

**Exploratory Data Analysis reports for `Lucius-Morningstar/mailroom-dataset` (pinned v9.3), 3,302 rows. Live site: https://exios66.github.io/Mailroom-Corpus-EDA/**

</div>

---

## Structure

| Path | Contents |
| :--- | :--- |
| [`index.html`](index.html) | The live site (`scripts/reports/generate_index.py`), published with `scripts/reports/deploy_site.py --push` |
| [`SUMMARY_REPORT.md`](SUMMARY_REPORT.md) | Findings (`scripts/reports/generate_summary_md.py`) |
| [`figures/`](figures/) | 36 static PNG charts (31–36: label quality and splits) |
| [`figures_interactive/`](figures_interactive/) | 23 interactive Plotly HTML charts |
| [`tables/`](tables/) | Generated tables, incl. `data_quality_watchlist.csv` |

## Viewing Reports

Open any HTML file in a browser:

Browse https://exios66.github.io/Mailroom-Corpus-EDA/, or serve locally (the page fetches its tables):

```bash
python -m http.server -d reports 8000   # then open http://localhost:8000
```

## Related Files

- `README.md` — Package overview
- `scripts/` — EDA generation scripts
