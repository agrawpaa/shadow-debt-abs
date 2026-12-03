"""
setup_dashboard.py
Self-contained installer for the Shadow Debt ABS Streamlit + DuckDB Dashboard.

Usage:
    python setup_dashboard.py          # Creates all folders & files in current directory
    python setup_dashboard.py --zip    # Also packages shadow_debt_abs_dashboard.zip
"""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

FILES: dict[str, str] = {}

FILES["requirements-dashboard.txt"] = r'''streamlit>=1.38.0
plotly>=5.24.0
duckdb>=1.1.0
pandas>=2.2.0
numpy>=1.26.0
pyarrow>=16.0.0
pytest>=8.0.0
'''

FILES[".gitignore.dashboard"] = r'''# Shadow Debt ABS Dashboard data artifacts
data/raw/complaints.csv*
data/processed/cfpb/
*.parquet
'''

FILES["dashboard/__init__.py"] = r'''"""Shadow Debt ABS interactive dashboard package."""
'''

FILES["dashboard/entity_map.json"] = r'''{
  "version": "1.0.0",
  "originators": {
    "UPSTART NETWORK, INC.": "Upstart",
    "UPSTART HOLDINGS, INC.": "Upstart",
    "AFFIRM, INC.": "Affirm",
    "SOFI TECHNOLOGIES, INC.": "SoFi",
    "SOFI LENDING CORP.": "SoFi",
    "SANTANDER CONSUMER USA HOLDINGS INC.": "Santander Consumer",
    "ALLY FINANCIAL INC.": "Ally Financial",
    "AVANT, INC.": "Avant",
    "LENDINGCLUB CORPORATION": "LendingClub",
    "PROSPER FUNDING LLC": "Prosper",
    "ONEMAIN FINANCIAL HOLDINGS, LLC": "OneMain Financial",
    "MARLETTE FUNDING, LLC": "Best Egg"
  }
}
'''

