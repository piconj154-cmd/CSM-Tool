# CSM Tooling Dashboard

A full-stack Customer Success Manager (CSM) platform built with Python and Streamlit.
Combines client health scoring, renewal risk tracking, revenue forecasting, and a growth
pipeline tracker into a single authenticated web application.

> **Live demo:** clone the repo, run `streamlit run app.py`, and log in with `admin` / `Admin123!` — no setup needed, sample data is included.

---

## What it does

CSM teams managing dozens of accounts struggle to answer three questions consistently:

1. **Who is healthy?** — which clients are fully engaged and getting value?
2. **Who is at risk of churning?** — low usage, open tickets, disengagement?
3. **Which renewals need attention right now?** — contracts expiring soon that are likely to not renew?

This tool answers all three from a single CSV upload, with role-based access so each CSM only sees their own accounts.

---

## Features

### 📊 Dashboard
- **Client Health** — scores 0–100 across 6 dimensions (Utilization, Engagement, Support, NPS, Onboarding, Exec Support) → Green / Yellow / Red
- **Renewal Risk** — scores 0–100 across 8 signals (Renewal Window, Headcount, Exec Support, AI Risk, Sentiment, Auto-Renew, Invoices, QBR Recency) → Low / Medium / High
- **Account Detail** — per-account radar charts + recommended actions
- **Revenue Forecast** — monthly & quarterly ARR renewal calendar, expected retention projection, renewal calendar table
- Sidebar filters: CSM owner · Industry · Health status · Risk level
- PDF export and CSV download of any filtered view

### ✏️ CSM Input
- Form for CSMs to submit operational metrics per client (utilization, NPS, tickets, invoices, etc.)
- Auto-populates with last known values on re-entry
- Role-locked: CSMs only see and update their own clients

### 📈 Growth Tracker
- **Overview** — KPI cards + 4 charts (revenue by client, business type, rate status, site location)
- **Add Opportunity** — form with live revenue preview (weekly / annual / in-year / forecast)
- **Pipeline** — edit or delete existing opportunities inline
- **Forecast** — date-aware monthly forecast, close date timeline, quarterly breakdown
- **Settings** *(Admin only)* — manage site location dropdown
- CSV export on every table

### 🔐 Authentication & Roles
- Login screen with 5-attempt lockout
- SHA-256 hashed passwords, session-based authentication
- **Admin** — full access, user management, audit log, all CSM data
- **CSM** — scoped to own clients only (enforced at the data level, not just UI)
- All users can change their password from the sidebar

### ⚙️ Admin Panel
- Upload `admin_mapping.csv` to switch from Demo → Live mode
- Create and delete users, assign CSM names and roles
- View audit log (last 200 actions)
- Clear individual client submissions

---

## Data Modes

| Mode | Source | When active |
|------|--------|-------------|
| **Demo** | `data/sample_data.csv` — 25 fictional accounts included | Default, no setup needed |
| **Live** | `data/admin_mapping.csv` + SQLite submissions | After admin uploads the client mapping |

In Live mode the admin CSV provides contract and org data; CSMs fill in operational
metrics through the CSM Input form. Both sources are joined on `client_name`.

---

## Tech Stack

