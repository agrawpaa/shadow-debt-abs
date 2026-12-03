"""
dashboard/engine_adapter.py
Single-source-of-truth bridge to src/models/waterfall_cashflows.py.
"""

from __future__ import annotations

import inspect
from typing import Any

import numpy as np
import pandas as pd

try:
    from src.models import waterfall_cashflows as wf_mod

    USING_REPO_ENGINE = True
except ImportError:
    wf_mod = None
    USING_REPO_ENGINE = False


def _filter_kwargs(fn: Any, candidate_kwargs: dict[str, Any]) -> dict[str, Any]:
    sig = inspect.signature(fn)
    return {k: v for k, v in candidate_kwargs.items() if k in sig.parameters}


def run_abs_scenario(
    default_mult: float = 1.0,
    sev: float = 0.55,
    smm: float = 0.015,
    cap_principal_to_cash: bool = True,
) -> dict[str, Any]:
    if USING_REPO_ENGINE and wf_mod is not None:
        kwargs = {
            "default_mult": default_mult,
            "sev": sev,
            "smm": smm,
            "cap_principal_to_cash": cap_principal_to_cash,
        }
        engine_cls = getattr(wf_mod, "WaterfallEngine", None)
        if engine_cls is not None:
            engine = engine_cls(**_filter_kwargs(engine_cls.__init__, kwargs))
            pool_df = engine.build_pool_schedule(**_filter_kwargs(engine.build_pool_schedule, kwargs))
            wf_df = engine.run_waterfall(pool_df, **_filter_kwargs(engine.run_waterfall, kwargs))
            summary_df = engine.tranche_summary(wf_df)
            return {"pool": pool_df, "waterfall": wf_df, "summary": summary_df, "source": "repo"}

        pool_df = wf_mod.build_pool_schedule(**_filter_kwargs(wf_mod.build_pool_schedule, kwargs))
        wf_df = wf_mod.run_waterfall(pool_df, **_filter_kwargs(wf_mod.run_waterfall, kwargs))
        summary_df = wf_mod.tranche_summary(wf_df)
        return {"pool": pool_df, "waterfall": wf_df, "summary": summary_df, "source": "repo"}

    return _fallback_48m_waterfall(default_mult, sev, smm, cap_principal_to_cash)


def run_sensitivity_matrix(
    m_grid: list[float] | None = None,
    sev_grid: list[float] | None = None,
    smm: float = 0.015,
    cap_principal_to_cash: bool = True,
) -> pd.DataFrame:
    m_vals = m_grid or [0.75, 1.00, 1.25, 1.50, 1.75, 2.00, 2.25]
    sev_vals = sev_grid or [0.45, 0.55, 0.65, 0.75, 0.85]

    if USING_REPO_ENGINE and wf_mod is not None and hasattr(wf_mod, "sensitivity_grid"):
        fn = wf_mod.sensitivity_grid
        kwargs = {
            "m_values": m_vals,
            "sev_values": sev_vals,
            "default_mults": m_vals,
            "sevs": sev_vals,
            "smm": smm,
            "cap_principal_to_cash": cap_principal_to_cash,
        }
        res = fn(**_filter_kwargs(fn, kwargs))
        if isinstance(res, pd.DataFrame):
            return res

    matrix = np.zeros((len(m_vals), len(sev_vals)))
    for i, m in enumerate(m_vals):
        for j, s in enumerate(sev_vals):
            out = run_abs_scenario(m, s, smm, cap_principal_to_cash)
            summary = out["summary"]
            b_row = summary[summary["Tranche"].str.contains("B", case=False)]
            matrix[i, j] = float(b_row["Impairment %"].iloc[0]) if not b_row.empty else 0.0

    return pd.DataFrame(matrix, index=m_vals, columns=sev_vals)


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