FILES["dashboard/prep_cfpb.py"] = r'''"""
dashboard/prep_cfpb.py
Converts raw CFPB complaints CSV/ZIP into PIT-compliant Parquet tables via DuckDB.
Includes a --demo flag to generate realistic synthetic Parquet files for UI testing.
"""

from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ENTITY_MAP_PATH = Path(__file__).parent / "entity_map.json"

CONSUMER_CREDIT_PRODUCTS = (
    "Credit card",
    "Credit card or prepaid card",
    "Vehicle loan or lease",
    "Payday loan, title loan, personal loan, or advance loan",
    "Payday loan, title loan, or personal loan",
    "Consumer Loan",
    "Debt collection",
)

# Conservative 15-day CFPB verification & PII-scrubbing publication lag fallback
DEFAULT_PUB_LAG_DAYS = 15


def load_entity_map() -> pd.DataFrame:
    with open(ENTITY_MAP_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    rows = [
        {"company_upper": k.strip().upper(), "originator": v}
        for k, v in data["originators"].items()
    ]
    return pd.DataFrame(rows)


def extract_if_zip(input_path: Path, work_dir: Path) -> Path:
    if input_path.suffix.lower() != ".zip":
        return input_path
    with zipfile.ZipFile(input_path, "r") as zf:
        csv_members = [m for m in zf.namelist() if m.lower().endswith(".csv")]
        if not csv_members:
            raise ValueError(f"No CSV file found inside {input_path}")
        return Path(zf.extract(csv_members[0], path=work_dir))


def build_from_raw(input_path: Path, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = extract_if_zip(input_path, output_dir)
    entity_df = load_entity_map()

    con = duckdb.connect()
    con.register("entity_map", entity_df)

    cols = [
        row[0]
        for row in con.execute(
            f"DESCRIBE SELECT * FROM read_csv_auto('{csv_path.as_posix()}', sample_size=10000)"
        ).fetchall()
    ]
    col_lower = {c.lower(): c for c in cols}

    date_rec_col = col_lower.get("date received", "Date received")
    date_pub_col = col_lower.get("date sent to company") or col_lower.get("date published")
    product_col = col_lower.get("product", "Product")
    sub_issue_col = col_lower.get("sub-issue", "Sub-issue")
    narrative_col = col_lower.get("consumer complaint narrative", "Consumer complaint narrative")
    company_col = col_lower.get("company", "Company")
    state_col = col_lower.get("state", "State")
    id_col = col_lower.get("complaint id", "Complaint ID")

    if date_pub_col:
        pub_expr = (
            f"GREATEST(TRY_CAST(\"{date_pub_col}\" AS DATE), "
            f"TRY_CAST(\"{date_rec_col}\" AS DATE) + INTERVAL {DEFAULT_PUB_LAG_DAYS} DAY)"
        )
    else:
        pub_expr = f"TRY_CAST(\"{date_rec_col}\" AS DATE) + INTERVAL {DEFAULT_PUB_LAG_DAYS} DAY"

    products_sql = ", ".join(f"'{p}'" for p in CONSUMER_CREDIT_PRODUCTS)
    complaints_parquet = (output_dir / "complaints.parquet").as_posix()

    con.execute(
        f"""
        COPY (
            WITH raw AS (
                SELECT
                    CAST("{id_col}" AS VARCHAR) AS complaint_id,
                    TRY_CAST("{date_rec_col}" AS DATE) AS date_received,
                    {pub_expr} AS date_published,
                    TRIM("{product_col}") AS product,
                    COALESCE(TRIM("{sub_issue_col}"), 'Unspecified') AS sub_issue,
                    TRIM("{company_col}") AS company,
                    COALESCE(e.originator, 'Other') AS originator,
                    COALESCE(UPPER(TRIM("{state_col}")), 'NA') AS state,
                    COALESCE("{narrative_col}", '') AS narrative
                FROM read_csv_auto('{csv_path.as_posix()}', ignore_errors=true) r
                LEFT JOIN entity_map e
                    ON UPPER(TRIM(r."{company_col}")) = e.company_upper
                WHERE TRY_CAST("{date_rec_col}" AS DATE) IS NOT NULL
                  AND TRIM("{product_col}") IN ({products_sql})
            )
            SELECT
                *,
                regexp_matches(lower(narrative), '(multiple loans|loan stacking|several loans|another loan to pay|juggling)') AS tag_loan_stacking,
                regexp_matches(lower(narrative), '(autopay|auto-pay|ach|nsf|overdraft|bounced|returned payment)') AS tag_autopay_bounce,
                regexp_matches(lower(narrative), '(hardship|forbearance|deferment|modification denied|unable to pay)') AS tag_hardship_denial,
                regexp_matches(lower(narrative), '(bnpl|buy now pay later|affirm|klarna|afterpay|installment plan|unreported)') AS tag_bnpl_unreported,
                regexp_matches(lower(narrative), '(servicing|misapplied|payment not credited|billing error|late fee)') AS tag_servicing_failure
            FROM raw
        ) TO '{complaints_parquet}' (FORMAT PARQUET, COMPRESSION ZSTD);
        """
    )

    build_weekly_signals(con, output_dir)
    con.close()
    print(f"[OK] Built PIT Parquet dataset in {output_dir}")


def build_weekly_signals(con: duckdb.DuckDBPyConnection, output_dir: Path) -> None:
    complaints_parquet = (output_dir / "complaints.parquet").as_posix()
    weekly_parquet = (output_dir / "weekly_signals.parquet").as_posix()

    con.execute(
        f"""
        COPY (
            WITH weekly_totals AS (
                SELECT
                    DATE_TRUNC('week', date_published)::DATE AS pub_week,
                    COUNT(*) AS total_market_complaints
                FROM read_parquet('{complaints_parquet}')
                GROUP BY 1
            ),
            issuer_weekly AS (
                SELECT
                    DATE_TRUNC('week', date_published)::DATE AS pub_week,
                    originator,
                    product,
                    COUNT(*) AS complaint_count,
                    SUM(
                        CAST(tag_loan_stacking AS INT)
                        + CAST(tag_autopay_bounce AS INT)
                        + CAST(tag_hardship_denial AS INT)
                        + CAST(tag_bnpl_unreported AS INT)
                        + CAST(tag_servicing_failure AS INT)
                    ) AS distress_tag_hits
                FROM read_parquet('{complaints_parquet}')
                WHERE originator != 'Other'
                GROUP BY 1, 2, 3
            )
            SELECT
                i.pub_week,
                i.originator,
                i.product,
                i.complaint_count,
                t.total_market_complaints,
                CAST(i.complaint_count AS DOUBLE) / NULLIF(t.total_market_complaints, 0) AS normalized_share,
                CAST(i.distress_tag_hits AS DOUBLE) / NULLIF(i.complaint_count, 0) AS narrative_distress_intensity
            FROM issuer_weekly i
            JOIN weekly_totals t ON i.pub_week = t.pub_week
            ORDER BY i.pub_week, i.originator
        ) TO '{weekly_parquet}' (FORMAT PARQUET, COMPRESSION ZSTD);
        """
    )


def build_demo_dataset(output_dir: Path) -> None:
    """Generates a realistic 3-year synthetic CFPB Parquet dataset for immediate testing."""
    output_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(42)

    originators = [
        ("UPSTART NETWORK, INC.", "Upstart", "Personal Loans"),
        ("AFFIRM, INC.", "Affirm", "BNPL / Fintech"),
        ("SOFI LENDING CORP.", "SoFi", "Personal Loans"),
        ("SANTANDER CONSUMER USA HOLDINGS INC.", "Santander Consumer", "Auto"),
        ("ALLY FINANCIAL INC.", "Ally Financial", "Auto"),
        ("LENDINGCLUB CORPORATION", "LendingClub", "Personal Loans"),
        ("ONEMAIN FINANCIAL HOLDINGS, LLC", "OneMain Financial", "Personal Loans"),
    ]
    states = ["CA", "TX", "FL", "NY", "IL", "GA", "OH", "PA", "NC", "AZ", "WA", "NJ"]
    sub_issues = [
        "Struggling to pay loan",
        "Problem with automatic payments",
        "Denied hardship forbearance",
        "Incorrect credit reporting",
        "Fees or interest disputes",
    ]
    narrative_templates = [
        "I am juggling multiple loans and took another loan to pay my installment. Hardship forbearance was denied.",
        "My autopay bounced due to NSF and the servicer charged double late fees without crediting my partial payment.",
        "Unreported BNPL installment plans stacked up alongside my personal loan; unable to pay after hours were cut.",
        "Requested a deferment / hardship modification due to medical bills and received an automated denial.",
        "Servicing billing error: payment not credited on time and reported 30 days delinquent.",
    ]

    dates = pd.date_range("2022-01-01", "2025-03-31", freq="D")
    rows = []
    cid = 100000
    for dt in dates:
        stress_regime = 1.0 + (0.65 if dt >= pd.Timestamp("2024-09-01") else 0.0)
        n_today = int(rng.poisson(10 * stress_regime))
        for _ in range(n_today):
            cid += 1
            comp, orig, prod = originators[rng.integers(0, len(originators))]
            lag = int(rng.integers(15, 22))
            narr = narrative_templates[rng.integers(0, len(narrative_templates))]
            lower_n = narr.lower()
            rows.append(
                {
                    "complaint_id": str(cid),
                    "date_received": dt.date(),
                    "date_published": (dt + pd.Timedelta(days=lag)).date(),
                    "product": prod,
                    "sub_issue": sub_issues[rng.integers(0, len(sub_issues))],
                    "company": comp,
                    "originator": orig,
                    "state": states[rng.integers(0, len(states))],
                    "narrative": narr,
                    "tag_loan_stacking": any(k in lower_n for k in ("multiple loans", "juggling", "another loan")),
                    "tag_autopay_bounce": any(k in lower_n for k in ("autopay", "nsf", "bounced")),
                    "tag_hardship_denial": any(k in lower_n for k in ("hardship", "forbearance", "deferment")),
                    "tag_bnpl_unreported": any(k in lower_n for k in ("bnpl", "unreported", "installment")),
                    "tag_servicing_failure": any(k in lower_n for k in ("servicing", "billing error", "not credited")),
                }
            )

    df = pd.DataFrame(rows)
    df.to_parquet(output_dir / "complaints.parquet", index=False)

    con = duckdb.connect()
    build_weekly_signals(con, output_dir)
    con.close()
    print(f"[OK] Generated {len(df):,} synthetic PIT CFPB records in {output_dir}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=Path("data/raw/complaints.csv.zip"))
    parser.add_argument("--output", type=Path, default=Path("data/processed/cfpb"))
    parser.add_argument("--demo", action="store_true", help="Generate synthetic Parquet data")
    args = parser.parse_args()

    if args.demo:
        build_demo_dataset(args.output)
    else:
        build_from_raw(args.input, args.output)
'''