| Component | Library |
|-----------|---------|
| Web UI | [Streamlit](https://streamlit.io) >= 1.35 |
| Data processing | [pandas](https://pandas.pydata.org) >= 2.0 |
| Charts | [Plotly](https://plotly.com/python/) >= 5.18 |
| PDF export | [ReportLab](https://www.reportlab.com) >= 4.0 |
| Database | SQLite (Python stdlib — no server needed) |
| Language | Python >= 3.11 |

---

## Project Structure

```
CSM-Tool/
├── app.py                      # Streamlit entry point — all UI, tabs, auth gate
├── requirements.txt            # Python dependencies
├── Procfile                    # For Railway / Render cloud deployment
├── LICENSE
│
├── data/
│   ├── sample_data.csv         # 25 fictional accounts (demo mode)
│   └── sample_admin_mapping.csv  # Template for live mode
│
└── src/
    ├── scoring.py              # Health & renewal scoring (pure Python, no side effects)
    ├── data_processing.py      # CSV loading, merging, enrichment pipeline
    ├── database.py             # SQLite layer — CSM form submissions
    ├── auth.py                 # User management, password hashing, login
    ├── audit.py                # Audit logging and rate limiting
    ├── pdf_report.py           # PDF generation via ReportLab
    ├── growth_db.py            # SQLite layer — growth opportunities
    ├── growth_calc.py          # Revenue calculations & monthly forecast builder
    ├── growth_tracker.py       # Full Growth Tracker Streamlit page
    └── utils.py                # Formatting helpers, color maps, CSV export
```

---

## Getting Started

### Prerequisites
- Python 3.11 or higher
- `pip`

### 1. Clone the repository

```bash
git clone https://github.com/piconj154-cmd/CSM-Tool.git
cd CSM-Tool
```

### 2. Create and activate a virtual environment

**Mac / Linux**
```bash
python3 -m venv venv
source venv/bin/activate
```

**Windows (PowerShell)**
```powershell
python -m venv venv
venv\Scripts\Activate.ps1
```

**Windows (Command Prompt)**
```cmd
python -m venv venv
venv\Scripts\activate.bat
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Run the app

```bash
streamlit run app.py
```

The app opens automatically at `http://localhost:8501`.

**Default login:** `admin` / `Admin123!` — change this immediately through the sidebar before using in production.

---

## Going Live (using your own data)

### Step 1 — Prepare your admin mapping CSV

Create a CSV file with the following columns and upload it through the **Admin panel**:

| Column | Type | Example |
|--------|------|---------|
| `client_name` | string | Crestline Bank |
| `csm_owner` | string | Maria Lopez |
| `industry` | string | Banking |
| `contract_value` | number | 185000 |
| `contract_end` | YYYY-MM-DD | 2026-09-30 |
| `auto_renewal` | yes / no | yes |
| `headcount_change_pct` | number | 5 |

A blank template is available to download directly from the Admin panel.

### Step 2 — Create user accounts

In the Admin panel, create a user for each CSM. Make sure the **CSM Name** field matches
exactly the `csm_owner` values in your mapping CSV — this is how the app scopes each
CSM's view to their own accounts.

### Step 3 — CSMs log in and submit data

Once logged in, each CSM goes to **CSM Input** and fills in the operational metrics for
their clients. The dashboard updates immediately after each submission.

---

## Deployment

### Same office / VPN
Run on one machine and share the local IP with your team:
```bash
streamlit run app.py --server.port 8501 --server.address 0.0.0.0
```
Teammates access it at `http://<your-local-IP>:8501`.

### Railway — recommended for remote teams (~$5/mo)
Railway provides a persistent disk so the SQLite database survives redeploys.

1. Fork or push this repo to your GitHub account
2. Go to [railway.app](https://railway.app) → **New Project** → **Deploy from GitHub**
3. Select this repository — Railway auto-detects Python and uses the included `Procfile`
4. You get a public HTTPS URL in under a minute

> ⚠️ **Streamlit Community Cloud is not recommended** for this app. Its ephemeral
> filesystem wipes `submissions.db` on every redeploy, losing all CSM data and user accounts.

---

## Scoring Reference

### Client Health Score

| Dimension | Weight | What drives it |
|-----------|--------|----------------|
| Utilization | 25% | % of product being used |
| Engagement | 20% | Engagement level (High / Medium / Low) |
| Support | 20% | Open tickets and escalations |
| NPS | 15% | Net Promoter Score (0–10) |
| Exec Support | 10% | Strength of executive sponsor |
| Onboarding | 10% | Whether onboarding is complete |

### Renewal Risk Score

Higher score = lower risk (safer renewal).

| Signal | Weight | What drives it |
|--------|--------|----------------|
| Renewal Window | 25% | Days until contract end |
| Headcount Change | 15% | Whether the client org is growing or shrinking |
| Exec Support | 15% | Strength of executive sponsor |
| Support Sentiment | 15% | Overall support interaction sentiment |
| AI Risk | 10% | Whether the client is discussing AI-driven headcount reduction |
| Auto-Renewal | 8% | Whether the contract auto-renews |
| Overdue Invoices | 7% | Number of unpaid invoices |
| QBR Recency | 5% | How recently a QBR was held |

---

## About

Built by **[Jose Guillermo Picon Hernandez](https://www.linkedin.com/in/joseguillermop)** — Project Manager, Data Analyst, and CSM with hands-on experience managing BPO and staffing accounts.

This tool was built to solve a real problem I ran into: getting a consistent, data-driven view of account health and renewal risk across a CSM team — without relying on manual spreadsheets or expensive CRM add-ons. Everything here comes from actual CSM workflows: the scoring dimensions, the renewal signals, the growth pipeline, and the way data flows from admin setup to CSM input to dashboard.

---

## License

MIT — see [LICENSE](LICENSE).
