"""Shadow Credit Terminal — a Bloomberg-style dashboard for the consumer ABS
risk project.

Run:  streamlit run dashboard/app.py

Four function pages map to the project's analytical tracks:
  MACRO  — Track 1 macro + alternative-data distress panel
  LNDR   — Track 2 BNPL lender (Affirm) KPIs
  DEAL   — Anchor ABS deal capital structure and collateral
  WTRF   — Track 3 cashflow waterfall, tranche IRR/WAL, loss sensitivity
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import data_access as dat
import theme as T

st.set_page_config(
    page_title="SHADOW CREDIT TERMINAL",
    page_icon="▮",
    layout="wide",
    initial_sidebar_state="expanded",
)
st.markdown(T.GLOBAL_CSS, unsafe_allow_html=True)


# ----------------------------------------------------------------------------- helpers
def fmt_musd(x) -> str:
    try:
        return f"${float(x):,.0f}M"
    except (TypeError, ValueError):
        return "—"


def fmt_usd(x) -> str:
    try:
        return f"${float(x):,.0f}"
    except (TypeError, ValueError):
        return "—"


def fmt_pct(x, dp: int = 2) -> str:
    try:
        return f"{float(x) * 100:.{dp}f}%"
    except (TypeError, ValueError):
        return "—"


def fmt_pct_raw(x, dp: int = 2) -> str:
    """For values already expressed in percent units."""
    try:
        return f"{float(x):.{dp}f}%"
    except (TypeError, ValueError):
        return "—"


def metric_card(label: str, value: str, delta: str | None = None, up: bool = True):
    delta_html = ""
    if delta is not None:
        cls = "delta-up" if up else "delta-down"
        arrow = "▲" if up else "▼"
        delta_html = f'<div class="{cls}">{arrow} {delta}</div>'
    st.markdown(
        f'<div class="metric-card"><div class="label">{label}</div>'
        f'<div class="value">{value}</div>{delta_html}</div>',
        unsafe_allow_html=True,
    )


def panel_title(text: str):
    st.markdown(f'<div class="panel-title">{text}</div>', unsafe_allow_html=True)


def header(ticker: str, subtitle: str):
    st.markdown(
        f'<div class="term-header"><span class="ticker">{ticker}</span>'
        f'&nbsp;&nbsp;<span class="sub">{subtitle}</span></div>',
        unsafe_allow_html=True,
    )


def ticker_tape():
    """Scrolling-style summary strip of top-line project figures."""
    items = []
    macro = dat.load_macro()
    if not macro.empty:
        last = macro.iloc[-1]
        prev = macro.iloc[-2] if len(macro) > 1 else last
        d = last["distress_search_index"] - prev["distress_search_index"]
        up = d >= 0
        items.append(("DISTRESS IDX", f"{last['distress_search_index']:.2f}", d, up))
        items.append(("SAVINGS RT", f"{last['psavert']:.1f}%", last["psavert"] - prev["psavert"], last["psavert"] >= prev["psavert"]))
        items.append(("CPI YoY", fmt_pct(last["cpi_yoy"], 1), None, True))
        items.append(("CFPB CMPL", f"{int(last['cfpb_bnpl_complaints'])}", None, True))

    kpi = dat.load_lender_kpis()
    if not kpi.empty:
        lk = kpi.iloc[-1]
        items.append(("AFRM GMV", fmt_musd(lk["gmv_period_musd"]), None, True))
        items.append(("DPD 30+", fmt_pct(lk["dpd_30plus_pct"], 2), None, False))

    scen = dat.load_scenario_summary()
    if not scen.empty:
        base_a = scen[(scen["scenario"].str.contains("Base", case=False)) & (scen["tranche"] == "Class A")]
        if not base_a.empty:
            items.append(("A IRR", fmt_pct(base_a.iloc[0]["irr_annual"], 2), None, True))

    chunks = []
    for label, val, delta, up in items:
        if delta is None:
            chunks.append(f'<span class="k">{label}</span> {val}')
        else:
            cls = "up" if up else "down"
            arrow = "▲" if up else "▼"
            chunks.append(f'<span class="k">{label}</span> {val} <span class="{cls}">{arrow}{abs(delta):.2f}</span>')
    st.markdown('<div class="tape">' + "&nbsp;&nbsp;|&nbsp;&nbsp;".join(chunks) + "</div>", unsafe_allow_html=True)


def line_fig(df, x, ys, names=None, title=None, height=300, pct=False):
    fig = go.Figure()
    names = names or ys
    for y, nm in zip(ys, names):
        if y not in df.columns:
            continue
        yv = df[y] * 100 if pct else df[y]
        fig.add_trace(go.Scatter(x=df[x], y=yv, mode="lines", name=nm, line=dict(width=1.8)))
    return T.style_fig(fig, title, height)


# ----------------------------------------------------------------------------- pages
def page_macro():
    header("MACRO", "TRACK 1 · CONSUMER STRESS & ALTERNATIVE-DATA DISTRESS PANEL")
    macro = dat.load_macro()
    if macro.empty:
        st.warning("macro_features.csv not found — run src/data/harmonize.py")
        return

    last, first = macro.iloc[-1], macro.iloc[0]
    cols = st.columns(5)
    with cols[0]:
        metric_card("DISTRESS SEARCH IDX", f"{last['distress_search_index']:.2f}",
                    f"{last['distress_search_index'] - first['distress_search_index']:+.2f} vs start",
                    up=last["distress_search_index"] >= first["distress_search_index"])
    with cols[1]:
        metric_card("PERSONAL SAVINGS", fmt_pct_raw(last["psavert"], 1),
                    f"{last['psavert'] - first['psavert']:+.1f}pp", up=last["psavert"] >= first["psavert"])
    with cols[2]:
        metric_card("CPI YoY", fmt_pct(last["cpi_yoy"], 1))
    with cols[3]:
        metric_card("CONSUMER CREDIT YoY", fmt_pct(last["totalsl_yoy"], 1), up=last["totalsl_yoy"] >= 0)
    with cols[4]:
        metric_card("CFPB BNPL COMPLAINTS", f"{int(last['cfpb_bnpl_complaints']):,}")

    c1, c2 = st.columns(2)
    with c1:
        panel_title("Distress search index (z-score composite)")
        st.plotly_chart(line_fig(macro, "date", ["distress_search_index"], ["Distress idx"]),
                        width="stretch")
        panel_title("CFPB BNPL complaint flow")
        st.plotly_chart(line_fig(macro, "date", ["cfpb_bnpl_complaints", "cfpb_narrative_count"],
                                 ["Complaints", "Narratives"]), width="stretch")
    with c2:
        panel_title("Macro drivers — savings rate & real DPI")
        st.plotly_chart(line_fig(macro, "date", ["psavert"], ["Savings rate %"]), width="stretch")
        panel_title("Year-over-year inflation & credit growth")
        st.plotly_chart(line_fig(macro, "date", ["cpi_yoy", "totalsl_yoy"],
                                 ["CPI YoY", "Consumer credit YoY"], pct=True), width="stretch")

    trends = dat.load_trends()
    if not trends.empty:
        panel_title("Raw google-trends distress keywords")
        kw = [c for c in trends.columns if c != "date"]
        st.plotly_chart(line_fig(trends, "date", kw, kw, height=280), width="stretch")

    dti = dat.load_dti_summary()
    if not dti.empty:
        panel_title("Synthetic DTI → default-multiplier calibration (Track 2 link)")
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=dti["date"], y=dti["empirical_m"], name="Empirical M",
                                 mode="lines+markers", line=dict(color=T.AMBER, width=1.8)))
        fig.add_trace(go.Scatter(x=dti["date"], y=dti["predicted_m"], name="Predicted M",
                                 mode="lines+markers", line=dict(color=T.CYAN, width=1.8, dash="dash")))
        st.plotly_chart(T.style_fig(fig, height=300), width="stretch")


def page_lender():
    header("LNDR", "TRACK 2 · BNPL LENDER (AFFIRM) FUNDAMENTAL KPIs")
    kpi = dat.load_lender_kpis()
    if kpi.empty:
        st.warning("bnpl_lender_kpis.csv not found")
        return

    last = kpi.iloc[-1]
    prev = kpi.iloc[-2] if len(kpi) > 1 else last
    cols = st.columns(5)
    with cols[0]:
        d = last["gmv_period_musd"] - prev["gmv_period_musd"]
        metric_card("GMV (QTR)", fmt_musd(last["gmv_period_musd"]), f"{d:+,.0f}M QoQ", up=d >= 0)
    with cols[1]:
        metric_card("ACTIVE CONSUMERS", f"{last['active_consumers_k'] / 1000:,.1f}M")
    with cols[2]:
        metric_card("AVG ORDER VALUE", fmt_usd(last["aov_derived_usd"]))
    with cols[3]:
        d = (last["dpd_30plus_pct"] - prev["dpd_30plus_pct"]) * 100
        metric_card("DPD 30+", fmt_pct(last["dpd_30plus_pct"], 2), f"{d:+.2f}pp QoQ", up=d <= 0)
    with cols[4]:
        metric_card("LOANS HFI", fmt_musd(last["loans_hfi_musd"]))

    c1, c2 = st.columns(2)
    with c1:
        panel_title("GMV — quarterly originations")
        fig = go.Figure(go.Bar(x=kpi["period_end"], y=kpi["gmv_period_musd"], marker_color=T.AMBER))
        st.plotly_chart(T.style_fig(fig, height=300), width="stretch")
        panel_title("Provision expense & coverage")
        fig = go.Figure()
        fig.add_trace(go.Bar(x=kpi["period_end"], y=kpi["provision_period_musd"], name="Provision $M", marker_color=T.ORANGE))
        fig.add_trace(go.Scatter(x=kpi["period_end"], y=kpi["provision_to_loans_annualized"] * 100,
                                 name="Prov/loans (ann) %", yaxis="y2", line=dict(color=T.CYAN, width=1.8)))
        fig.update_layout(yaxis2=dict(overlaying="y", side="right", gridcolor=T.GRID))
        st.plotly_chart(T.style_fig(fig, height=300), width="stretch")
    with c2:
        panel_title("Delinquency aging — stacked DPD buckets")
        fig = go.Figure()
        for col, nm, color in [("dpd_30_59_pct", "30-59 DPD", T.AMBER),
                               ("dpd_60_89_pct", "60-89 DPD", T.ORANGE),
                               ("dpd_90_119_pct", "90-119 DPD", T.RED)]:
            if col in kpi.columns:
                fig.add_trace(go.Bar(x=kpi["period_end"], y=kpi[col] * 100, name=nm, marker_color=color))
        fig.update_layout(barmode="stack")
        st.plotly_chart(T.style_fig(fig, height=300), width="stretch")
        panel_title("Active consumers & transaction frequency")
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=kpi["period_end"], y=kpi["active_consumers_k"] / 1000,
                                 name="Active (M)", line=dict(color=T.AMBER, width=1.8)))
        fig.add_trace(go.Scatter(x=kpi["period_end"], y=kpi["transactions_per_active_consumer"],
                                 name="Txns/consumer", yaxis="y2", line=dict(color=T.CYAN, width=1.8)))
        fig.update_layout(yaxis2=dict(overlaying="y", side="right", gridcolor=T.GRID))
        st.plotly_chart(T.style_fig(fig, height=300), width="stretch")

    panel_title("Quarterly KPI tape")
    show = kpi[["period_end", "form", "gmv_period_musd", "active_consumers_k", "aov_derived_usd",
                "loans_hfi_musd", "dpd_30plus_pct", "provision_period_musd"]].copy()
    show["dpd_30plus_pct"] = (show["dpd_30plus_pct"] * 100).round(2)
    st.dataframe(show, width="stretch", hide_index=True)


def page_deal():
    header("DEAL", "ANCHOR ABS · EXETER AUTOMOBILE RECEIVABLES TRUST 2026-4")
    struct = dat.load_deal_structure()
    coll = dat.load_deal_collateral()
    if struct.empty:
        st.warning("anchor_deal_structure.csv not found")
        return

    total = struct["initial_principal_usd"].sum()
    cols = st.columns(5)
    with cols[0]:
        metric_card("TOTAL NOTES", fmt_musd(total / 1e6))
    with cols[1]:
        metric_card("NOTE CLASSES", f"{len(struct)}")
    with cols[2]:
        metric_card("COLLATERAL BAL", fmt_musd(float(coll.get("original_collateral_balance_usd", 0)) / 1e6))
    with cols[3]:
        metric_card("WA FICO", f"{coll.get('wa_fico', '—')}")
    with cols[4]:
        metric_card("GROSS WAC", fmt_pct_raw(coll.get("gross_wac_pct", 0), 2))

    c1, c2 = st.columns([3, 2])
    with c1:
        panel_title("Capital structure — note balance by class")
        fig = go.Figure(go.Bar(
            x=struct["note_class"], y=struct["initial_principal_usd"] / 1e6,
            marker_color=T.SERIES[: len(struct)],
            text=[f"{p/1e6:,.0f}M<br>{c:.2f}%" for p, c in zip(struct["initial_principal_usd"], struct["coupon_pct"])],
            textposition="outside"))
        st.plotly_chart(T.style_fig(fig, height=320), width="stretch")
        panel_title("Note-class terms & ratings")
        tbl = struct[["note_class", "initial_principal_usd", "coupon_pct", "accrual",
                      "rating_moodys", "rating_sp", "offered"]].copy()
        tbl["initial_principal_usd"] = (tbl["initial_principal_usd"] / 1e6).round(2)
        tbl = tbl.rename(columns={"initial_principal_usd": "bal_$M", "coupon_pct": "coupon_%"})
        st.dataframe(tbl, width="stretch", hide_index=True)
    with c2:
        panel_title("Collateral pool")
        pool_fields = [
            ("Cut-off date", coll.get("cutoff_date")),
            ("Contracts", f"{int(float(coll.get('number_of_contracts', 0))):,}"),
            ("WA orig term (mo)", coll.get("wa_original_term_months")),
            ("WAM remaining (mo)", coll.get("wam_remaining_months")),
            ("WA FICO", coll.get("wa_fico")),
            ("WA bureau score", coll.get("wa_credit_bureau_score")),
            ("Gross WAC", fmt_pct_raw(coll.get("gross_wac_pct", 0), 2)),
            ("OC initial", fmt_pct_raw(coll.get("oc_initial_pct", 0), 2)),
            ("OC target", fmt_pct_raw(coll.get("oc_target_pct_current_pool", 0), 2)),
            ("Reserve initial", fmt_pct_raw(coll.get("reserve_initial_pct_cutoff_pool", 0), 2)),
            ("Servicing fee", fmt_pct_raw(coll.get("servicing_fee_pct", 0), 2)),
            ("WA PTI", fmt_pct_raw(coll.get("wa_payment_to_income_pct", 0), 2)),
        ]
        rows = "".join(
            f'<tr><td style="color:{T.MUTED};padding:3px 8px">{k}</td>'
            f'<td style="color:{T.TEXT};text-align:right;padding:3px 8px">{v}</td></tr>'
            for k, v in pool_fields if v is not None)
        st.markdown(f'<table style="width:100%;border-collapse:collapse">{rows}</table>',
                    unsafe_allow_html=True)
        panel_title("Credit enhancement (hard CE by class)")
        ce = struct.dropna(subset=["initial_hard_ce_incl_reserve_pct"]).drop_duplicates("initial_hard_ce_incl_reserve_pct")
        fig = go.Figure(go.Bar(
            y=["Deal"], x=[float(coll.get("oc_initial_pct", 0))], orientation="h",
            name="OC", marker_color=T.AMBER))
        fig.add_trace(go.Bar(y=["Deal"], x=[float(coll.get("reserve_initial_pct_cutoff_pool", 0))],
                             orientation="h", name="Reserve", marker_color=T.CYAN))
        fig.update_layout(barmode="stack")
        st.plotly_chart(T.style_fig(fig, height=160), width="stretch")


def page_waterfall():
    header("WTRF", "TRACK 3 · CASHFLOW WATERFALL · TRANCHE IRR / WAL / LOSS")
    tr = dat.load_tranche_summary()
    cf = dat.load_waterfall_cashflows()
    scen = dat.load_scenario_summary()
    if tr.empty and cf.empty:
        st.warning("waterfall outputs not found")
        return

    if not scen.empty:
        base = scen[scen["scenario"].str.contains("Base", case=False)]
        cols = st.columns(len(base) if len(base) else 1)
        for col, (_, r) in zip(cols, base.iterrows()):
            with col:
                irr = fmt_pct(r["irr_annual"], 2) if pd.notna(r["irr_annual"]) else "—"
                wal = f"{r['wal_years']:.2f}y" if pd.notna(r["wal_years"]) else "—"
                mg = "MONEY-GOOD" if r.get("money_good") else "IMPAIRED"
                up = bool(r.get("money_good"))
                metric_card(f"{r['tranche']} · BASE", irr, f"WAL {wal} · {mg}", up=up)

    c1, c2 = st.columns(2)
    with c1:
        panel_title("Tranche balance runoff (base case)")
        if not cf.empty:
            fig = go.Figure()
            for col, nm, color in [("a_beg", "Class A", T.AMBER), ("b_beg", "Class B", T.CYAN),
                                   ("eq_beg", "Equity", T.GREEN)]:
                if col in cf.columns:
                    fig.add_trace(go.Scatter(x=cf["period"], y=cf[col] / 1e6, name=nm,
                                             mode="lines", line=dict(width=1.8, color=color)))
            fig.update_layout(xaxis_title="Period (mo)", yaxis_title="Balance $M")
            st.plotly_chart(T.style_fig(fig, height=300), width="stretch")
        panel_title("Tranche outcome summary (base)")
        if not tr.empty:
            t = tr.copy()
            for c in ["original_balance", "principal_repaid", "principal_written_down",
                      "interest_residual_paid", "ending_balance"]:
                if c in t.columns:
                    t[c] = (t[c] / 1e6).round(2)
            t["impairment_pct"] = (t["impairment_pct"] * 100).round(2)
            st.dataframe(t, width="stretch", hide_index=True)
    with c2:
        panel_title("Period cashflow allocation (base)")
        if not cf.empty:
            fig = go.Figure()
            for col, nm, color in [("a_prin", "A principal", T.AMBER), ("b_prin", "B principal", T.CYAN),
                                   ("a_int", "A interest", T.BLUE), ("b_int", "B interest", T.ORANGE),
                                   ("residual", "Equity residual", T.GREEN)]:
                if col in cf.columns:
                    fig.add_trace(go.Bar(x=cf["period"], y=cf[col] / 1e6, name=nm, marker_color=color))
            fig.update_layout(barmode="stack", xaxis_title="Period (mo)", yaxis_title="$M")
            st.plotly_chart(T.style_fig(fig, height=300), width="stretch")
        panel_title("Class B impairment sensitivity (default mult × recovery)")
        sens = dat.load_sensitivity()
        if not sens.empty:
            fig = go.Figure(go.Heatmap(
                z=sens.values * 100, x=[str(c) for c in sens.columns],
                y=[str(i) for i in sens.index], colorscale="YlOrRd",
                colorbar=dict(title="Imp %"),
                text=np.round(sens.values * 100, 1), texttemplate="%{text}", textfont=dict(size=10)))
            fig.update_layout(xaxis_title="Recovery / price", yaxis_title="Default multiplier")
            st.plotly_chart(T.style_fig(fig, height=300), width="stretch")

    if not scen.empty:
        panel_title("Scenario matrix — IRR / WAL / loss by tranche")
        s = scen[["scenario", "tranche", "M", "CDR", "irr_annual", "wal_years",
                  "total_principal_loss_pct", "money_good"]].copy()
        s["irr_annual"] = (s["irr_annual"] * 100).round(2)
        s["total_principal_loss_pct"] = (s["total_principal_loss_pct"] * 100).round(2)
        s["wal_years"] = s["wal_years"].round(2)
        s = s.rename(columns={"irr_annual": "irr_%", "total_principal_loss_pct": "loss_%"})
        st.dataframe(s, width="stretch", hide_index=True)


# ----------------------------------------------------------------------------- shell
PAGES = {
    "MACRO · Consumer stress panel": page_macro,
    "LNDR · BNPL lender KPIs": page_lender,
    "DEAL · Anchor ABS structure": page_deal,
    "WTRF · Cashflow waterfall": page_waterfall,
}

with st.sidebar:
    st.markdown(f'<div style="color:{T.AMBER};font-size:18px;font-weight:700;letter-spacing:1px">'
                f'▮ SHADOW CREDIT</div>'
                f'<div style="color:{T.MUTED};font-size:11px">CONSUMER ABS RISK TERMINAL</div><hr>',
                unsafe_allow_html=True)
    choice = st.radio("FUNCTION", list(PAGES.keys()), label_visibility="collapsed")
    st.markdown(f'<hr><div style="color:{T.MUTED};font-size:10px">'
                f'Tracks: 1 Macro · 2 Lender/DTI · 3 Waterfall<br>'
                f'Data: FRED · Google Trends · CFPB · EDGAR<br>'
                f'Anchor: Exeter Auto Receivables 2026-4</div>',
                unsafe_allow_html=True)

ticker_tape()
PAGES[choice]()