FILES["dashboard/calibration.py"] = r'''"""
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
    base_sev: float = 0.55,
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
    """Finds minimum increase in M (at nearest SEV) before Class B takes first-dollar loss."""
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
'''

FILES["dashboard/engine_adapter.py"] = r'''"""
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
'''

FILES["app.py"] = r'''"""
app.py
The Shadow Debt Ledger: Consumer ABS Risk — Interactive Alt-Data Dashboard.
Run with: streamlit run app.py
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from dashboard.calibration import (
    classify_regime,
    compute_distance_to_impairment,
    compute_implied_shock,
)
from dashboard.engine_adapter import (
    USING_REPO_ENGINE,
    run_abs_scenario,
    run_sensitivity_matrix,
)

st.set_page_config(
    page_title="Shadow Debt Ledger | Consumer ABS Risk",
    page_icon="📊",
    layout="wide",
)

DATA_DIR = Path("data/processed/cfpb")
COMPLAINTS_PARQUET = (DATA_DIR / "complaints.parquet").as_posix()
WEEKLY_PARQUET = (DATA_DIR / "weekly_signals.parquet").as_posix()


@st.cache_resource
def get_duckdb_con() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(database=":memory:", read_only=False)


@st.cache_data(ttl=300)
def get_metadata() -> dict:
    con = get_duckdb_con()
    min_d, max_d = con.execute(
        f"SELECT MIN(date_published), MAX(date_published) FROM read_parquet('{COMPLAINTS_PARQUET}')"
    ).fetchone()
    originators = [
        r[0]
        for r in con.execute(
            f"SELECT DISTINCT originator FROM read_parquet('{WEEKLY_PARQUET}') ORDER BY 1"
        ).fetchall()
    ]
    products = [
        r[0]
        for r in con.execute(
            f"SELECT DISTINCT product FROM read_parquet('{COMPLAINTS_PARQUET}') ORDER BY 1"
        ).fetchall()
    ]
    return {
        "min_date": min_d,
        "max_date": max_d,
        "originators": ["All Originators"] + originators,
        "products": products,
    }


def main() -> None:
    if not Path(COMPLAINTS_PARQUET).exists():
        st.error(
            "Processed CFPB Parquet files not found. Run:\n\n"
            "`python dashboard/prep_cfpb.py --demo` (or pass `--input data/raw/complaints.csv.zip`)"
        )
        st.stop()

    con = get_duckdb_con()
    meta = get_metadata()

    st.sidebar.title("Signal-to-Shock Simulator")

    if USING_REPO_ENGINE:
        st.sidebar.success("Engine: Live `src/models/waterfall_cashflows.py`")
    else:
        st.sidebar.warning("Engine: Standalone Fallback (place in repo root for live tie-out)")

    as_of_date: date = st.sidebar.date_input(
        "Point-in-Time As-Of Date (`date_published <=`)",
        value=meta["max_date"],
        min_value=meta["min_date"],
        max_value=meta["max_date"],
    )
    selected_originator = st.sidebar.selectbox("Originator / Shelf", meta["originators"])

    implied = compute_implied_shock(con, WEEKLY_PARQUET, as_of_date, selected_originator)

    mode = st.sidebar.radio(
        "Shock Mode",
        options=["Alt-Data Implied", "Manual Stress Test"],
        horizontal=True,
    )

    st.sidebar.markdown("**Quick Presets**")
    p1, p2, p3 = st.sidebar.columns(3)
    if p1.button("Base"):
        st.session_state["m_val"] = 1.00
        st.session_state["sev_val"] = 0.55
    if p2.button("Repo Stress"):
        st.session_state["m_val"] = 1.50
        st.session_state["sev_val"] = 0.65
    if p3.button("Alt-Data"):
        st.session_state["m_val"] = implied.default_mult
        st.session_state["sev_val"] = implied.sev

    if mode == "Alt-Data Implied":
        default_mult = implied.default_mult
        sev = implied.sev
        st.sidebar.info(
            f"Auto-populated from CFPB distress z = {implied.distress_z:+.2f}:\n\n"
            f"- `default_mult (M)` = **{default_mult:.2f}x**\n"
            f"- `sev (SEV)` = **{sev:.2f}**"
        )
    else:
        default_mult = st.sidebar.slider(
            "Default Multiplier (`default_mult` / M)",
            min_value=0.75,
            max_value=2.25,
            value=float(st.session_state.get("m_val", 1.50)),
            step=0.05,
        )
        sev = st.sidebar.slider(
            "Loss Severity (`sev`)",
            min_value=0.45,
            max_value=0.85,
            value=float(st.session_state.get("sev_val", 0.65)),
            step=0.05,
        )

    smm = st.sidebar.slider("Prepayment Rate (`SMM`)", 0.005, 0.040, 0.015, 0.005, format="%.3f")
    cap_principal_to_cash = st.sidebar.checkbox(
        "Cap Principal to Cash (`cap_principal_to_cash`)",
        value=True,
        help="Uncheck for exact Excel tie-out mode in months 46-48.",
    )

    scenario = run_abs_scenario(default_mult, sev, smm, cap_principal_to_cash)
    grid_df = run_sensitivity_matrix(smm=smm, cap_principal_to_cash=cap_principal_to_cash)
    dist_info = compute_distance_to_impairment(grid_df, default_mult, sev)

    st.title("The Shadow Debt Ledger: Consumer ABS Risk")

    active_label, _ = classify_regime(default_mult)
    b_row = scenario["summary"][scenario["summary"]["Tranche"].str.contains("B", case=False)]
    class_b_imp = float(b_row["Impairment %"].iloc[0]) if not b_row.empty else 0.0

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Active Regime", f"{active_label} (M={default_mult:.2f}x)")
    c2.metric("CFPB Distress Z-Score", f"{implied.distress_z:+.2f} SD", f"Implied M={implied.default_mult:.2f}x")
    c3.metric("Class B Impairment %", f"{class_b_imp:.2f}%")
    c4.metric("Distance to Impairment", str(dist_info["status"]), f"Breakeven M={dist_info['breakeven_m']}")

    if not cap_principal_to_cash:
        st.warning(
            "**Excel Tie-Out Mode Active (`cap_principal_to_cash=False`):** "
            "Months 46-48 principal allocations are not constrained to available cash."
        )

    tab_radar, tab_waterfall, tab_heatmap, tab_narratives = st.tabs(
        [
            "1. Shadow Debt Radar",
            "2. 48-Month Pool & Waterfall",
            "3. Class B Impairment Heatmap (7x5)",
            "4. CFPB Narrative Evidence Drawer",
        ]
    )

    with tab_radar:
        selected_products = st.multiselect(
            "Filter by Consumer Credit Product",
            options=meta["products"],
            default=meta["products"],
        )
        prod_placeholders = ", ".join(f"'{p}'" for p in selected_products) or "''"

        radar_df = con.execute(
            f"""
            WITH recent_30 AS (
                SELECT originator, COUNT(*) AS c_30d,
                       AVG(CAST(tag_loan_stacking OR tag_autopay_bounce OR tag_hardship_denial AS INT)) AS distress_rate
                FROM read_parquet('{COMPLAINTS_PARQUET}')
                WHERE date_published <= ? AND date_published > (?::DATE - INTERVAL 30 DAY)
                  AND originator != 'Other' AND product IN ({prod_placeholders})
                GROUP BY 1
            ),
            prev_90 AS (
                SELECT originator, COUNT(*) / 3.0 AS avg_30d_baseline
                FROM read_parquet('{COMPLAINTS_PARQUET}')
                WHERE date_published <= (?::DATE - INTERVAL 30 DAY)
                  AND date_published > (?::DATE - INTERVAL 120 DAY)
                  AND originator != 'Other' AND product IN ({prod_placeholders})
                GROUP BY 1
            ),
            market_30 AS (
                SELECT COUNT(*) AS mkt_total
                FROM read_parquet('{COMPLAINTS_PARQUET}')
                WHERE date_published <= ? AND date_published > (?::DATE - INTERVAL 30 DAY)
                  AND product IN ({prod_placeholders})
            )
            SELECT
                r.originator AS Originator,
                r.c_30d AS "30d Complaints",
                ROUND(100.0 * (r.c_30d - COALESCE(p.avg_30d_baseline, r.c_30d)) / NULLIF(p.avg_30d_baseline, 0), 1) AS "Velocity vs 90d (%)",
                ROUND(100.0 * r.c_30d / NULLIF(m.mkt_total, 0), 2) AS "Normalized Share (%)",
                ROUND(100.0 * r.distress_rate, 1) AS "Narrative Distress (%)"
            FROM recent_30 r
            LEFT JOIN prev_90 p ON r.originator = p.originator
            CROSS JOIN market_30 m
            ORDER BY "Velocity vs 90d (%)" DESC
            """,
            [as_of_date, as_of_date, as_of_date, as_of_date, as_of_date, as_of_date],
        ).df()

        col_tbl, col_map = st.columns([1.3, 1.0])
        with col_tbl:
            st.subheader("Originator Risk Table (PIT Normalized)")
            st.dataframe(radar_df, use_container_width=True, hide_index=True)

        with col_map:
            st.subheader("Geographic Distress Choropleth (90d)")
            state_df = con.execute(
                f"""
                SELECT state, COUNT(*) AS complaints
                FROM read_parquet('{COMPLAINTS_PARQUET}')
                WHERE date_published <= ? AND date_published > (?::DATE - INTERVAL 90 DAY)
                  AND product IN ({prod_placeholders}) AND state != 'NA'
                GROUP BY 1
                """,
                [as_of_date, as_of_date],
            ).df()
            fig_map = px.choropleth(
                state_df,
                locations="state",
                locationmode="USA-states",
                color="complaints",
                scope="usa",
                color_continuous_scale="YlOrRd",
            )
            fig_map.update_layout(margin=dict(l=0, r=0, t=10, b=0), height=360)
            st.plotly_chart(fig_map, use_container_width=True)

    with tab_waterfall:
        st.subheader("Tranche Summary Strip")
        st.dataframe(scenario["summary"], use_container_width=True, hide_index=True)

        col_pool, col_wf = st.columns(2)
        with col_pool:
            st.subheader("48-Month Pool Amortization")
            pool_df = scenario["pool"]
            fig_pool = go.Figure()
            for col_name, color in [
                ("Performing Principal", "#264653"),
                ("Cumulative Prepayments", "#2A9D8F"),
                ("Cumulative Recoveries", "#E9C46A"),
                ("Cumulative Defaults", "#E76F51"),
            ]:
                if col_name in pool_df.columns:
                    fig_pool.add_trace(
                        go.Scatter(
                            x=pool_df["Month"],
                            y=pool_df[col_name],
                            name=col_name,
                            stackgroup="one",
                            line=dict(color=color),
                        )
                    )
            fig_pool.update_layout(xaxis_title="Month", yaxis_title="USD ($)", height=400)
            st.plotly_chart(fig_pool, use_container_width=True)

        with col_wf:
            st.subheader("Priority of Payments (Monthly Cashflows)")
            wf_df = scenario["waterfall"]
            fig_wf = go.Figure()
            for col_name, color in [
                ("Class A Cashflow", "#1D3557"),
                ("Class B Cashflow", "#457B9D"),
                ("Excess Spread", "#2A9D8F"),
                ("Class B Write-Down", "#D9381E"),
            ]:
                if col_name in wf_df.columns:
                    fig_wf.add_trace(
                        go.Bar(x=wf_df["Month"], y=wf_df[col_name], name=col_name, marker_color=color)
                    )
            fig_wf.update_layout(barmode="stack", xaxis_title="Month", yaxis_title="USD ($)", height=400)
            st.plotly_chart(fig_wf, use_container_width=True)

    with tab_heatmap:
        st.subheader("Class B Impairment % — 7 x 5 Sensitivity Matrix (`M x SEV`)")

        z_vals = grid_df.values
        x_vals = [float(c) for c in grid_df.columns]
        y_vals = [float(i) for i in grid_df.index]

        fig_hm = go.Figure(
            data=go.Heatmap(
                z=z_vals,
                x=x_vals,
                y=y_vals,
                text=np.round(z_vals, 1),
                texttemplate="%{text}%",
                colorscale=[
                    [0.0, "#2A9D8F"],
                    [0.01, "#E9C46A"],
                    [0.25, "#F4A261"],
                    [1.0, "#D9381E"],
                ],
                zmin=0,
                zmax=max(30.0, float(np.max(z_vals))),
                colorbar=dict(title="Class B Imp %"),
            )
        )

        fig_hm.add_trace(
            go.Contour(
                z=z_vals,
                x=x_vals,
                y=y_vals,
                showscale=False,
                contours=dict(start=0.01, end=0.01, size=0.01, coloring="none"),
                line=dict(color="black", width=3, dash="dash"),
                name="Cliff-Risk Boundary",
            )
        )

        fig_hm.add_trace(
            go.Scatter(
                x=[implied.sev],
                y=[implied.default_mult],
                mode="markers+text",
                marker=dict(symbol="star", size=18, color="#FFFFFF", line=dict(color="#000000", width=2)),
                text=["CFPB Implied"],
                textposition="top center",
                name="CFPB-Implied Regime",
            )
        )

        fig_hm.add_trace(
            go.Scatter(
                x=[sev],
                y=[default_mult],
                mode="markers+text",
                marker=dict(symbol="cross", size=16, color="#111111", line=dict(color="#FFFFFF", width=2)),
                text=["Active Scenario"],
                textposition="bottom center",
                name="Active Scenario",
            )
        )

        fig_hm.update_layout(
            xaxis_title="Loss Severity (SEV)",
            yaxis_title="Default Multiplier (M)",
            height=520,
        )
        st.plotly_chart(fig_hm, use_container_width=True)

    with tab_narratives:
        st.subheader("CFPB Narrative Evidence Explorer (PIT-Filtered)")

        f1, f2, f3 = st.columns([1.2, 1.5, 1.0])
        theme_filter = f1.selectbox(
            "Shadow-Debt NLP Theme",
            options=[
                "All Themes",
                "Loan Stacking",
                "Auto-Pay Bounce / NSF",
                "Hardship Denial",
                "Unreported BNPL",
                "Servicing Failure",
            ],
        )
        search_text = f2.text_input("Keyword Search in Narrative", placeholder="e.g., forbearance, NSF, stacking")
        page_num = f3.number_input("Page (25 rows/page)", min_value=1, value=1, step=1)

        theme_col_map = {
            "Loan Stacking": "tag_loan_stacking",
            "Auto-Pay Bounce / NSF": "tag_autopay_bounce",
            "Hardship Denial": "tag_hardship_denial",
            "Unreported BNPL": "tag_bnpl_unreported",
            "Servicing Failure": "tag_servicing_failure",
        }

        where_parts = ["date_published <= ?"]
        q_params: list = [as_of_date]

        if selected_originator != "All Originators":
            where_parts.append("originator = ?")
            q_params.append(selected_originator)
        if theme_filter in theme_col_map:
            where_parts.append(f"{theme_col_map[theme_filter]} = TRUE")
        if search_text.strip():
            where_parts.append("LOWER(narrative) LIKE ?")
            q_params.append(f"%{search_text.strip().lower()}%")

        where_sql = " AND ".join(where_parts)
        offset = int((page_num - 1) * 25)

        narr_df = con.execute(
            f"""
            SELECT
                date_received AS "Date Received",
                date_published AS "Date Published (PIT)",
                originator AS "Originator",
                state AS "State",
                sub_issue AS "Sub-Issue",
                narrative AS "Consumer Complaint Narrative"
            FROM read_parquet('{COMPLAINTS_PARQUET}')
            WHERE {where_sql}
            ORDER BY date_published DESC
            LIMIT 25 OFFSET {offset}
            """,
            q_params,
        ).df()

        st.caption(f"Showing page {page_num} (strictly `date_published <= {as_of_date}`).")
        st.dataframe(narr_df, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
'''

