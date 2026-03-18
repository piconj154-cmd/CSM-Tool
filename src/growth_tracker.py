"""
src/growth_tracker.py — Growth Tracker Page
============================================
Renders the full Growth Tracker module as a function called from app.py.

Entry point:
    from src.growth_tracker import render
    render(_user)

Tabs:
  📊 Overview     — KPI cards + charts + full opportunities table
  ➕ Add          — Create a new growth opportunity
  📋 Pipeline     — List existing opportunities, edit or delete them
  ⚙️ Settings     — Admin only: manage site locations
"""

from datetime import date, datetime
from typing import Optional

import pandas as pd
import plotly.express as px
import streamlit as st

from src.audit import check_rate_limit, log_action
from src.data_processing import get_client_list
from src.utils import to_csv_download
from src.growth_calc import (
    build_monthly_forecast,
    calc_annual_revenue,
    calc_forecast_revenue,
    calc_in_year_revenue,
    calc_weekly_revenue,
    recalculate,
)
from src.growth_db import (
    add_site_location,
    delete_opportunity,
    delete_site_location,
    get_all_opportunities,
    get_opportunities_for_csm,
    get_site_locations,
    init_growth_tables,
    save_opportunity,
)

# ─── Constants ────────────────────────────────────────────────────────────────

BUSINESS_TYPES = ["Sales", "Development", "Customer Support", "Tech", "Other"]

RATE_STATUSES = ["Not negotiated", "In progress", "Calculated", "Approved"]

_STATUS_COLORS = {
    "Not negotiated": "#95a5a6",
    "In progress":    "#f1c40f",
    "Calculated":     "#3498db",
    "Approved":       "#2ecc71",
}


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _get_opps(user: dict) -> pd.DataFrame:
    """Return opportunities visible to the logged-in user."""
    if user["role"] == "Admin":
        return get_all_opportunities()
    return get_opportunities_for_csm(user.get("csm_name", ""))


def _get_clients(user: dict) -> pd.DataFrame:
    """Return client list, filtered to the CSM's own clients if role=CSM."""
    clients = get_client_list()
    if user["role"] == "CSM" and user.get("csm_name"):
        clients = clients[clients["csm_owner"] == user["csm_name"]]
    return clients


def _prep(df: pd.DataFrame) -> pd.DataFrame:
    """Cast revenue/headcount columns to numeric; cast is_closed to bool."""
    for col in ["weekly_revenue", "annual_revenue", "in_year_revenue",
                "forecast_revenue", "headcount", "hours_per_week",
                "rate", "negotiation_progress"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)
    if "is_closed" in df.columns:
        df["is_closed"] = df["is_closed"].astype(bool)
    if "expected_close_date" not in df.columns:
        df["expected_close_date"] = ""
    else:
        df["expected_close_date"] = df["expected_close_date"].fillna("")
    if "forecast_revenue" not in df.columns:
        df["forecast_revenue"] = 0.0
    return df


def _biz_label(row) -> str:
    """Human-readable business type label (shows free text for 'Other')."""
    if row.get("business_type") == "Other":
        other = str(row.get("other_business_type", "")).strip()
        return f"Other: {other}" if other else "Other"
    return row.get("business_type", "")


# ─── Main entry point ─────────────────────────────────────────────────────────

def render(user: dict) -> None:
    """Render the full Growth Tracker page."""
    init_growth_tables()

    st.title("📈 Growth Tracker")
    st.markdown(
        "Track expansion opportunities, pipeline health, and projected revenue."
    )

    if user["role"] == "Admin":
        tab_ov, tab_add, tab_pipe, tab_fc, tab_cfg = st.tabs(
            ["📊 Overview", "➕ Add Opportunity", "📋 Pipeline",
             "📅 Forecast", "⚙️ Settings"]
        )
    else:
        tab_ov, tab_add, tab_pipe, tab_fc = st.tabs(
            ["📊 Overview", "➕ Add Opportunity", "📋 Pipeline", "📅 Forecast"]
        )
        tab_cfg = None

    with tab_ov:
        _render_dashboard(user)

    with tab_add:
        _render_form(user, prefill=None, form_key="gt_new")

    with tab_pipe:
        _render_pipeline(user)

    with tab_fc:
        _render_forecast(user)

    if tab_cfg is not None:
        with tab_cfg:
            _render_settings()


