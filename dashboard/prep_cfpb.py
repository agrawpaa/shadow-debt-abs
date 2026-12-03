"""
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