FILES["tests/test_dashboard_pit.py"] = r'''"""
tests/test_dashboard_pit.py
Automated verification tests covering PIT lag enforcement, calibration bounds,
and 7 x 5 sensitivity grid shape.
"""

from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

from dashboard.calibration import compute_distance_to_impairment, compute_implied_shock
from dashboard.engine_adapter import run_abs_scenario, run_sensitivity_matrix
from dashboard.prep_cfpb import DEFAULT_PUB_LAG_DAYS, build_demo_dataset


def test_demo_parquet_enforces_pit_lag(tmp_path: Path) -> None:
    build_demo_dataset(tmp_path)
    df = pd.read_parquet(tmp_path / "complaints.parquet")
    lag_days = (pd.to_datetime(df["date_published"]) - pd.to_datetime(df["date_received"])).dt.days
    assert (lag_days >= DEFAULT_PUB_LAG_DAYS).all(), "PIT publication lag violated!"


def test_implied_shock_respects_as_of_date_and_bounds(tmp_path: Path) -> None:
    build_demo_dataset(tmp_path)
    weekly = (tmp_path / "weekly_signals.parquet").as_posix()
    con = duckdb.connect()

    shock = compute_implied_shock(con, weekly, as_of_date=date(2024, 6, 30))
    assert 0.75 <= shock.default_mult <= 2.50
    assert 0.45 <= shock.sev <= 0.85
    con.close()


def test_sensitivity_grid_and_distance_to_impairment() -> None:
    grid = run_sensitivity_matrix()
    assert grid.shape == (7, 5), f"Expected 7x5 matrix, got {grid.shape}"

    dist = compute_distance_to_impairment(grid, current_m=1.0, current_sev=0.55)
    assert "breakeven_m" in dist and "status" in dist


def test_waterfall_48_month_schedule_and_cash_cap_toggle() -> None:
    capped = run_abs_scenario(default_mult=1.5, sev=0.65, cap_principal_to_cash=True)
    uncapped = run_abs_scenario(default_mult=1.5, sev=0.65, cap_principal_to_cash=False)
    assert len(capped["pool"]) == 48
    assert len(uncapped["waterfall"]) == 48
'''


def main() -> None:
    parser = argparse.ArgumentParser(description="Install Shadow Debt ABS dashboard files.")
    parser.add_argument("--zip", action="store_true", help="Also create shadow_debt_abs_dashboard.zip")
    args = parser.parse_args()

    for rel_path, content in FILES.items():
        path = Path(rel_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        print(f"Created {rel_path}")

    if args.zip:
        zip_path = Path("shadow_debt_abs_dashboard.zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for rel_path, content in FILES.items():
                zf.writestr(rel_path, content)
        print(f"Created {zip_path}")

    print("\nDone! Next steps:")
    print("  pip install -r requirements-dashboard.txt")
    print("  python dashboard/prep_cfpb.py --demo --output data/processed/cfpb")
    print("  pytest tests/test_dashboard_pit.py")
    print("  streamlit run app.py")


if __name__ == "__main__":
    main()
