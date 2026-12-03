"""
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
        st.sidebar.success("Engine: Live `src/models/waterfall_engine.py`")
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
        st.session_state["sev_val"] = 0.65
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

    # 0.0106 monthly = 12% CPR, the model's base case
    smm = st.sidebar.slider("Prepayment Rate (`SMM`)", 0.0050, 0.0400, 0.0106, 0.0001, format="%.4f")
    cap_principal_to_cash = st.sidebar.checkbox(
        "Cap Principal to Cash (`cap_principal_to_cash`)",
        value=True,
        help="Uncheck for exact Excel tie-out mode in months 46-48.",
    )
    recoveries_to_principal = st.sidebar.checkbox(
        "Pass recoveries to noteholders (`recoveries_to_principal`)",
        value=False,
        help="Off matches the Excel: recoveries go to Equity. On pays them to Class A, then Class B.",
    )

    scenario = run_abs_scenario(default_mult, sev, smm, cap_principal_to_cash, recoveries_to_principal)
    grid_df = run_sensitivity_matrix(smm=smm, cap_principal_to_cash=cap_principal_to_cash,
                                     recoveries_to_principal=recoveries_to_principal)
    # breakeven M at the exact slider severity, in 0.05x steps (the heat map grid is too coarse for this)
    breakeven_col = run_sensitivity_matrix(
        m_grid=[round(0.75 + 0.05 * i, 2) for i in range(36)], sev_grid=[sev], smm=smm,
        cap_principal_to_cash=cap_principal_to_cash, recoveries_to_principal=recoveries_to_principal)
    dist_info = compute_distance_to_impairment(breakeven_col, default_mult, sev)

    st.title("The Shadow Debt Ledger: Consumer ABS Risk")

    active_label, _ = classify_regime(default_mult)
    b_row = scenario["summary"][scenario["summary"]["Tranche"].str.contains("B", case=False)]
    class_b_imp = float(b_row["Impairment %"].iloc[0]) if not b_row.empty else 0.0

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Active Regime", f"{active_label} (M={default_mult:.2f}x)")
    c2.metric("CFPB Distress Z-Score", f"{implied.distress_z:+.2f} SD", f"Implied M={implied.default_mult:.2f}x")
    c3.metric("Class B Impairment %", f"{class_b_imp:.2f}%")
    c4.metric("Distance to Impairment", str(dist_info["status"]), f"Breakeven M={dist_info['breakeven_m']}")

    if scenario["source"] == "fallback" or grid_df.attrs.get("source") == "fallback":
        st.warning(
            "**Fallback waterfall in use.** The repo engine could not be imported, so these numbers come from a "
            "separate $100M example deal, not the team's $500M model. Run the app from the repo root."
        )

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
