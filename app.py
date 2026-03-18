"""
app.py — CSM Tooling Dashboard
================================
WHAT CHANGED from the original version:
  - Three operating MODES selectable from the sidebar:
      📊 Dashboard   — the main analytics view (updated metrics/labels)
      ✏️ CSM Input   — form for CSMs to submit/update client data
      ⚙️ Admin       — upload the client-CSM mapping file

  - Metric "Usage" renamed to "Utilization" throughout the dashboard.

  - Engagement displayed as High/Medium/Low (not a raw number).
  - Executive Support displayed as Strong/Medium/Weak.
  - AI Discussion displayed as "Yes — Implementing" / "Exploring" / "No"
    and drives the new AI Implementation Risk signal in the renewal model.

  - Two data modes:
      Demo mode  → reads data/sample_data.csv (no setup needed)
      Live mode  → reads data/admin_mapping.csv + data/submissions.db

  The app switches to Live mode automatically once an admin uploads a mapping.

HOW TO RUN:
  streamlit run app.py
"""

import datetime
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from src.data_processing import (
    ADMIN_MAPPING_PATH,
    CSM_SUBMITTED_COLS,
    SAMPLE_DATA_PATH,
    enrich_all,
    fill_missing_csm_data,
    get_client_list,
    get_filter_options,
    load_data,
    prepare_data,
)
from src.database import (
    get_latest_for_client,
    get_latest_submissions,
    get_submission_history,
    save_submission,
)
from src.pdf_report import generate_pdf_report
from src.utils import (
    AI_DISCUSSION_LABELS,
    ENGAGEMENT_LABELS,
    EXEC_SUPPORT_LABELS,
    HEALTH_COLORS,
    HEALTH_EMOJI,
    ONBOARDING_LABELS,
    RISK_COLORS,
    RISK_EMOJI,
    SENTIMENT_LABELS,
    ai_risk_note,
    days_label,
    fmt_currency,
    fmt_field,
    fmt_pct,
    fmt_score,
    recommended_actions,
    to_csv_download,
)
from src.auth import (
    change_password,
    create_user,
    delete_user,
    get_all_users,
    init_users_table,
    verify_login,
)
from src.audit import check_rate_limit, get_recent_logs, log_action

# ─── Page config ──────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="CSM Tooling Dashboard",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ══════════════════════════════════════════════════════════════════════════════
#  LOGIN PAGE
# ══════════════════════════════════════════════════════════════════════════════

def _show_login_page() -> None:
    """
    Render the login screen and block all other content.

    Brute-force protection: 5 consecutive failed attempts locks the session.
    The user must refresh the browser tab to reset the counter.
    """
    # Hide the sidebar on the login screen — nothing to show without auth
    st.markdown(
        "<style>section[data-testid='stSidebar']{display:none}</style>",
        unsafe_allow_html=True,
    )

    _, col, _ = st.columns([1, 1.2, 1])
    with col:
        st.markdown("<br><br>", unsafe_allow_html=True)
        st.markdown("## 📊 CSM Tooling Dashboard")
        st.markdown("*Internal customer success platform*")
        st.markdown("---")

        # Use st.form so Enter key submits the form
        with st.form("login_form"):
            st.subheader("Sign In")
            username  = st.text_input("Username")
            password  = st.text_input("Password", type="password")
            submitted = st.form_submit_button(
                "Sign In", type="primary", use_container_width=True
            )

        # Handle submission outside the form context
        if submitted:
            attempts = st.session_state.get("login_attempts", 0)
            if attempts >= 5:
                st.error("Too many failed attempts. Refresh the page to try again.")
            elif not username or not password:
                st.warning("Please enter both username and password.")
            else:
                user = verify_login(username, password)
                if user:
                    # Successful login — store user in session and redirect
                    st.session_state["logged_in"]     = True
                    st.session_state["user"]          = user
                    st.session_state["login_attempts"] = 0
                    log_action(user["username"], user["role"], "login")
                    st.rerun()
                else:
                    # Failed login — increment counter and warn
                    st.session_state["login_attempts"] = attempts + 1
                    remaining = max(0, 5 - st.session_state["login_attempts"])
                    st.error(
                        f"Invalid username or password. "
                        f"{remaining} attempt(s) remaining before lockout."
                    )

        st.markdown("---")
        st.caption("Contact your administrator if you need access.")


# ══════════════════════════════════════════════════════════════════════════════
#  AUTH GATE — nothing renders past this point without a valid session
# ══════════════════════════════════════════════════════════════════════════════

# Ensure the users table and default admin exist before showing the login form
init_users_table()

if not st.session_state.get("logged_in"):
    _show_login_page()
    st.stop()   # halt script execution — no page content leaks through

# Shortcut for the logged-in user dict — available to all page blocks below
_user = st.session_state["user"]


# ══════════════════════════════════════════════════════════════════════════════
#  DATA HELPERS
# ══════════════════════════════════════════════════════════════════════════════

@st.cache_data(ttl=300)   # cache CSV reads for 5 min max; SQLite is never cached
def _load_file(path_str: str) -> pd.DataFrame:
    """
    Cache CSV file reads to avoid re-reading disk on every Streamlit rerun.

    TTL = 300 s (5 minutes): even without an explicit cache clear, stale CSV
    data expires automatically. The Admin page calls _load_file.clear()
    immediately after saving a new mapping so it never waits for the TTL.

    SQLite data (get_latest_submissions) is intentionally NOT cached —
    it must be read fresh on every render to reflect the latest CSM submissions.
    """
    return load_data(path_str)


def get_dashboard_data() -> pd.DataFrame:
    """
    Build the fully enriched DataFrame for the dashboard.

    Live mode  (admin_mapping.csv exists):
      Load admin mapping + latest CSM submissions from DB → merge → enrich.

    Demo mode  (no admin_mapping.csv):
      Load sample_data.csv as the base, then overlay any real CSM submissions
      from the DB on top of it.  This means:
        - Clients with a DB submission → their submitted values replace the
          sample values, so the dashboard reflects what the CSM actually typed.
        - Clients with no submission → sample_data values are kept as-is.

      We use DataFrame.update() instead of a merge to avoid column name
      conflicts (_x/_y suffixes) that would break the scoring pipeline.
    """
    if ADMIN_MAPPING_PATH.exists():
        admin_df       = _load_file(str(ADMIN_MAPPING_PATH))
        submissions_df = get_latest_submissions()
        return prepare_data(admin_df, submissions_df)
    else:
        raw  = _load_file(str(SAMPLE_DATA_PATH)).copy()
        subs = get_latest_submissions()

        if not subs.empty:
            # Columns we want to overwrite in the sample data with real submissions.
            # Exclude client_name — it's the join key, not a value to overwrite.
            overlay_cols = [
                c for c in CSM_SUBMITTED_COLS
                if c != "client_name" and c in subs.columns and c in raw.columns
            ]
            # Index both on client_name so .update() aligns rows correctly.
            # Only rows/columns present in subs are changed; everything else is
            # left untouched — sample values remain for non-submitted clients.
            raw = raw.set_index("client_name")
            subs = subs.set_index("client_name")
            raw.update(subs[overlay_cols])
            raw = raw.reset_index()

        return enrich_all(fill_missing_csm_data(raw))


