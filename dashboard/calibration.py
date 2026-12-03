"""
dashboard/calibration.py
Translates PIT-compliant, denominator-normalized CFPB distress z-scores into
WaterfallEngine stress inputs (default_mult, sev) and regime classifications.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import duckdb
import numpy as np
import pandas as pd


@dataclass(frozen=True)
class ImpliedShock:
    as_of_date: date
    distress_z: float
    default_mult: float
    sev: float
    regime_label: str
    regime_color: str
    alpha_m: float = 0.25
    alpha_s: float = 0.05


def classify_regime(default_mult: float) -> tuple[str, str]:
    if default_mult >= 1.40:
        return "Stress", "#D9381E"
    if default_mult >= 1.15:
        return "Elevated", "#E09F3E"
    return "Base", "#2A9D8F"


def compute_implied_shock(
    con: duckdb.DuckDBPyConnection,
    weekly_parquet: str,
    as_of_date: date,
    originator: str | None = None,
    base_sev: float = 0.65,
    alpha_m: float = 0.25,
    alpha_s: float = 0.05,
) -> ImpliedShock:
    """Strictly PIT-compliant: only uses weeks with pub_week <= as_of_date."""
    where_clause = "WHERE pub_week <= ?"
    params: list = [as_of_date]
    if originator and originator != "All Originators":
        where_clause += " AND originator = ?"
        params.append(originator)

    df = con.execute(
        f"""
        SELECT
            pub_week,
            SUM(complaint_count) AS complaints,
            AVG(normalized_share) AS norm_share,
            AVG(narrative_distress_intensity) AS distress_intensity
        FROM read_parquet('{weekly_parquet}')
        {where_clause}
        GROUP BY 1
        ORDER BY 1
        """,
        params,
    ).df()

    if len(df) < 8:
        label, color = classify_regime(1.0)
        return ImpliedShock(as_of_date, 0.0, 1.0, base_sev, label, color, alpha_m, alpha_s)

    df["raw_index"] = (
        0.60 * (df["norm_share"] / (df["norm_share"].median() + 1e-9))
        + 0.40 * (df["distress_intensity"] / (df["distress_intensity"].median() + 1e-9))
    )
    df["ma_4w"] = df["raw_index"].rolling(4, min_periods=2).mean()

    trailing = df["ma_4w"].tail(52)
    mu = float(trailing.mean())
    sigma = float(trailing.std(ddof=1)) if len(trailing) > 2 else 1.0
    latest = float(df["ma_4w"].iloc[-1])

    z_score = (latest - mu) / max(sigma, 1e-6)
    positive_z = max(0.0, z_score)

    implied_m = float(np.clip(1.0 + alpha_m * positive_z, 0.75, 2.50))
    implied_sev = float(np.clip(base_sev + alpha_s * positive_z, 0.45, 0.85))
    label, color = classify_regime(implied_m)

    return ImpliedShock(
        as_of_date=as_of_date,
        distress_z=round(z_score, 2),
        default_mult=round(implied_m, 2),
        sev=round(implied_sev, 3),
        regime_label=label,
        regime_color=color,
        alpha_m=alpha_m,
        alpha_s=alpha_s,
    )


def compute_distance_to_impairment(
    grid_df: pd.DataFrame,
    current_m: float,
    current_sev: float,
    impairment_threshold: float = 0.0001,
) -> dict[str, float | str]:
    """Finds minimum increase in M (at nearest SEV column of grid_df) before Class B takes first-dollar loss.
    app.py passes a single column at the slider's exact severity."""
    sev_cols = [float(c) for c in grid_df.columns]
    nearest_sev = min(sev_cols, key=lambda s: abs(s - current_sev))
    col_key = grid_df.columns[sev_cols.index(nearest_sev)]
    series = grid_df[col_key]

    impaired_rows = series[series > impairment_threshold]
    if impaired_rows.empty:
        return {"breakeven_m": float("inf"), "delta_m": float("inf"), "status": "Safe across grid"}

    breakeven_m = float(impaired_rows.index.min())
    delta_m = round(breakeven_m - current_m, 2)
    status = "Impaired" if delta_m <= 0 else f"+{delta_m:.2f}x cushion"
    return {"breakeven_m": breakeven_m, "delta_m": delta_m, "status": status}