# ─── Dashboard ────────────────────────────────────────────────────────────────

def _render_dashboard(user: dict) -> None:
    df = _prep(_get_opps(user))

    if df.empty:
        st.info(
            "No growth opportunities yet. "
            "Open the **Add Opportunity** tab to create one."
        )
        return

    # ── Inline filters ────────────────────────────────────────────────────────
    with st.expander("🔍 Filters", expanded=False):
        fc1, fc2, fc3 = st.columns(3)
        with fc1:
            csm_opts = ["All"] + sorted(df["csm"].dropna().unique().tolist())
            f_csm = st.selectbox("CSM", csm_opts, key="gt_ov_csm")
        with fc2:
            type_opts = ["All"] + sorted(df["business_type"].dropna().unique().tolist())
            f_type = st.selectbox("Business Type", type_opts, key="gt_ov_type")
        with fc3:
            stat_opts = ["All", "Open", "Closed"]
            f_stat = st.selectbox("Status", stat_opts, key="gt_ov_stat")

    if f_csm  != "All": df = df[df["csm"] == f_csm]
    if f_type != "All": df = df[df["business_type"] == f_type]
    if f_stat == "Open":   df = df[~df["is_closed"]]
    if f_stat == "Closed": df = df[df["is_closed"]]

    if df.empty:
        st.warning("No data matches the current filters.")
        return

    closed_df = df[df["is_closed"]]
    open_df   = df[~df["is_closed"]]

    # ── KPI cards ─────────────────────────────────────────────────────────────
    st.markdown("### Key Metrics")
    k1, k2, k3, k4, k5, k6 = st.columns(6)
    k1.metric("Total Pipeline",   f"${df['annual_revenue'].sum():,.0f}")
    k2.metric("Closed Revenue",   f"${closed_df['annual_revenue'].sum():,.0f}")
    k3.metric("Open Pipeline",    f"${open_df['annual_revenue'].sum():,.0f}")
    k4.metric("In-Year Estimate", f"${df['in_year_revenue'].sum():,.0f}")
    k5.metric("Avg Deal Size",    f"${df['annual_revenue'].mean():,.0f}")
    k6.metric("Total Headcount",  f"{int(df['headcount'].sum()):,}")

    if df["annual_revenue"].sum() == 0:
        st.caption(
            "ℹ️ Revenue shows $0 because no hourly rates have been entered yet. "
            "Add a rate in the opportunity form to see revenue projections."
        )

    st.markdown("---")

    # ── Charts — row 1 ────────────────────────────────────────────────────────
    c1, c2 = st.columns(2)

    with c1:
        st.subheader("Annual Revenue by Client")
        rev_c = (df.groupby("client_name")["annual_revenue"]
                 .sum().reset_index()
                 .sort_values("annual_revenue"))
        fig = px.bar(rev_c, x="annual_revenue", y="client_name", orientation="h",
                     labels={"annual_revenue": "Annual Revenue ($)", "client_name": ""},
                     color_discrete_sequence=["#3498db"])
        fig.update_layout(height=320, margin=dict(l=10, r=10, t=30, b=10))
        st.plotly_chart(fig, use_container_width=True)

    with c2:
        st.subheader("Revenue by Business Type")
        rev_t = (df.groupby("business_type")["annual_revenue"]
                 .sum().reset_index()
                 .sort_values("annual_revenue"))
        fig = px.bar(rev_t, x="annual_revenue", y="business_type", orientation="h",
                     labels={"annual_revenue": "Annual Revenue ($)", "business_type": ""},
                     color_discrete_sequence=["#9b59b6"])
        fig.update_layout(height=320, margin=dict(l=10, r=10, t=30, b=10))
        st.plotly_chart(fig, use_container_width=True)

    # ── Charts — row 2 ────────────────────────────────────────────────────────
    c3, c4 = st.columns(2)

    with c3:
        st.subheader("Pipeline by Rate Status")
        sc = df["rate_status"].value_counts().reset_index()
        sc.columns = ["status", "count"]
        fig = px.pie(sc, names="status", values="count",
                     color="status", color_discrete_map=_STATUS_COLORS, hole=0.4)
        fig.update_layout(height=300, margin=dict(l=10, r=10, t=10, b=10))
        st.plotly_chart(fig, use_container_width=True)

    with c4:
        st.subheader("Revenue by Site Location")
        rev_s = (df[df["site_location"].str.strip() != ""]
                 .groupby("site_location")["annual_revenue"]
                 .sum().reset_index()
                 .sort_values("annual_revenue"))
        if not rev_s.empty:
            fig = px.bar(rev_s, x="annual_revenue", y="site_location", orientation="h",
                         labels={"annual_revenue": "Annual Revenue ($)", "site_location": ""},
                         color_discrete_sequence=["#e67e22"])
            fig.update_layout(height=300, margin=dict(l=10, r=10, t=30, b=10))
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("No site location data available.")

    # ── Closed vs Open ────────────────────────────────────────────────────────
    st.subheader("Closed vs Open Revenue")
    co = pd.DataFrame({
        "Status":  ["Closed", "Open"],
        "Revenue": [closed_df["annual_revenue"].sum(), open_df["annual_revenue"].sum()],
    })
    fig = px.bar(co, x="Status", y="Revenue",
                 color="Status",
                 color_discrete_map={"Closed": "#2ecc71", "Open": "#e74c3c"},
                 labels={"Revenue": "Annual Revenue ($)"},
                 text_auto=".3s")
    fig.update_layout(showlegend=False, height=280,
                      margin=dict(l=10, r=10, t=30, b=10))
    st.plotly_chart(fig, use_container_width=True)

    # ── Full table ────────────────────────────────────────────────────────────
    st.markdown("---")
    st.subheader("All Opportunities")
    _render_table(df, dl_key="gt_ov_dl")