# ══════════════════════════════════════════════════════════════════════════════
#  SIDEBAR — Mode selector and filters
# ══════════════════════════════════════════════════════════════════════════════

with st.sidebar:
    # ── Logged-in user info ───────────────────────────────────────────────
    st.markdown("## 📊 CSM Tooling")
    st.markdown("---")

    role_badge = "🔴 Admin" if _user["role"] == "Admin" else "🔵 CSM"
    st.markdown(f"**{_user['username']}**  \n{role_badge}")

    # Logout clears the entire session so no stale state leaks to the next user
    if st.button("🚪 Logout", use_container_width=True):
        log_action(_user["username"], _user["role"], "logout")
        st.session_state.clear()
        st.rerun()

    with st.expander("🔑 Change Password"):
        with st.form("change_pw_form"):
            current_pw  = st.text_input("Current password",  type="password")
            new_pw      = st.text_input("New password",      type="password")
            confirm_pw  = st.text_input("Confirm new password", type="password")
            save_pw = st.form_submit_button("Update Password", use_container_width=True)

        if save_pw:
            if not verify_login(_user["username"], current_pw):
                st.error("Current password is incorrect.")
            elif len(new_pw) < 6:
                st.error("New password must be at least 6 characters.")
            elif new_pw != confirm_pw:
                st.error("Passwords do not match.")
            else:
                change_password(_user["username"], new_pw)
                log_action(_user["username"], _user["role"], "change_password")
                st.success("Password updated.")

    st.markdown("---")

    # ── Role-based navigation ─────────────────────────────────────────────
    # Admins see all pages including Admin panel.
    # CSMs see Dashboard, CSM Input, and Growth Tracker.
    nav_options = (
        ["📊 Dashboard", "✏️ CSM Input", "📈 Growth Tracker", "⚙️ Admin"]
        if _user["role"] == "Admin"
        else ["📊 Dashboard", "✏️ CSM Input", "📈 Growth Tracker"]
    )
    mode = st.radio("Navigation", nav_options, label_visibility="collapsed")

    st.markdown("---")

    # Filters are only relevant in Dashboard mode
    if mode == "📊 Dashboard":
        df_raw = get_dashboard_data()

        # CSMs are silently restricted to their own accounts at the data level —
        # they can't see or filter to other CSMs' clients.
        if _user["role"] == "CSM" and _user.get("csm_name"):
            df_raw = df_raw[df_raw["csm_owner"] == _user["csm_name"]]

        opts = get_filter_options(df_raw)

        st.markdown("### Filters")

        # ── "All" helper — selecting "All" (or leaving empty) shows everything ──
        def _ms(label, options, key):
            """Multiselect that treats 'All' as a select-all shortcut."""
            raw = st.multiselect(label, ["All"] + list(options), default=["All"], key=key)
            # If "All" is selected OR the user cleared all selections, return the full list.
            # Otherwise strip "All" out and return only the explicitly chosen items.
            return list(options) if ("All" in raw or not raw) else [x for x in raw if x != "All"]

        # Admins see the CSM Owner filter; CSMs only see their own accounts so the
        # filter would always be a single value — hide it to reduce clutter.
        if _user["role"] == "Admin":
            sel_csm = _ms("CSM Owner", opts["csm_owners"], "f_csm")
        else:
            sel_csm = list(opts["csm_owners"])   # already pre-filtered above

        sel_industry = _ms("Industry",      opts["industries"],    "f_ind")
        sel_health   = _ms("Health Status", opts["health_labels"], "f_hlt")
        sel_risk     = _ms("Renewal Risk",  opts["risk_labels"],   "f_rsk")

        # ── Refresh button ────────────────────────────────────────────────
        if st.button("🔄 Refresh Data", use_container_width=True):
            if check_rate_limit():
                _load_file.clear()
                log_action(_user["username"], _user["role"], "refresh_data")
                st.rerun()
            else:
                st.warning("Too many refreshes. Please wait a moment.")

        # Show data freshness when in live mode
        if ADMIN_MAPPING_PATH.exists():
            subs = get_latest_submissions()
            if not subs.empty and "submitted_at" in subs.columns:
                latest = subs["submitted_at"].max()
                st.caption(f"Last CSM update: {latest}")
            st.success("🔴 Live mode", icon=None)
        else:
            st.info("🟡 Demo mode — upload mapping to go live")

    st.markdown("---")
    st.caption("Built with Python · pandas · Streamlit · Plotly")


# ══════════════════════════════════════════════════════════════════════════════
#  PAGE: ADMIN UPLOAD
# ══════════════════════════════════════════════════════════════════════════════

