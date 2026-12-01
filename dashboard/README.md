# Shadow Credit Terminal

A Bloomberg-terminal-style dashboard over the consumer ABS risk project. Dark,
data-dense, monospace, amber/green-red P&L palette.

## Run

```bash
pip install -r requirements.txt
streamlit run dashboard/app.py
```

Opens at http://localhost:8501.

## Functions (sidebar)

| Code | Page | Source track |
|------|------|--------------|
| MACRO | Consumer stress + alt-data distress panel | Track 1 (FRED, Google Trends, CFPB) |
| LNDR | BNPL lender (Affirm) quarterly KPIs | Track 2 (EDGAR filings) |
| DEAL | Anchor ABS capital structure & collateral | Exeter Auto Receivables 2026-4 |
| WTRF | Cashflow waterfall, tranche IRR/WAL, loss sensitivity | Track 3 |

## Layout

- `app.py` — Streamlit UI, one function per page, ticker tape up top.
- `data_access.py` — the only module that reads `data/processed/*.csv`. Loaders
  degrade to empty frames when a file is missing, so a partial pipeline still renders.
- `theme.py` — terminal palette, global CSS, and the shared Plotly layout.

All figures read the project's committed processed CSVs; nothing is recomputed in
the UI. Regenerate inputs with the `src/` pipeline and the notebooks before viewing.