# ─── Opportunities table ──────────────────────────────────────────────────────

def _render_table(df: pd.DataFrame, dl_key: str = "gt_dl") -> None:
    """Display opportunities as a styled DataFrame with a CSV download button."""
    if df.empty:
        st.info("No opportunities to display.")
        return

    df = df.copy().reset_index(drop=True)

    display = pd.DataFrame({
        "ID":           df["id"],
        "Client":       df["client_name"],
        "CSM":          df["csm"],
        "Type":         df.apply(_biz_label, axis=1),
        "HC":           df["headcount"].astype(int),
        "Hrs/Wk":       df["hours_per_week"].apply(lambda v: f"{v:.1f}"),
        "Site":         df["site_location"],
        "Rate Status":  df["rate_status"],
        "Progress":     df["negotiation_progress"].apply(lambda v: f"{int(v)}%"),
        "Exp. Close":   df["expected_close_date"].apply(
                            lambda v: str(v)[:10] if v else "—"
                        ),
        "Closed":       df["is_closed"].apply(lambda v: "✅ Yes" if v else "🔄 Open"),
        "Weekly Rev":   df["weekly_revenue"].apply(lambda v: f"${v:,.0f}"),
        "Annual Rev":   df["annual_revenue"].apply(lambda v: f"${v:,.0f}"),
        "In-Year Est":  df["in_year_revenue"].apply(lambda v: f"${v:,.0f}"),
        "Forecast Rev": df["forecast_revenue"].apply(lambda v: f"${v:,.0f}"),
        "Updated":      df["updated_at"].apply(lambda v: str(v)[:10]),
    })

    def _row_color(row):
        # Green tint for closed deals, yellow for high-progress open deals
        if row["Closed"] == "✅ Yes":
            return ["background-color: #d5f5e3"] * len(row)
        prog = int(str(row["Progress"]).replace("%", "") or 0)
        if prog >= 75:
            return ["background-color: #fef9e7"] * len(row)
        return [""] * len(row)

    st.dataframe(
        display.style.apply(_row_color, axis=1),
        use_container_width=True,
        height=400,
    )
    st.download_button(
        "⬇ Download CSV",
        data=to_csv_download(display),
        file_name=f"growth_opportunities_{date.today().strftime('%Y%m%d')}.csv",
        mime="text/csv",
        key=dl_key,
    )


