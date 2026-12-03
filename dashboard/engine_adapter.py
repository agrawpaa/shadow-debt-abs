"""
dashboard/engine_adapter.py
Bridge between the dashboard and the repo engine (src/models/waterfall_engine.py).
Converts the engine output into the column names app.py reads.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

try:
    from src.models.waterfall_engine import WaterfallEngine

    USING_REPO_ENGINE = True
except ImportError:
    WaterfallEngine = None
    USING_REPO_ENGINE = False

# 12% CPR as a monthly rate, same as the model's base case
BASE_SMM = 1 - (1 - 0.12) ** (1 / 12)

TRANCHE_LABELS = {"Class A": "Class A (Senior)", "Class B": "Class B (Mezzanine)", "Equity": "Equity (First Loss)"}


# same 7 x 5 grid as the Excel sensitivity sheet
M_GRID = [1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.2]
SEV_GRID = [0.55, 0.60, 0.65, 0.70, 0.75]


def _engine(default_mult: float, sev: float, smm: float, recoveries_to_principal: bool = False) -> "WaterfallEngine":
    # the engine takes an annual CPR, the slider is a monthly SMM
    return WaterfallEngine(default_mult=default_mult, sev=sev, cpr=1 - (1 - smm) ** 12,
                           recoveries_to_principal=recoveries_to_principal)


def run_abs_scenario(
    default_mult: float = 1.0,
    sev: float = 0.65,
    smm: float = BASE_SMM,
    cap_principal_to_cash: bool = True,
    recoveries_to_principal: bool = False,
) -> dict[str, Any]:
    if not USING_REPO_ENGINE:
        return _fallback_48m_waterfall(default_mult, sev, smm, cap_principal_to_cash)

    engine = _engine(default_mult, sev, smm, recoveries_to_principal)
    wf = engine.run_waterfall(cap_principal_to_cash=cap_principal_to_cash)
    pool = engine.pool
    summary = engine.tranche_summary(wf)
    returns = engine.tranche_returns(wf)

    summary_df = pd.DataFrame({
        "Tranche": [TRANCHE_LABELS[t] for t in summary.index],
        "Initial Balance": summary["original_balance"].round(2).values,
        "Ending Balance": summary["ending_balance"].round(2).values,
        "Total Principal Paid": summary["principal_repaid"].round(2).values,
        "Principal Written Down": summary["principal_written_down"].round(2).values,
        "Interest / Residual Paid": summary["interest_residual_paid"].round(2).values,
        "Impairment %": (summary["impairment_pct"] * 100).round(2).values,
        "WAL (Yrs)": returns["wal_years"].round(2).values,
    })

    p = pool.iloc[1:]
    pool_df = pd.DataFrame({
        "Month": p["period"].values,
        "Performing Principal": p["end_bal"].values,
        "Cumulative Defaults": p["defaults"].cumsum().values,
        "Cumulative Prepayments": p["prepay"].cumsum().values,
        "Cumulative Recoveries": p["recoveries"].cumsum().values,
    })

    w = wf.iloc[1:]
    wf_df = pd.DataFrame({
        "Month": w["period"].values,
        "Interest Collected": p["interest"].values,
        "Principal Collected": (p["total_cash"] - p["interest"]).values,
        "Excess Spread": w["residual"].values,
        "Class A Cashflow": (w["a_int"] + w["a_prin"]).values,
        "Class B Cashflow": (w["b_int"] + w["b_prin"]).values,
        "Class B Write-Down": w["b_loss"].values,
    })

    return {"pool": pool_df, "waterfall": wf_df, "summary": summary_df, "source": "repo"}


def run_sensitivity_matrix(
    m_grid: list[float] | None = None,
    sev_grid: list[float] | None = None,
    smm: float = BASE_SMM,
    cap_principal_to_cash: bool = True,
    recoveries_to_principal: bool = False,
) -> pd.DataFrame:
    """Class B impairment in percent, rows = M, columns = severity."""
    m_vals = m_grid or M_GRID
    sev_vals = sev_grid or SEV_GRID

    matrix = np.zeros((len(m_vals), len(sev_vals)))
    for i, m in enumerate(m_vals):
        for j, s in enumerate(sev_vals):
            if USING_REPO_ENGINE:
                summary = _engine(m, s, smm, recoveries_to_principal).tranche_summary(
                    cap_principal_to_cash=cap_principal_to_cash)
                matrix[i, j] = summary.loc["Class B", "impairment_pct"] * 100
            else:
                summary = run_abs_scenario(m, s, smm, cap_principal_to_cash)["summary"]
                b_row = summary[summary["Tranche"].str.contains("B", case=False)]
                matrix[i, j] = float(b_row["Impairment %"].iloc[0]) if not b_row.empty else 0.0

    grid = pd.DataFrame(matrix, index=m_vals, columns=sev_vals)
    grid.attrs["source"] = "repo" if USING_REPO_ENGINE else "fallback"
    return grid


def _fallback_48m_waterfall(
    default_mult: float, sev: float, smm: float, cap_principal_to_cash: bool
) -> dict[str, Any]:
    initial_pool = 100_000_000.0
    class_a_bal = 78_000_000.0
    class_b_bal = 14_000_000.0
    oc_bal = 8_000_000.0

    wac = 0.145 / 12.0
    coupon_a = 0.055 / 12.0
    coupon_b = 0.078 / 12.0
    base_mdr = 0.0055

    bal = initial_pool
    cum_def = cum_prep = cum_rec = 0.0
    a_prin_paid = b_prin_paid = a_wal_num = b_wal_num = b_int_shortfall = 0.0
    pool_rows, wf_rows = [], []

    for m in range(1, 49):
        seasoning = min(1.0, m / 12.0) * (1.0 - max(0.0, (m - 30) / 36.0))
        mdr = min(0.08, base_mdr * default_mult * max(0.35, seasoning))

        defaults = bal * mdr
        loss = defaults * sev
        recoveries = defaults * (1.0 - sev)
        sched_prin = bal / max(1, 49 - m)
        prepay = max(0.0, (bal - defaults - sched_prin) * smm)

        interest_in = bal * wac
        prin_in = sched_prin + prepay + recoveries
        total_cash = interest_in + prin_in

        a_int_due = class_a_bal * coupon_a
        a_int_paid = min(total_cash, a_int_due)
        rem_cash = total_cash - a_int_paid

        b_int_due = class_b_bal * coupon_b
        b_int_paid = min(rem_cash, b_int_due)
        b_int_shortfall += max(0.0, b_int_due - b_int_paid)
        rem_cash -= b_int_paid

        target_prin = sched_prin + prepay + defaults
        if cap_principal_to_cash:
            avail_prin = min(rem_cash, target_prin)
        else:
            avail_prin = target_prin if m >= 46 else min(rem_cash, target_prin)

        a_prin = min(class_a_bal, avail_prin)
        class_a_bal -= a_prin
        a_prin_paid += a_prin
        a_wal_num += a_prin * (m / 12.0)

        b_prin = min(class_b_bal, max(0.0, avail_prin - a_prin))
        class_b_bal -= b_prin
        b_prin_paid += b_prin
        b_wal_num += b_prin * (m / 12.0)

        excess_spread = max(0.0, rem_cash - (a_prin + b_prin))

        net_loss = max(0.0, loss - excess_spread)
        oc_absorb = min(oc_bal, net_loss)
        oc_bal -= oc_absorb
        b_writedown = min(class_b_bal, max(0.0, net_loss - oc_absorb))
        class_b_bal -= b_writedown

        bal = max(0.0, bal - sched_prin - prepay - defaults)
        cum_def += defaults
        cum_prep += prepay
        cum_rec += recoveries

        pool_rows.append(
            {
                "Month": m,
                "Performing Principal": bal,
                "Cumulative Defaults": cum_def,
                "Cumulative Prepayments": cum_prep,
                "Cumulative Recoveries": cum_rec,
            }
        )
        wf_rows.append(
            {
                "Month": m,
                "Interest Collected": interest_in,
                "Principal Collected": prin_in,
                "Excess Spread": excess_spread,
                "Class A Cashflow": a_int_paid + a_prin,
                "Class B Cashflow": b_int_paid + b_prin,
                "Class B Write-Down": b_writedown,
            }
        )

    summary_df = pd.DataFrame(
        [
            {
                "Tranche": "Class A (Senior)",
                "Initial Balance": 78_000_000.0,
                "Ending Balance": round(class_a_bal, 2),
                "Total Principal Paid": round(a_prin_paid, 2),
                "Interest Shortfall": 0.0,
                "Impairment %": round(100.0 * max(0.0, 78_000_000.0 - a_prin_paid) / 78_000_000.0, 2),
                "WAL (Yrs)": round(a_wal_num / max(a_prin_paid, 1.0), 2),
            },
            {
                "Tranche": "Class B (Mezzanine)",
                "Initial Balance": 14_000_000.0,
                "Ending Balance": round(class_b_bal, 2),
                "Total Principal Paid": round(b_prin_paid, 2),
                "Interest Shortfall": round(b_int_shortfall, 2),
                "Impairment %": round(100.0 * max(0.0, 14_000_000.0 - b_prin_paid) / 14_000_000.0, 2),
                "WAL (Yrs)": round(b_wal_num / max(b_prin_paid, 1.0), 2),
            },
            {
                "Tranche": "Residual / OC",
                "Initial Balance": 8_000_000.0,
                "Ending Balance": round(oc_bal, 2),
                "Total Principal Paid": 0.0,
                "Interest Shortfall": 0.0,
                "Impairment %": round(100.0 * (1.0 - oc_bal / 8_000_000.0), 2),
                "WAL (Yrs)": 0.0,
            },
        ]
    )

    return {
        "pool": pd.DataFrame(pool_rows),
        "waterfall": pd.DataFrame(wf_rows),
        "summary": summary_df,
        "source": "fallback",
    }
