"""Data access layer for the Shadow Credit terminal dashboard.

All processed project outputs are loaded through here so the UI never reaches
into the filesystem directly. Every loader degrades gracefully: if a file is
missing it returns an empty frame with the expected columns rather than raising,
so a partially-built pipeline still renders a usable terminal.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "data" / "processed"


def _read_csv(name: str, **kwargs) -> pd.DataFrame:
    path = PROCESSED / name
    if not path.exists():
        return pd.DataFrame()
    return pd.read_csv(path, **kwargs)


def load_macro() -> pd.DataFrame:
    """Track 1 unified macro + alt-data panel, indexed by month-end date."""
    df = _read_csv("macro_features.csv", parse_dates=["date"])
    if df.empty:
        return df
    return df.sort_values("date").reset_index(drop=True)


def load_trends() -> pd.DataFrame:
    df = _read_csv("trends_features.csv", parse_dates=["date"])
    if df.empty:
        return df
    return df.sort_values("date").reset_index(drop=True)


def load_lender_kpis() -> pd.DataFrame:
    """Track 2 BNPL lender (Affirm) quarterly KPIs from EDGAR filings."""
    df = _read_csv("bnpl_lender_kpis.csv", parse_dates=["period_end"])
    if df.empty:
        return df
    return df.sort_values("period_end").reset_index(drop=True)


def load_deal_structure() -> pd.DataFrame:
    """Anchor ABS deal capital structure (one row per note class)."""
    return _read_csv("anchor_deal_structure.csv")


def load_deal_collateral() -> dict:
    """Anchor deal collateral attributes as a field->value dict."""
    df = _read_csv("anchor_deal_collateral.csv")
    if df.empty:
        return {}
    return dict(zip(df["field"], df["value"]))


def load_dti_summary() -> pd.DataFrame:
    """Synthetic DTI / default-multiplier calibration series."""
    df = _read_csv("default_multiplier_summary.csv", parse_dates=["date"])
    if df.empty:
        return df
    return df.sort_values("date").reset_index(drop=True)


def load_waterfall_cashflows() -> pd.DataFrame:
    """Track 3 period-by-period base-case waterfall cashflows."""
    df = _read_csv("waterfall_cashflows_base.csv")
    if df.empty:
        return df
    return df.sort_values("period").reset_index(drop=True)


def load_tranche_summary() -> pd.DataFrame:
    return _read_csv("waterfall_tranche_summary_base.csv")


def load_scenario_summary() -> pd.DataFrame:
    """Per-scenario, per-tranche IRR / WAL / loss outcomes."""
    return _read_csv("waterfall_scenario_summary.csv")


def load_sensitivity() -> pd.DataFrame:
    """Class B impairment sensitivity grid (default multiplier x recovery)."""
    df = _read_csv("waterfall_sensitivity_class_b.csv")
    if df.empty:
        return df
    df = df.set_index(df.columns[0])
    df.index.name = "default_mult"
    return df