# ─── Add / Edit form ──────────────────────────────────────────────────────────

def _render_form(user: dict, prefill: Optional[dict], form_key: str) -> None:
    """
    Render the create/edit form.

    prefill: dict of existing opportunity values for editing, or None for new.
    form_key: unique prefix for all widget keys (avoids DuplicateWidgetID when
              both the Add tab and the Pipeline tab render forms simultaneously).
    """
    clients_df     = _get_clients(user)
    client_names   = sorted(clients_df["client_name"].dropna().unique().tolist())
    site_locations = get_site_locations()

    if not client_names:
        st.warning(
            "No clients available. "
            "Ask your admin to upload a client mapping first."
        )
        return

    is_edit = bool(prefill and prefill.get("id"))
    st.subheader("✏️ Edit Opportunity" if is_edit else "➕ New Opportunity")

    # ── Client selectbox OUTSIDE the form so CSM auto-fills on change ─────────
    default_idx = 0
    if prefill and prefill.get("client_name") in client_names:
        default_idx = client_names.index(prefill["client_name"])

    sel_col1, sel_col2 = st.columns(2)
    with sel_col1:
        selected_client = st.selectbox(
            "Client", client_names, index=default_idx, key=f"{form_key}_client"
        )
    with sel_col2:
        csm_row  = clients_df[clients_df["client_name"] == selected_client]
        auto_csm = (
            csm_row["csm_owner"].iloc[0]
            if not csm_row.empty
            else user.get("csm_name", "")
        )
        # Force-update session state so the display refreshes when the client
        # changes. Without this, st.text_input ignores value= after first render
        # and stays locked on the initial CSM name.
        st.session_state[f"{form_key}_csm_display"] = auto_csm
        st.text_input("Assigned CSM", disabled=True,
                      key=f"{form_key}_csm_display")

    # ── Form fields ────────────────────────────────────────────────────────────
    with st.form(f"{form_key}_form"):

        st.markdown("**Business Type**")
        bt_c1, bt_c2 = st.columns(2)
        with bt_c1:
            default_bt = prefill.get("business_type", "Sales") if prefill else "Sales"
            if default_bt not in BUSINESS_TYPES:
                default_bt = "Other"
            biz_type = st.selectbox(
                "Business Type", BUSINESS_TYPES,
                index=BUSINESS_TYPES.index(default_bt),
                key=f"{form_key}_biztype",
            )
        with bt_c2:
            other_bt = st.text_input(
                "Specify (if Other)",
                value=prefill.get("other_business_type", "") if prefill else "",
                key=f"{form_key}_other_bt",
                help="Only used when Business Type is 'Other'.",
            )

        st.markdown("---")
        st.markdown("**Staffing**")

        s1, s2, s3 = st.columns(3)
        with s1:
            headcount = st.number_input(
                "Headcount (HC)", min_value=0, max_value=10000,
                value=int(prefill.get("headcount", 0) or 0) if prefill else 0,
                key=f"{form_key}_hc",
            )
        with s2:
            hours_pw = st.number_input(
                "Hours per Week", min_value=0.0, max_value=168.0, step=0.5,
                value=float(prefill.get("hours_per_week", 40) or 40) if prefill else 40.0,
                key=f"{form_key}_hrs",
            )
        with s3:
            site_default = (
                prefill.get("site_location", site_locations[0] if site_locations else "")
                if prefill else (site_locations[0] if site_locations else "")
            )
            site_opts  = site_locations if site_locations else ["—"]
            site_idx   = site_opts.index(site_default) if site_default in site_opts else 0
            site = st.selectbox(
                "Site Location", site_opts, index=site_idx,
                key=f"{form_key}_site",
            )

        st.markdown("---")
        st.markdown("**Commercial**")

        cm1, cm2, cm3 = st.columns(3)
        with cm1:
            default_rs = prefill.get("rate_status", "Not negotiated") if prefill else "Not negotiated"
            rs_idx = RATE_STATUSES.index(default_rs) if default_rs in RATE_STATUSES else 0
            rate_status = st.selectbox(
                "Rate Status", RATE_STATUSES, index=rs_idx,
                key=f"{form_key}_ratestatus",
            )
        with cm2:
            rate = st.number_input(
                "Hourly Rate ($)", min_value=0.0, step=0.50,
                value=float(prefill.get("rate", 0) or 0) if prefill else 0.0,
                key=f"{form_key}_rate",
                help="Leave 0 if rate not yet agreed. Revenue requires a rate.",
            )
        with cm3:
            neg_prog = st.slider(
                "Negotiation Progress (%)", 0, 100,
                value=int(prefill.get("negotiation_progress", 0) or 0) if prefill else 0,
                key=f"{form_key}_progress",
            )

        is_closed = st.checkbox(
            "Mark as Closed (deal confirmed)",
            value=bool(prefill.get("is_closed", False)) if prefill else False,
            key=f"{form_key}_closed",
        )

        # Expected close date — optional but required for Forecast tab
        ecd_raw = (prefill.get("expected_close_date") or "") if prefill else ""
        try:
            ecd_default = date.fromisoformat(str(ecd_raw).strip()) if ecd_raw else None
        except ValueError:
            ecd_default = None

        expected_close = st.date_input(
            "Expected Close Date",
            value=ecd_default,
            min_value=date(date.today().year, 1, 1),
            max_value=date(date.today().year + 3, 12, 31),
            key=f"{form_key}_ecd",
            help=(
                "The date you expect this deal to be confirmed. "
                "Used in the Forecast tab for date-aware revenue projections. "
                "Leave blank / clear if unknown."
            ),
        )
        # st.date_input returns date or None (when cleared)
        ecd_str = expected_close.isoformat() if expected_close else ""

        # ── Revenue preview ────────────────────────────────────────────────────
        st.markdown("---")
        st.markdown("**Revenue Preview** *(calculated from values above)*")

        prev_weekly   = calc_weekly_revenue(headcount, hours_pw, rate)
        prev_annual   = calc_annual_revenue(prev_weekly)
        prev_in_year  = calc_in_year_revenue(prev_annual, is_closed, neg_prog)
        prev_forecast = calc_forecast_revenue(prev_annual, is_closed, neg_prog, ecd_str or None)

        rv1, rv2, rv3, rv4 = st.columns(4)
        rv1.metric("Weekly Revenue",   f"${prev_weekly:,.0f}")
        rv2.metric("Annual Revenue",   f"${prev_annual:,.0f}")
        rv3.metric("In-Year Estimate", f"${prev_in_year:,.0f}")
        rv4.metric("Forecast Rev",     f"${prev_forecast:,.0f}",
                   help="Date-aware estimate: revenue from expected close date to Dec 31.")

        if rate == 0:
            st.caption(
                "ℹ️ Revenue is $0 because no rate is set. "
                "Enter an hourly rate to see projections."
            )
        if not ecd_str and not is_closed:
            st.caption(
                "ℹ️ Forecast Revenue is $0 because no Expected Close Date is set. "
                "Add a close date to see date-aware projections."
            )

        save_btn = st.form_submit_button(
            "💾 Save Changes" if is_edit else "➕ Create Opportunity",
            type="primary", use_container_width=True,
        )

    # ── Handle submission ──────────────────────────────────────────────────────
    if save_btn:
        if not check_rate_limit():
            st.error("⚠️ Too many submissions. Please wait a moment.")
            return

        record = {
            "client_name":          selected_client,
            "csm":                  auto_csm,
            "business_type":        biz_type,
            "other_business_type":  other_bt if biz_type == "Other" else "",
            "headcount":            headcount,
            "hours_per_week":       hours_pw,
            "site_location":        site,
            "rate_status":          rate_status,
            "negotiation_progress": neg_prog,
            "rate":                 rate,
            "is_closed":            1 if is_closed else 0,
            "expected_close_date":  ecd_str,
        }
        if is_edit:
            record["id"] = prefill["id"]

        record  = recalculate(record)
        opp_id  = save_opportunity(record)
        action  = "growth_update" if is_edit else "growth_create"
        log_action(
            user["username"], user["role"], action,
            f"client={selected_client} id={opp_id}",
        )

        st.success(
            f"✅ Opportunity {'updated' if is_edit else 'created'} "
            f"(ID: {opp_id}, Annual: ${record['annual_revenue']:,.0f})"
        )
        st.session_state.pop("gt_edit_id", None)
        st.rerun()