if mode == "⚙️ Admin":
    # Hard server-side check — CSMs cannot access this page even if they
    # somehow craft a request that sets mode to "⚙️ Admin".
    if _user["role"] != "Admin":
        st.error("🚫 Access denied. This page is for Admins only.")
        st.stop()

    st.title("⚙️ Admin — Client Mapping Upload")

    # Status indicator
    if ADMIN_MAPPING_PATH.exists():
        st.success(
            "Live mode is active. The dashboard reads from the uploaded mapping "
            "combined with CSM form submissions.",
            icon="✅",
        )
    else:
        st.warning(
            "Running in demo mode. Upload a client-CSM mapping to switch to live mode.",
            icon="⚠️",
        )

    st.markdown("---")
    col_upload, col_template = st.columns([2, 1])

    with col_template:
        st.subheader("Download Template")
        st.markdown(
            "Use this template to prepare your upload. "
            "CSMs fill in the operational fields through the **CSM Input** form."
        )
        template_cols = [
            "client_id", "client_name", "industry", "csm_owner",
            "contract_value", "contract_start", "contract_end",
            "auto_renewal", "headcount_change_pct",
        ]
        template_df = pd.DataFrame(columns=template_cols)
        st.download_button(
            "⬇ Download Blank Template",
            data=to_csv_download(template_df),
            file_name="admin_mapping_template.csv",
            mime="text/csv",
        )
        st.caption("Required columns: " + " · ".join(template_cols))

    with col_upload:
        st.subheader("Upload Client Mapping")
        uploaded = st.file_uploader(
            "Upload CSV",
            type=["csv"],
            help=(
                "Upload a CSV with at minimum: client_name, csm_owner, "
                "contract_value, contract_end. See the template for all columns."
            ),
        )
        if uploaded:
            try:
                new_mapping = load_data(uploaded)
                st.dataframe(new_mapping, use_container_width=True, height=300)
                if st.button("💾 Save Mapping & Activate Live Mode", type="primary"):
                    # Persist to disk so it survives page refreshes
                    ADMIN_MAPPING_PATH.parent.mkdir(parents=True, exist_ok=True)
                    new_mapping.to_csv(ADMIN_MAPPING_PATH, index=False)
                    _load_file.clear()  # Bust the file cache
                    st.success(f"Mapping saved — {len(new_mapping)} clients loaded.")
                    st.rerun()
            except Exception as e:
                st.error(f"Could not parse file: {e}")

    # Show current mapping if live mode is active
    if ADMIN_MAPPING_PATH.exists():
        st.markdown("---")
        st.subheader("Current Client Mapping")
        current = _load_file(str(ADMIN_MAPPING_PATH))
        st.dataframe(current, use_container_width=True, height=350)

        col_reset, _ = st.columns([1, 3])
        with col_reset:
            if st.button("🗑 Remove Mapping (return to demo mode)", type="secondary"):
                ADMIN_MAPPING_PATH.unlink()
                _load_file.clear()
                st.rerun()

    # ══════════════════════════════════════════════════════════════════════
    #  USER MANAGEMENT
    # ══════════════════════════════════════════════════════════════════════

    st.markdown("---")
    st.subheader("👥 User Management")

    users_df = get_all_users()
    st.dataframe(
        users_df[["username", "role", "csm_name", "created_at"]],
        use_container_width=True,
        height=200,
    )

    um_col1, um_col2 = st.columns(2)

    with um_col1:
        st.markdown("**Add New User**")
        with st.form("add_user_form"):
            new_username = st.text_input("Username")
            new_password = st.text_input("Password", type="password")
            new_role     = st.selectbox("Role", ["CSM", "Admin"])

            # Pull available CSM names from the client mapping so admins can
            # match the user account to the correct csm_owner value in the data.
            try:
                csm_name_opts = [""] + sorted(
                    get_client_list()["csm_owner"].dropna().unique().tolist()
                )
            except Exception:
                csm_name_opts = [""]

            new_csm_name = st.selectbox(
                "CSM Name (required for CSM role)",
                csm_name_opts,
                help="Must exactly match the CSM owner name in the client mapping.",
            )

            if st.form_submit_button("➕ Add User", type="primary"):
                if not new_username or not new_password:
                    st.error("Username and password are required.")
                elif new_role == "CSM" and not new_csm_name:
                    st.error("CSM users must have a CSM Name selected.")
                else:
                    try:
                        create_user(new_username, new_password, new_role, new_csm_name)
                        log_action(
                            _user["username"], _user["role"],
                            "admin_create_user",
                            f"created={new_username} role={new_role}",
                        )
                        st.success(f"User '{new_username}' created successfully.")
                        st.rerun()
                    except ValueError as e:
                        st.error(str(e))

    with um_col2:
        st.markdown("**Delete User**")
        # Prevent admins from deleting their own account
        deletable = [u for u in users_df["username"].tolist() if u != _user["username"]]
        if deletable:
            del_target = st.selectbox("Select user to delete", deletable)
            if st.button("🗑 Delete User", type="secondary"):
                delete_user(del_target)
                log_action(
                    _user["username"], _user["role"],
                    "admin_delete_user",
                    f"deleted={del_target}",
                )
                st.success(f"User '{del_target}' has been deleted.")
                st.rerun()
        else:
            st.info("No other users to delete.")

    # ══════════════════════════════════════════════════════════════════════
    #  AUDIT LOG
    # ══════════════════════════════════════════════════════════════════════

    st.markdown("---")
    with st.expander("📋 Activity Audit Log"):
        logs = get_recent_logs(limit=100)
        if logs.empty:
            st.info("No activity recorded yet.")
        else:
            st.dataframe(
                logs[["timestamp", "username", "role", "action", "details"]],
                use_container_width=True,
                height=300,
            )


# ══════════════════════════════════════════════════════════════════════════════
#  PAGE: CSM INPUT FORM
# ══════════════════════════════════════════════════════════════════════════════

elif mode == "✏️ CSM Input":
    st.title("✏️ CSM Data Entry")
    st.markdown(
        "Select your name and client below, fill in the latest metrics, "
        "and click **Submit**. The dashboard updates immediately."
    )

    # Show the post-submission banner from the PREVIOUS run.
    # We store it in session_state before calling st.rerun() so the message
    # survives the rerun and appears here at the top of the fresh page render.
    if "_submit_ok" in st.session_state:
        client_saved = st.session_state.pop("_submit_ok")
        st.success(f"✅ Data saved for **{client_saved}**. Dashboard updated.")
        ai_note = st.session_state.pop("_submit_note", "")
        if ai_note:
            st.warning(ai_note)

    # Load client-CSM mapping for the dropdowns
    client_df  = get_client_list()
    csm_names  = sorted(client_df["csm_owner"].dropna().unique().tolist())

    if not csm_names:
        st.error("No client mapping found. Ask your admin to upload a mapping first.")
        st.stop()

    # ── Identity selection ────────────────────────────────────────────────
    # Admins can submit on behalf of any CSM (useful for backfilling data).
    # CSMs are locked to their own identity — the "I am:" dropdown is hidden.
    if _user["role"] == "Admin":
        id_col1, id_col2 = st.columns(2)
        with id_col1:
            selected_csm = st.selectbox("CSM:", csm_names)
        with id_col2:
            my_clients = client_df[client_df["csm_owner"] == selected_csm]["client_name"].tolist()
            if not my_clients:
                st.warning("No clients assigned to this CSM.")
                st.stop()
            selected_client = st.selectbox("Client:", sorted(my_clients))
    else:
        # CSM role: identity comes from the login session, not a dropdown
        selected_csm = _user.get("csm_name", "")
        if not selected_csm:
            st.error(
                "Your account has no CSM Name configured. "
                "Ask an Admin to set it in the User Management panel."
            )
            st.stop()
        st.info(f"Submitting as: **{selected_csm}**")
        my_clients = client_df[client_df["csm_owner"] == selected_csm]["client_name"].tolist()
        if not my_clients:
            st.warning(
                f"No clients found for **{selected_csm}**. "
                "Ask an Admin to update the client mapping."
            )
            st.stop()
        selected_client = st.selectbox("Client:", sorted(my_clients))

    # Fetch the last submission for this client so the form pre-populates
    prev = get_latest_for_client(selected_client)

    if prev:
        st.caption(f"Last submitted: {prev.get('submitted_at', 'unknown')} — editing previous values")
    else:
        st.caption("No previous submission — entering new data")

    st.markdown("---")

    # ── Data entry form ───────────────────────────────────────────────────────
    # st.form() batches all widget interactions and only sends data to the
    # server when the submit button is clicked — avoids constant reruns.

    with st.form("csm_data_form", clear_on_submit=False):
        st.subheader("Operational Metrics")

        row1_col1, row1_col2, row1_col3 = st.columns(3)

        with row1_col1:
            utilization = st.number_input(
                "Utilization (%)",
                min_value=0, max_value=100,
                value=int(prev["utilization_pct"]) if prev else 50,
                help="What % of hired agent headcount is actively being used?",
            )

        with row1_col2:
            onboarding_opts = ["yes", "no"]
            onboarding = st.selectbox(
                "Onboarding Complete",
                onboarding_opts,
                index=onboarding_opts.index(prev["onboarding_complete"])
                      if prev and prev.get("onboarding_complete") in onboarding_opts else 1,
            )

        with row1_col3:
            nps = st.number_input(
                "NPS Score (0–10)",
                min_value=0.0, max_value=10.0, step=0.5,
                value=float(prev["nps_score"]) if prev else 5.0,
                help="Net Promoter Score as reported by the client.",
            )

        st.markdown("---")
        st.subheader("Relationship Signals")

        row2_col1, row2_col2, row2_col3 = st.columns(3)

        with row2_col1:
            eng_opts = ["high", "medium", "low"]
            engagement = st.selectbox(
                "Engagement Level",
                eng_opts,
                index=eng_opts.index(prev["engagement_level"])
                      if prev and prev.get("engagement_level") in eng_opts else 2,
                help="High = frequent, meaningful contact. Low = rare or surface-level.",
            )

        with row2_col2:
            exec_opts = ["strong", "medium", "weak"]
            exec_support = st.selectbox(
                "Executive Support",
                exec_opts,
                index=exec_opts.index(prev["exec_support"])
                      if prev and prev.get("exec_support") in exec_opts else 2,
                help="Strong = exec champion. Weak = no exec-level contact.",
            )

        with row2_col3:
            ai_opts = ["no", "exploring", "yes"]
            ai_discussion = st.selectbox(
                "AI Discussion in Operations",
                ai_opts,
                index=ai_opts.index(prev["ai_discussion"])
                      if prev and prev.get("ai_discussion") in ai_opts else 0,
                help=(
                    "Is the client discussing AI to automate tasks currently done "
                    "by hired agents? Yes/Exploring increases renewal risk."
                ),
            )

        st.markdown("---")
        st.subheader("Support & Activity")

        row3_col1, row3_col2, row3_col3, row3_col4, row3_col5 = st.columns(5)

        with row3_col1:
            tickets = st.number_input(
                "Open Tickets",
                min_value=0, max_value=50,
                value=int(prev["open_tickets"]) if prev else 0,
            )

        with row3_col2:
            escalations = st.number_input(
                "Escalations (90 days)",
                min_value=0, max_value=20,
                value=int(prev["escalations_last_90d"]) if prev else 0,
            )

        with row3_col3:
            invoices_overdue = st.number_input(
                "Overdue Invoices",
                min_value=0, max_value=20,
                value=int(prev["invoices_overdue"]) if prev and prev.get("invoices_overdue") is not None else 0,
                help="How many invoices are currently past due?",
            )

        with row3_col4:
            sentiment_opts = ["positive", "neutral", "negative"]
            sentiment = st.selectbox(
                "Support Sentiment",
                sentiment_opts,
                index=sentiment_opts.index(prev["support_sentiment"])
                      if prev and prev.get("support_sentiment") in sentiment_opts else 1,
            )

        with row3_col5:
            # Parse existing QBR date for pre-population
            default_qbr = datetime.date.today()
            if prev and prev.get("last_qbr_date"):
                try:
                    default_qbr = datetime.datetime.strptime(
                        prev["last_qbr_date"], "%Y-%m-%d"
                    ).date()
                except ValueError:
                    pass
            last_qbr = st.date_input("Last QBR Date", value=default_qbr)

        st.markdown("---")
        notes = st.text_area(
            "Notes",
            value=prev.get("notes", "") if prev else "",
            height=100,
            placeholder="Any context, risks, or opportunities for this account...",
        )

        submitted = st.form_submit_button("💾 Submit", type="primary", use_container_width=True)

    # ── Handle form submission ────────────────────────────────────────────────
    if submitted:
        # Rate limit check — blocks rapid automated submissions
        if not check_rate_limit():
            st.error(
                "⚠️ Too many submissions in a short period. "
                "Please wait a moment before trying again."
            )
        else:
            save_submission({
                "client_name":          selected_client,
                "csm_owner":            selected_csm,
                "utilization_pct":      utilization,
                "onboarding_complete":  onboarding,
                "engagement_level":     engagement,
                "exec_support":         exec_support,
                "ai_discussion":        ai_discussion,
                "open_tickets":         tickets,
                "escalations_last_90d": escalations,
                "invoices_overdue":     invoices_overdue,
                "nps_score":            nps,
                "last_qbr_date":        last_qbr.strftime("%Y-%m-%d"),
                "support_sentiment":    sentiment,
                "notes":                notes,
            })
            log_action(
                _user["username"], _user["role"],
                "form_submit",
                f"client={selected_client}",
            )
            st.session_state["_submit_ok"]   = selected_client
            st.session_state["_submit_note"] = ai_risk_note(ai_discussion)
            st.rerun()

    # ── Submission history expander ───────────────────────────────────────────
    with st.expander(f"📋 Submission history for {selected_client}"):
        history = get_submission_history(selected_client)
        if history.empty:
            st.info("No submissions yet.")
        else:
            cols_to_show = [
                "submitted_at", "utilization_pct", "engagement_level",
                "exec_support", "ai_discussion", "onboarding_complete",
                "nps_score", "open_tickets", "escalations_last_90d", "notes",
            ]
            cols_to_show = [c for c in cols_to_show if c in history.columns]
            st.dataframe(history[cols_to_show], use_container_width=True)


# ══════════════════════════════════════════════════════════════════════════════
#  PAGE: GROWTH TRACKER
# ══════════════════════════════════════════════════════════════════════════════

elif mode == "📈 Growth Tracker":
    from src.growth_tracker import render as _render_growth
    _render_growth(_user)


# ══════════════════════════════════════════════════════════════════════════════
#  PAGE: DASHBOARD
# ══════════════════════════════════════════════════════════════════════════════