# ─── Pipeline tab ─────────────────────────────────────────────────────────────

def _render_pipeline(user: dict) -> None:
    """List all opportunities with inline edit and delete."""
    df = _prep(_get_opps(user))

    if df.empty:
        st.info("No opportunities yet. Use the **Add Opportunity** tab to create one.")
        return

    _render_table(df, dl_key="gt_pipe_dl")
    st.markdown("---")
    st.subheader("Edit or Delete")

    opp_labels = {
        int(row["id"]): (
            f"ID {int(row['id'])} — {row['client_name']} · {_biz_label(row)} · "
            f"${row['annual_revenue']:,.0f}/yr · "
            f"{'✅ Closed' if row['is_closed'] else '🔄 Open'}"
        )
        for _, row in df.iterrows()
    }

    selected_id = st.selectbox(
        "Select opportunity to edit or delete",
        options=list(opp_labels.keys()),
        format_func=lambda x: opp_labels[x],
        key="gt_pipe_select",
    )

    if selected_id is not None:
        row_data = df[df["id"] == selected_id].iloc[0].to_dict()

        e_col, d_col = st.columns([4, 1])
        with e_col:
            if st.button("✏️ Load into edit form below", use_container_width=True):
                st.session_state["gt_edit_id"] = selected_id
                st.rerun()
        with d_col:
            if st.button("🗑 Delete", type="secondary", use_container_width=True):
                delete_opportunity(selected_id)
                log_action(
                    user["username"], user["role"],
                    "growth_delete",
                    f"id={selected_id} client={row_data.get('client_name', '')}",
                )
                st.success(f"Opportunity ID {selected_id} deleted.")
                st.session_state.pop("gt_edit_id", None)
                st.rerun()

    # Show edit form inline when an opportunity is selected for editing
    if st.session_state.get("gt_edit_id"):
        edit_data = df[df["id"] == st.session_state["gt_edit_id"]]
        if not edit_data.empty:
            st.markdown("---")
            _render_form(user, prefill=edit_data.iloc[0].to_dict(), form_key="gt_edit")
        else:
            st.session_state.pop("gt_edit_id", None)


# ─── Forecast tab ─────────────────────────────────────────────────────────────

def _render_forecast(user: dict) -> None:
    """
    Date-aware revenue forecast using expected close dates.

    Sections:
      1. KPI cards — total forecast, confirmed, weighted pipeline, coverage %
      2. Monthly forecast chart — stacked confirmed + weighted bars
      3. Close date timeline — scatter of deals by expected close vs annual rev
      4. Quarterly breakdown table
    """
    df = _prep(_get_opps(user))

    if df.empty:
        st.info(
            "No growth opportunities yet. "
            "Open the **Add Opportunity** tab to create one."
        )
        return

    # Only include deals that have either a close date or are already closed
    forecastable = df[df["is_closed"] | (df["expected_close_date"].str.strip() != "")]
    no_date      = df[~df["is_closed"] & (df["expected_close_date"].str.strip() == "")]

    if no_date.shape[0] > 0:
        st.info(
            f"ℹ️ **{no_date.shape[0]} open deal(s)** have no Expected Close Date "
            "and are excluded from forecast projections. "
            "Edit them in the Pipeline tab to add a close date."
        )

    # ── KPI cards ─────────────────────────────────────────────────────────────
    st.markdown("### Forecast Summary")

    closed_df = forecastable[forecastable["is_closed"]]
    open_df   = forecastable[~forecastable["is_closed"]]

    total_forecast  = forecastable["forecast_revenue"].sum()
    confirmed_fc    = closed_df["forecast_revenue"].sum()
    weighted_fc     = open_df["forecast_revenue"].sum()
    total_annual    = forecastable["annual_revenue"].sum()
    coverage_pct    = (total_forecast / total_annual * 100) if total_annual > 0 else 0

    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Total Forecast",       f"${total_forecast:,.0f}",
              help="Confirmed + probability-weighted open deals, to Dec 31")
    k2.metric("Confirmed Revenue",    f"${confirmed_fc:,.0f}",
              help="Closed deals only — revenue from close date to Dec 31")
    k3.metric("Weighted Pipeline",    f"${weighted_fc:,.0f}",
              help="Open deals weighted by negotiation probability × time to Dec 31")
    k4.metric("Total Annual Value",   f"${total_annual:,.0f}",
              help="Full annual value of all forecastable opportunities")
    k5.metric("Coverage %",           f"{coverage_pct:.1f}%",
              help="Forecast / Annual Value — how much of the full value lands this year")

    st.markdown("---")

    if forecastable.empty:
        st.warning("No forecastable deals found after applying filters.")
        return

    # ── Monthly forecast chart ────────────────────────────────────────────────
    records  = forecastable.to_dict("records")
    fc_df    = build_monthly_forecast(records)

    if not fc_df.empty and fc_df["total_rev"].sum() > 0:
        st.subheader("Monthly Revenue Forecast")
        st.caption(
            "Confirmed (closed deals) stacked with probability-weighted pipeline "
            "for each remaining month of the year."
        )

        # Melt into long form for a stacked bar
        plot_df = fc_df.rename(columns={
            "confirmed_rev": "Confirmed",
            "weighted_rev":  "Weighted Pipeline",
        })
        plot_long = plot_df[["month", "Confirmed", "Weighted Pipeline"]].melt(
            id_vars="month", var_name="Category", value_name="Revenue"
        )

        fig = px.bar(
            plot_long,
            x="month",
            y="Revenue",
            color="Category",
            barmode="stack",
            color_discrete_map={
                "Confirmed":          "#2ecc71",
                "Weighted Pipeline":  "#3498db",
            },
            labels={"Revenue": "Revenue ($)", "month": "Month"},
            text_auto=".3s",
        )
        fig.update_layout(
            height=360,
            margin=dict(l=10, r=10, t=30, b=10),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        )
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info(
            "Monthly forecast is empty. "
            "Make sure opportunities have an Expected Close Date and an Hourly Rate set."
        )

    st.markdown("---")

    # ── Close date timeline ───────────────────────────────────────────────────
    st.subheader("Close Date Timeline")
    st.caption("Each bubble is an opportunity sized by annual revenue.")

    timeline_df = forecastable[forecastable["expected_close_date"].str.strip() != ""].copy()

    if not timeline_df.empty:
        timeline_df["close_dt"] = pd.to_datetime(
            timeline_df["expected_close_date"], errors="coerce"
        )
        timeline_df = timeline_df.dropna(subset=["close_dt"])
        timeline_df["Status"] = timeline_df["is_closed"].apply(
            lambda v: "Closed" if v else "Open"
        )
        timeline_df["label"] = (
            timeline_df["client_name"]
            + " · "
            + timeline_df["negotiation_progress"].astype(int).astype(str)
            + "%"
        )

        fig = px.scatter(
            timeline_df,
            x="close_dt",
            y="annual_revenue",
            color="Status",
            size="annual_revenue",
            size_max=40,
            hover_name="label",
            hover_data={
                "csm":                   True,
                "negotiation_progress":  True,
                "forecast_revenue":      ":.0f",
                "close_dt":              False,
                "annual_revenue":        False,
                "Status":                False,
            },
            color_discrete_map={"Closed": "#2ecc71", "Open": "#e74c3c"},
            labels={
                "close_dt":     "Expected Close Date",
                "annual_revenue": "Annual Revenue ($)",
            },
        )
        fig.update_layout(
            height=360,
            margin=dict(l=10, r=10, t=30, b=10),
            legend=dict(orientation="h", yanchor="bottom", y=1.02),
        )
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("No opportunities with an Expected Close Date set.")

    st.markdown("---")

    # ── Quarterly breakdown ───────────────────────────────────────────────────
    st.subheader("Quarterly Breakdown")

    if not fc_df.empty:
        fc_df["quarter"] = fc_df["month"].apply(
            lambda m: f"Q{(int(m[5:7]) - 1) // 3 + 1} {m[:4]}"
        )
        qtrs = (
            fc_df.groupby("quarter")[["confirmed_rev", "weighted_rev", "total_rev"]]
            .sum()
            .reset_index()
        )
        qtrs.columns = ["Quarter", "Confirmed ($)", "Weighted Pipeline ($)", "Total Forecast ($)"]
        qtrs_raw = qtrs.copy()  # keep numeric version for CSV
        for col in ["Confirmed ($)", "Weighted Pipeline ($)", "Total Forecast ($)"]:
            qtrs[col] = qtrs[col].apply(lambda v: f"${v:,.0f}")

        st.dataframe(qtrs, use_container_width=True, hide_index=True)
        st.download_button(
            "⬇ Download Forecast CSV",
            data=to_csv_download(qtrs_raw),
            file_name=f"growth_forecast_{date.today().strftime('%Y%m%d')}.csv",
            mime="text/csv",
            key="gt_fc_dl",
        )
    else:
        st.info("No quarterly data to display.")