elif mode == "📊 Dashboard":

    # ── Apply sidebar filters ─────────────────────────────────────────────────
    df = df_raw.copy()
    if sel_csm:
        df = df[df["csm_owner"].isin(sel_csm)]
    if sel_industry:
        df = df[df["industry"].isin(sel_industry)]
    if sel_health:
        df = df[df["health_label"].isin(sel_health)]
    if sel_risk:
        df = df[df["renewal_risk_label"].isin(sel_risk)]

    # ── Header and KPI cards ──────────────────────────────────────────────────
    st.title("CSM Tooling Dashboard")
    st.caption(f"Showing **{len(df)}** of **{len(df_raw)}** accounts")

    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.metric("Total Accounts", len(df))
    with k2:
        at_risk = int((df["health_label"] == "Red").sum())
        st.metric("At-Risk Clients 🔴", at_risk)
    with k3:
        high_risk = int((df["renewal_risk_label"] == "High").sum())
        st.metric("High Renewal Risk 🚨", high_risk)
    with k4:
        st.metric("Total ARR", fmt_currency(df["contract_value"].sum()))

    # AI risk KPI banner — only shown when accounts are flagged
    ai_flagged = df[df["ai_discussion"].isin(["yes", "exploring"])]
    if len(ai_flagged) > 0:
        ai_arr = ai_flagged["contract_value"].sum()
        st.warning(
            f"🤖 **AI Implementation Risk:** {len(ai_flagged)} account(s) discussing AI — "
            f"{fmt_currency(ai_arr)} ARR potentially affected by headcount reduction.",
            icon=None,
        )

    # ── PDF export ────────────────────────────────────────────────────────────
    # Renders the button right-aligned above the tabs.
    # generate_pdf_report() is fast (<100ms for typical account counts) so it's
    # fine to call on every render — Streamlit only sends bytes when clicked.
    st.markdown("---")
    _, pdf_col = st.columns([6, 1])
    with pdf_col:
        st.download_button(
            "⬇ Export PDF",
            data=generate_pdf_report(df),
            file_name=f"csm_report_{datetime.date.today().strftime('%Y%m%d')}.pdf",
            mime="application/pdf",
            help="Download a PDF snapshot of the current filtered view",
        )

    tab1, tab2, tab3, tab4 = st.tabs(
        ["🏥  Client Health", "🔄  Renewal Risk", "🔍  Account Detail", "📅  Revenue Forecast"]
    )

    # ══════════════════════════════════════════════════════════════════════════
    #  TAB 1 — CLIENT HEALTH
    # ══════════════════════════════════════════════════════════════════════════

    with tab1:
        col_chart, col_pie = st.columns([3, 2])

        with col_chart:
            st.subheader("Health Score by Account")
            df_h = df.sort_values("health_score")
            fig_bar = px.bar(
                df_h,
                x="health_score",
                y="client_name",
                orientation="h",
                color="health_label",
                color_discrete_map=HEALTH_COLORS,
                labels={"health_score": "Health Score (0–100)", "client_name": ""},
                range_x=[0, 100],
            )
            fig_bar.update_layout(
                showlegend=True, legend_title_text="Status",
                height=max(380, len(df) * 26),
                margin=dict(l=10, r=10, t=30, b=10),
            )
            st.plotly_chart(fig_bar, use_container_width=True)

        with col_pie:
            st.subheader("Status Distribution")
            counts = df["health_label"].value_counts().reindex(
                ["Green", "Yellow", "Red"], fill_value=0
            )
            fig_pie = px.pie(
                names=counts.index, values=counts.values,
                color=counts.index, color_discrete_map=HEALTH_COLORS, hole=0.4,
            )
            fig_pie.update_layout(showlegend=True, height=280,
                                  margin=dict(l=10, r=10, t=10, b=10))
            st.plotly_chart(fig_pie, use_container_width=True)

            st.markdown("**Avg. Score by Dimension**")
            dim_map = {
                "dim_utilization":  "Utilization",
                "dim_engagement":   "Engagement",
                "dim_support":      "Support",
                "dim_nps":          "NPS",
                "dim_onboarding":   "Onboarding",
                "dim_exec_support": "Exec Support",
            }
            for col_name, label in dim_map.items():
                if col_name in df.columns:
                    avg = df[col_name].mean()
                    st.progress(int(avg), text=f"{label}: {avg:.0f}")

        st.markdown("---")
        st.subheader("All Accounts")

        # Build display table using the original source values — no raw numbers.
        # Each column shows what a business user would say, not an internal score.
        # We intentionally skip all dim_* columns here; they're for the radar chart.
        df_h_display = pd.DataFrame({
            "Account":      df["client_name"],
            "Industry":     df["industry"],
            "CSM":          df["csm_owner"],
            "Status":       df["health_label"],           # Green / Yellow / Red
            "Score":        df["health_score"],            # composite 0–100
            "Utilization":  df["utilization_pct"].apply(lambda v: f"{int(v)}%"),   # e.g. "85%"
            "Engagement":   df["engagement_level"].apply(lambda v: fmt_field(v, ENGAGEMENT_LABELS)),  # High / Medium / Low
            # Combine two support columns into one readable string — e.g. "2 ticket(s) · 1 esc."
            "Support":      df.apply(
                                lambda r: f"{int(r['open_tickets'])} ticket(s) · {int(r['escalations_last_90d'])} esc.",
                                axis=1,
                            ),
            "NPS":          df["nps_score"].apply(lambda v: f"{v:.0f} / 10"),       # "9 / 10"
            "Onboarding":   df["onboarding_complete"].apply(lambda v: fmt_field(v, ONBOARDING_LABELS)),  # Complete / Incomplete
            "Exec Support": df["exec_support"].apply(lambda v: fmt_field(v, EXEC_SUPPORT_LABELS)),       # Strong / Medium / Weak
            "ARR":          df["contract_value"],
        }).sort_values("Score")   # worst health at the top so issues are visible first

        # Color-code the "Status" column only. The `33` appended to the hex code
        # sets opacity to ~20% so the cell has a tinted background without being garish.
        styled_h = df_h_display.style.map(
            lambda v: (
                f"background-color: {HEALTH_COLORS.get(v, '')}33;"
                f" color: {HEALTH_COLORS.get(v, 'inherit')}; font-weight:bold;"
            ),
            subset=["Status"],
        ).format({"ARR": "${:,.0f}", "Score": "{:.1f}"})

        st.dataframe(styled_h, use_container_width=True, height=400)
        st.download_button(
            "⬇ Download Health Report",
            data=to_csv_download(df_h_display),
            file_name="health_report.csv", mime="text/csv",
        )

    # ══════════════════════════════════════════════════════════════════════════
    #  TAB 2 — RENEWAL RISK
    # ══════════════════════════════════════════════════════════════════════════

    with tab2:
        col_chart2, col_pie2 = st.columns([3, 2])

        with col_chart2:
            st.subheader("Renewal Risk Score by Account")
            df_r = df.sort_values("renewal_score")
            fig_bar2 = px.bar(
                df_r,
                x="renewal_score", y="client_name", orientation="h",
                color="renewal_risk_label", color_discrete_map=RISK_COLORS,
                labels={"renewal_score": "Renewal Score (higher = safer)", "client_name": ""},
                range_x=[0, 100],
                category_orders={"renewal_risk_label": ["High", "Medium", "Low"]},
            )
            fig_bar2.update_layout(
                showlegend=True, legend_title_text="Risk",
                height=max(380, len(df) * 26),
                margin=dict(l=10, r=10, t=30, b=10),
            )
            st.plotly_chart(fig_bar2, use_container_width=True)

        with col_pie2:
            st.subheader("Risk Distribution")
            rcounts = df["renewal_risk_label"].value_counts().reindex(
                ["High", "Medium", "Low"], fill_value=0
            )
            fig_pie2 = px.pie(
                names=rcounts.index, values=rcounts.values,
                color=rcounts.index, color_discrete_map=RISK_COLORS, hole=0.4,
            )
            fig_pie2.update_layout(showlegend=True, height=280,
                                   margin=dict(l=10, r=10, t=10, b=10))
            st.plotly_chart(fig_pie2, use_container_width=True)

            high_arr = df[df["renewal_risk_label"] == "High"]["contract_value"].sum()
            st.metric("High-Risk ARR", fmt_currency(high_arr))

            # AI risk signal summary
            ai_yes  = int((df["ai_discussion"] == "yes").sum())
            ai_exp  = int((df["ai_discussion"] == "exploring").sum())
            if ai_yes + ai_exp > 0:
                st.metric(
                    "AI Implementation Risk",
                    f"{ai_yes} active · {ai_exp} exploring",
                    help="Clients discussing AI-driven headcount changes",
                )

        # ── Urgent renewals (≤ 90 days) ──────────────────────────────────────
        st.markdown("---")
        st.subheader("Renewals Due Within 90 Days")

        df_urgent = (
            df[df["days_to_renewal"].notna() & (df["days_to_renewal"] <= 90)]
            .sort_values("days_to_renewal")
        )

        if len(df_urgent) > 0:
            for _, row in df_urgent.iterrows():
                icon = (
                    "🚨" if row["renewal_risk_label"] == "High"
                    else "⚠️" if row["renewal_risk_label"] == "Medium"
                    else "✅"
                )
                header = (
                    f"{icon} **{row['client_name']}** — "
                    f"{days_label(row['days_to_renewal'])} — "
                    f"{fmt_currency(row['contract_value'])} ARR"
                )
                with st.expander(header):
                    c1, c2 = st.columns(2)
                    with c1:
                        st.write(f"**CSM:** {row['csm_owner']}")
                        st.write(f"**Industry:** {row['industry']}")
                        st.write(
                            f"**Renewal Risk:** "
                            f"{RISK_EMOJI.get(row['renewal_risk_label'], '')} "
                            f"{row['renewal_risk_label']}"
                        )
                        st.write(
                            f"**Health:** "
                            f"{HEALTH_EMOJI.get(row['health_label'], '')} "
                            f"{row['health_label']} ({fmt_score(row['health_score'])})"
                        )
                        st.write(
                            f"**AI Discussion:** "
                            f"{fmt_field(row.get('ai_discussion', 'no'), AI_DISCUSSION_LABELS)}"
                        )
                        # Show AI risk warning if applicable
                        note = ai_risk_note(row.get("ai_discussion", "no"))
                        if note:
                            st.warning(note)
                    with c2:
                        st.markdown("**Recommended Actions:**")
                        for action in recommended_actions(row["renewal_risk_label"]):
                            st.markdown(f"- {action}")
        else:
            st.info("No renewals due within 90 days for the current filter selection.")

        # ── Full renewal table ────────────────────────────────────────────────
        st.markdown("---")
        st.subheader("All Accounts")

        # Replace every sig_* score column with the original human-readable value.
        # sig_* columns (e.g. sig_window=40) mean nothing to a business user —
        # so we rebuild from the raw source columns instead.
        df_r_display = pd.DataFrame({
            "Account":       df["client_name"],
            "Industry":      df["industry"],
            "CSM":           df["csm_owner"],
            "Risk":          df["renewal_risk_label"],    # High / Medium / Low
            "Score":         df["renewal_score"],          # composite 0–100 (higher = safer)
            "Days to Renewal": df["days_to_renewal"].apply(days_label),  # "44d" or "Overdue 8d"
            "ARR":           df["contract_value"],
            # Show + or – prefix so the direction of headcount change is immediately clear
            "Headcount Trend": df["headcount_change_pct"].apply(
                                   lambda v: f"+{int(v)}%" if float(v) >= 0 else f"{int(v)}%"
                               ),
            "Exec Support":  df["exec_support"].apply(lambda v: fmt_field(v, EXEC_SUPPORT_LABELS)),
            "AI Discussion": df["ai_discussion"].apply(lambda v: fmt_field(v, AI_DISCUSSION_LABELS)),
            "Sentiment":     df["support_sentiment"].apply(lambda v: fmt_field(v, SENTIMENT_LABELS)),
            # Normalise the auto_renewal field — CSV may contain "yes"/"true"/"1"
            "Auto-Renew":    df["auto_renewal"].apply(
                                 lambda v: "Yes" if str(v).lower() in ("yes", "true", "1") else "No"
                             ),
            # Show "None" for zero invoices so it reads positively, not just "0"
            "Overdue Invoices": df["invoices_overdue"].apply(
                                    lambda v: "None" if int(v) == 0 else f"{int(v)} overdue"
                                ),
            "Last QBR":      df["last_qbr_date"],
        }).sort_values("Score")   # highest risk (lowest score) first

        styled_r = df_r_display.style.map(
            lambda v: (
                f"background-color: {RISK_COLORS.get(v, '')}33;"
                f" color: {RISK_COLORS.get(v, 'inherit')}; font-weight:bold;"
            ),
            subset=["Risk"],
        ).format({"ARR": "${:,.0f}", "Score": "{:.1f}"})

        st.dataframe(styled_r, use_container_width=True, height=400)
        st.download_button(
            "⬇ Download Renewal Report",
            data=to_csv_download(df_r_display),
            file_name="renewal_report.csv", mime="text/csv",
        )

    # ══════════════════════════════════════════════════════════════════════════
    #  TAB 3 — ACCOUNT DETAIL
    # ══════════════════════════════════════════════════════════════════════════

    with tab3:
        account_names = df["client_name"].tolist()

        if not account_names:
            st.warning("No accounts match the current filters.")
        else:
            selected = st.selectbox("Select an account:", account_names)
            row = df[df["client_name"] == selected].iloc[0]

            # ── KPI row ───────────────────────────────────────────────────────
            m1, m2, m3, m4 = st.columns(4)
            with m1:
                st.metric("Health Score", fmt_score(row["health_score"]))
                st.caption(
                    f"{HEALTH_EMOJI.get(row['health_label'], '')} {row['health_label']}"
                )
            with m2:
                st.metric("Renewal Score", fmt_score(row["renewal_score"]))
                st.caption(
                    f"{RISK_EMOJI.get(row['renewal_risk_label'], '')} "
                    f"{row['renewal_risk_label']} Risk"
                )
            with m3:
                st.metric("ARR", fmt_currency(row["contract_value"]))
                dtd = row.get("days_to_renewal")
                st.caption(f"Renewal: {days_label(dtd)}")
            with m4:
                st.metric("CSM", row["csm_owner"])
                st.caption(row["industry"])

            # AI risk banner for this account
            note = ai_risk_note(row.get("ai_discussion", "no"))
            if note:
                st.warning(note)

            st.markdown("---")

            radar_col, action_col = st.columns([3, 2])

            with radar_col:
                tab_h, tab_r = st.tabs(["Health Dimensions", "Renewal Signals"])

                with tab_h:
                    health_dims = {
                        "Utilization":  row.get("dim_utilization", 0),
                        "Engagement":   row.get("dim_engagement", 0),
                        "Support":      row.get("dim_support", 0),
                        "NPS":          row.get("dim_nps", 0),
                        "Onboarding":   row.get("dim_onboarding", 0),
                        "Exec Support": row.get("dim_exec_support", 0),
                    }
                    vals_h   = list(health_dims.values())
                    labels_h = list(health_dims.keys())
                    # Plotly radar charts need the first value repeated at the end
                    # to close the polygon — without it the shape is left open.
                    fig_r1   = go.Figure(go.Scatterpolar(
                        r=vals_h + [vals_h[0]],
                        theta=labels_h + [labels_h[0]],
                        fill="toself",
                        line_color=HEALTH_COLORS.get(row["health_label"], "#95a5a6"),
                        fillcolor=(
                            "rgba(46,204,113,0.2)" if row["health_label"] == "Green"
                            else "rgba(241,196,15,0.2)" if row["health_label"] == "Yellow"
                            else "rgba(231,76,60,0.2)"
                        ),
                    ))
                    fig_r1.update_layout(
                        polar=dict(radialaxis=dict(visible=True, range=[0, 100])),
                        showlegend=False, height=350,
                        margin=dict(l=40, r=40, t=40, b=40),
                    )
                    st.plotly_chart(fig_r1, use_container_width=True)

                with tab_r:
                    renewal_dims = {
                        "Window":      row.get("sig_window", 0),
                        "Headcount":   row.get("sig_headcount", 0),
                        "Exec Support":row.get("sig_exec", 0),
                        "AI Risk":     row.get("sig_ai_risk", 0),
                        "Sentiment":   row.get("sig_sentiment", 0),
                        "Auto-Renew":  row.get("sig_auto_renewal", 0),
                        "Invoices":    row.get("sig_invoices", 0),
                        "QBR Recency": row.get("sig_qbr", 0),
                    }
                    vals_r   = list(renewal_dims.values())
                    labels_r = list(renewal_dims.keys())
                    # Same polygon-closing trick as the health radar above
                    fig_r2   = go.Figure(go.Scatterpolar(
                        r=vals_r + [vals_r[0]],
                        theta=labels_r + [labels_r[0]],
                        fill="toself",
                        line_color=RISK_COLORS.get(row["renewal_risk_label"], "#95a5a6"),
                        fillcolor=(
                            "rgba(46,204,113,0.2)" if row["renewal_risk_label"] == "Low"
                            else "rgba(241,196,15,0.2)" if row["renewal_risk_label"] == "Medium"
                            else "rgba(231,76,60,0.2)"
                        ),
                    ))
                    fig_r2.update_layout(
                        polar=dict(radialaxis=dict(visible=True, range=[0, 100])),
                        showlegend=False, height=350,
                        margin=dict(l=40, r=40, t=40, b=40),
                    )
                    st.plotly_chart(fig_r2, use_container_width=True)

            with action_col:
                st.subheader("Recommended Actions")
                # recommended_actions() returns a playbook list tailored to
                # High / Medium / Low risk — editable in src/utils.py
                for i, action in enumerate(recommended_actions(row["renewal_risk_label"]), 1):
                    st.markdown(f"**{i}.** {action}")

                st.markdown("---")
                st.subheader("Account Summary")

                # Small helper to render a bold label + value pair cleanly
                def info_row(label, value):
                    st.markdown(f"**{label}:** {value}")

                info_row("Contract End",      row.get("contract_end", "—"))
                info_row("Auto-Renewal",      str(row.get("auto_renewal", "—")).capitalize())
                info_row(
                    "Utilization",
                    fmt_pct(row.get("utilization_pct", 0))
                )
                info_row(
                    "Engagement",
                    fmt_field(row.get("engagement_level", "—"), ENGAGEMENT_LABELS)
                )
                info_row(
                    "Exec Support",
                    fmt_field(row.get("exec_support", "—"), EXEC_SUPPORT_LABELS)
                )
                info_row(
                    "AI Discussion",
                    fmt_field(row.get("ai_discussion", "no"), AI_DISCUSSION_LABELS)
                )
                info_row(
                    "Support Sentiment",
                    fmt_field(row.get("support_sentiment", "—"), SENTIMENT_LABELS)
                )
                info_row(
                    "Onboarding",
                    fmt_field(row.get("onboarding_complete", "no"), ONBOARDING_LABELS)
                )
                info_row("NPS Score",          row.get("nps_score", "—"))
                info_row("Open Tickets",        int(row.get("open_tickets", 0)))
                info_row("Escalations (90d)",   int(row.get("escalations_last_90d", 0)))
                info_row("Overdue Invoices",    int(row.get("invoices_overdue", 0)))

                # Show CSM notes if any
                notes_val = row.get("notes", "")
                if notes_val and str(notes_val).strip():
                    st.markdown("---")
                    st.subheader("Notes")
                    st.info(str(notes_val))

    # ══════════════════════════════════════════════════════════════════════════
    #  TAB 4 — REVENUE FORECAST
    #  Shows when ARR is up for renewal over the next 12 months, how much is
    #  at risk by renewal risk label, and an expected-retention projection.
    # ══════════════════════════════════════════════════════════════════════════

    with tab4:
        st.subheader("ARR Renewal Forecast")
        st.caption(
            "Based on contract end dates and current renewal risk labels. "
            "Use this view to prioritise save-plays and forecast revenue retention."
        )

        # ── Parse contract_end to datetime ────────────────────────────────────
        fc = df.copy()
        fc["contract_end_dt"] = pd.to_datetime(fc["contract_end"], errors="coerce")

        today       = datetime.date.today()
        today_ts    = pd.Timestamp.today()
        next_12_end = (today_ts + pd.DateOffset(months=12)).date()

        # Forward-looking slice: contracts ending from today through +12 months
        fc_12m = fc[
            (fc["contract_end_dt"].dt.date >= today) &
            (fc["contract_end_dt"].dt.date <= next_12_end)
        ].copy()

        # ── KPI cards ─────────────────────────────────────────────────────────
        total_arr      = df["contract_value"].sum()
        arr_12m        = fc_12m["contract_value"].sum()
        arr_high_12m   = fc_12m[fc_12m["renewal_risk_label"] == "High"]["contract_value"].sum()
        arr_90d        = fc_12m[fc_12m["days_to_renewal"] <= 90]["contract_value"].sum()
        arr_auto_12m   = fc_12m[
            fc_12m["auto_renewal"].apply(lambda v: str(v).lower() in ("yes", "true", "1"))
        ]["contract_value"].sum()
        pct_at_risk    = (arr_high_12m / arr_12m * 100) if arr_12m > 0 else 0.0

        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric(
            "ARR Renewing (12mo)", fmt_currency(arr_12m),
            help="Total ARR with contract end dates in the next 12 months",
        )
        k2.metric(
            "High-Risk ARR (12mo)", fmt_currency(arr_high_12m),
            delta=f"{pct_at_risk:.0f}% of renewals",
            delta_color="inverse",
            help="ARR labelled High renewal risk, renewing in the next 12 months",
        )
        k3.metric(
            "Renewing in 90 Days", fmt_currency(arr_90d),
            help="ARR with contract end ≤ 90 days from today",
        )
        k4.metric(
            "Auto-Renewing (12mo)", fmt_currency(arr_auto_12m),
            help="ARR from clients where auto-renewal = Yes, renewing in the next 12 months",
        )
        k5.metric(
            "Total Portfolio ARR", fmt_currency(total_arr),
            help="Full ARR across all currently visible accounts",
        )

        st.markdown("---")

        # ── Monthly ARR renewal chart ──────────────────────────────────────────
        # Build a complete month grid so months with no renewals still show as 0
        all_months = (
            pd.period_range(today_ts.to_period("M"), periods=12, freq="M")
            .strftime("%Y-%m")
            .tolist()
        )

        if not fc_12m.empty:
            fc_12m["month"] = fc_12m["contract_end_dt"].dt.to_period("M").dt.strftime("%Y-%m")
            monthly_raw = (
                fc_12m.groupby(["month", "renewal_risk_label"])["contract_value"]
                .sum()
                .reset_index()
            )
            grid = pd.DataFrame(
                [(m, r) for m in all_months for r in ["High", "Medium", "Low"]],
                columns=["month", "renewal_risk_label"],
            )
            monthly = grid.merge(monthly_raw, on=["month", "renewal_risk_label"], how="left").fillna(0)
        else:
            monthly = pd.DataFrame(
                {"month": all_months * 3,
                 "renewal_risk_label": ["High"] * 12 + ["Medium"] * 12 + ["Low"] * 12,
                 "contract_value": [0] * 36}
            )

        st.subheader("Monthly ARR Up for Renewal — Next 12 Months")
        st.caption("Stacked by renewal risk label. High-risk ARR = save-play priority.")
        fig_monthly = px.bar(
            monthly,
            x="month", y="contract_value",
            color="renewal_risk_label",
            color_discrete_map=RISK_COLORS,
            category_orders={"renewal_risk_label": ["High", "Medium", "Low"]},
            barmode="stack",
            labels={"contract_value": "ARR ($)", "month": "Month", "renewal_risk_label": "Risk"},
            text_auto=".3s",
        )
        fig_monthly.update_layout(
            height=360,
            margin=dict(l=10, r=10, t=10, b=10),
            legend=dict(
                title="Risk", orientation="h",
                yanchor="bottom", y=1.02, xanchor="right", x=1,
            ),
        )
        st.plotly_chart(fig_monthly, use_container_width=True)

        st.markdown("---")

        # ── Quarterly breakdown  |  Retention projection ──────────────────────
        col_q, col_ret = st.columns(2)

        with col_q:
            st.subheader("Quarterly ARR at Renewal")
            if not fc_12m.empty:
                fc_12m["quarter"] = (
                    fc_12m["contract_end_dt"]
                    .dt.to_period("Q")
                    .dt.strftime("Q%q %Y")
                )
                qtrs = (
                    fc_12m.groupby(["quarter", "renewal_risk_label"])["contract_value"]
                    .sum()
                    .reset_index()
                )
                fig_q = px.bar(
                    qtrs,
                    x="quarter", y="contract_value",
                    color="renewal_risk_label",
                    color_discrete_map=RISK_COLORS,
                    category_orders={"renewal_risk_label": ["High", "Medium", "Low"]},
                    barmode="stack",
                    labels={"contract_value": "ARR ($)", "quarter": "Quarter",
                            "renewal_risk_label": "Risk"},
                    text_auto=".3s",
                )
                fig_q.update_layout(
                    height=340, showlegend=False,
                    margin=dict(l=10, r=10, t=10, b=10),
                )
                st.plotly_chart(fig_q, use_container_width=True)
            else:
                st.info("No contracts renewing in the next 12 months.")

        with col_ret:
            st.subheader("Expected ARR Retention")
            st.caption("Low risk = 90% · Medium = 65% · High = 30% renewal probability")

            # Retention factors by risk label
            _RET = {"Low": 0.90, "Medium": 0.65, "High": 0.30}

            # Build 12-month forward retention curve:
            # Start from total portfolio ARR, subtract expected churn each month
            # as contracts come up for renewal.
            ret_months_18 = (
                pd.period_range(today_ts.to_period("M"), periods=13, freq="M")
                .strftime("%Y-%m")
                .tolist()
            )

            if not fc_12m.empty:
                fc_ret = fc_12m.copy()
                fc_ret["month"] = (
                    fc_ret["contract_end_dt"].dt.to_period("M").dt.strftime("%Y-%m")
                )

                cumulative_churn = 0.0
                curve_rows = [{"month": "Now", "projected_arr": round(total_arr, 0)}]

                for mo in ret_months_18:
                    mo_df   = fc_ret[fc_ret["month"] == mo]
                    mo_churn = sum(
                        row["contract_value"] * (1 - _RET.get(row["renewal_risk_label"], 0.75))
                        for _, row in mo_df.iterrows()
                    )
                    cumulative_churn += mo_churn
                    curve_rows.append({
                        "month":         mo,
                        "projected_arr": round(max(0, total_arr - cumulative_churn), 0),
                    })

                curve_df = pd.DataFrame(curve_rows)

                fig_ret = px.line(
                    curve_df,
                    x="month", y="projected_arr",
                    labels={"projected_arr": "Projected ARR ($)", "month": ""},
                    markers=True,
                )
                fig_ret.update_traces(line_color="#3498db", line_width=2.5,
                                      marker=dict(size=6))
                # Dashed line at 90% ARR as a visual floor target
                fig_ret.add_hline(
                    y=total_arr * 0.9,
                    line_dash="dot", line_color="#e74c3c",
                    annotation_text="90% retention floor",
                    annotation_position="bottom right",
                )
                fig_ret.update_layout(
                    height=340,
                    margin=dict(l=10, r=10, t=10, b=10),
                )
                st.plotly_chart(fig_ret, use_container_width=True)
            else:
                st.info("No upcoming renewals to project.")

        # ── Renewal calendar table ─────────────────────────────────────────────
        st.markdown("---")
        st.subheader("Renewal Calendar — Next 12 Months")

        if not fc_12m.empty:
            cal_display = pd.DataFrame({
                "Account":     fc_12m["client_name"],
                "CSM":         fc_12m["csm_owner"],
                "Industry":    fc_12m["industry"],
                "Contract End": fc_12m["contract_end"],
                "Days":        fc_12m["days_to_renewal"].apply(days_label),
                "ARR":         fc_12m["contract_value"],
                "Risk":        fc_12m["renewal_risk_label"],
                "Health":      fc_12m["health_label"],
                "Auto-Renew":  fc_12m["auto_renewal"].apply(
                                   lambda v: "Yes" if str(v).lower() in ("yes", "true", "1") else "No"
                               ),
            }).sort_values(["Contract End", "ARR"], ascending=[True, False])

            styled_cal = (
                cal_display.style
                .map(
                    lambda v: (
                        f"background-color: {RISK_COLORS.get(v, '')}33;"
                        f" color: {RISK_COLORS.get(v, 'inherit')}; font-weight:bold;"
                    ),
                    subset=["Risk"],
                )
                .map(
                    lambda v: (
                        f"background-color: {HEALTH_COLORS.get(v, '')}33;"
                        f" color: {HEALTH_COLORS.get(v, 'inherit')}; font-weight:bold;"
                    ),
                    subset=["Health"],
                )
                .format({"ARR": "${:,.0f}"})
            )
            st.dataframe(styled_cal, use_container_width=True, height=400)
            st.download_button(
                "⬇ Download Renewal Calendar",
                data=to_csv_download(cal_display),
                file_name=f"renewal_calendar_{datetime.date.today().strftime('%Y%m%d')}.csv",
                mime="text/csv",
            )
        else:
            st.info(
                "No contracts renewing in the next 12 months "
                "for the current filter selection."
            )