# ─── Admin settings tab ───────────────────────────────────────────────────────

def _render_settings() -> None:
    """Admin-only: manage site locations."""
    st.subheader("Site Locations")
    st.markdown(
        "These feed the Site Location dropdown in the opportunity form. "
        "Add locations that match where your clients operate."
    )

    locations = get_site_locations()

    lc1, lc2 = st.columns(2)

    with lc1:
        st.markdown("**Current Locations**")
        if locations:
            for loc in locations:
                st.markdown(f"- {loc}")
        else:
            st.info("No locations added yet.")

    with lc2:
        st.markdown("**Add Location**")
        with st.form("gt_add_loc"):
            new_loc = st.text_input("Location name", key="gt_new_loc_input")
            if st.form_submit_button("➕ Add", type="primary"):
                if new_loc.strip():
                    add_site_location(new_loc.strip())
                    st.success(f"'{new_loc.strip()}' added.")
                    st.rerun()
                else:
                    st.error("Please enter a location name.")

        if locations:
            st.markdown("**Remove Location**")
            with st.form("gt_del_loc"):
                del_loc = st.selectbox("Select to remove", locations, key="gt_del_loc_sel")
                if st.form_submit_button("🗑 Remove", type="secondary"):
                    delete_site_location(del_loc)
                    st.success(f"'{del_loc}' removed.")
                    st.rerun()
