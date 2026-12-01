# 📦 D2C Order Follow-up Automation System

A working internal tool (Python · Streamlit · SQLite) that imports daily order files, automatically detects orders
that need attention, turns each into an assigned task with a priority and deadline, and keeps a full audit trail –
so orders stop getting lost in Excel sheets and WhatsApp threads.

## Run locally (3 commands)
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py                                    # opens http://localhost:8501
```
On first start the app **auto-loads `data/sample_orders.csv`** (136 rows), so it works with no live-system access.
Tasks, audit records, rules and uploads are stored in `data/d2c.db` (SQLite) and survive refreshes/restarts.
Delete that file to reset.

### Share a link
* **Streamlit Community Cloud (free):** push this repo to GitHub → https://share.streamlit.io → *New app* →
  pick the repo, branch `main`, file `app.py` → Deploy. *(SQLite on free hosting is ephemeral – data resets when the
  app restarts; fine for a demo, use Postgres for production.)*
* **Temporary public URL from your laptop:** run the app, then `cloudflared tunnel --url http://localhost:8501`
  (or `ngrok http 8501`).
* **Docker:** `docker build -t d2c . && docker run -p 8501:8501 -v $(pwd)/data:/app/data d2c`

### Tests
`python -m pytest -q` (11 tests: each rule, thresholds, rule change, validation, idempotent re-upload, reassignment, audit, report).

## Features → assignment requirements
| Requirement | Where |
|---|---|
| A. Import CSV/Excel, flag missing fields, duplicate IDs, invalid dates | **Upload** + **Data issues** tabs (`engine/validation.py`) |
| B. Rule engine (5 rules) with reason, priority, next action | `engine/rules.py` (pure functions) |
| C. Tasks: customer, reason, priority, assignee, action, deadline, status; manager reassign / status update | **Tasks** tab |
| D. Dashboard + filters (date, type, employee, priority) | **Dashboard** tab |
| E. Daily exception report (CSV) | **Daily report** tab |
| F. Audit trail (order, action, timestamp, user) | **Audit trail** tab (`audit` table) |
| Sample data ≥100 orders with seeded exceptions | `data/sample_orders.csv` (`generate_sample_data.py`) |

## Rules (editable in the ⚙️ Rules tab – persisted)
1. **Unconfirmed** > 2 h → Medium (High if > 8 h). Action: call customer to confirm.
2. **Dispatch delay**: Confirmed, no dispatch date, > 24 h → Medium (High if > 2× limit). Clock starts at the optional
   `Confirmed At` column if present, otherwise at order date.
3. **Shipment delay**: Dispatched / In Transit / Out for Delivery and expected delivery passed → Low (<1 day late),
   Medium (1–3 days), High (>3 days).
4. **Failed delivery** → High, immediate.
5. **High-value overdue**: value > ₹5,000, still undelivered after expected date → High.
6. **Data correction**: any record with bad/missing data. A rule is **never evaluated on missing or invalid inputs**;
   the order gets a Data-correction task instead.

Task deadline = detection time + response SLA (configurable per category). Overdue = not Resolved and past deadline.

## Key design decisions
* **No duplicate tasks:** `UNIQUE(order_id, rule_code)` in the DB + an idempotent reconcile (`run_engine`). Re-uploading
  the same file creates 0 new tasks (and is flagged as a repeat file via SHA-256). Orders are upserted by Order ID.
* **Self-healing:** if a later upload (or rule change) shows the condition is gone (e.g. status → Delivered), the task is
  auto-resolved and audited as *System*.
* **Duplicates inside a file:** first occurrence is kept, copies are rejected and logged (identical vs conflicting),
  and the kept order gets a Data-correction task.
* **Reassigning an overdue task:** assignee changes, status resets to Open, deadline is reset from now (optional tick-box);
  all of it is written to the audit trail.
* **Simulated clock:** sample data is built around **21-Oct-2026 10:00**. Use *+1 h / +6 h / +1 day* in the sidebar to watch tasks
  become overdue and new delays appear; switch to *Live* for real time.
* **Roles:** "Acting as" selector (Manager vs employee). Manager reassigns / edits rules; employees update their own tasks.
  This is a prototype – there is no password login.
* Date-only values are read day-first (dd/mm/yyyy) and expected-delivery dates are treated as end-of-day.

## Live-interview cheat sheet
1. *Upload a dirty file:* Upload tab → `data/sample_orders_with_errors.csv` → see summary + **Data issues** tab.
2. *Change a rule:* ⚙️ Rules → Rule 2 from 24 → 12 → Save (engine re-runs, new Dispatch-delay tasks appear; rule is in `engine/rules.py` / `DEFAULT_RULES` in `engine/config.py`).
3. *Duplicate tasks on re-upload:* see "Key design decisions" – DB unique key + idempotent reconcile + file hash.
4. *Overdue reassign:* sidebar **+1 day** → Tasks → tick *Overdue only* → select task → Reassign (as Ops Manager) → check **Audit trail**.

## Business impact (for the 5-minute demo)
1. **Less manual work:** no more scanning sheets / pinging colleagues – one upload produces a prioritised, assigned worklist and a CSV report.
2. **Nothing forgotten:** every exception becomes a task with an owner and deadline; overdue tasks surface on the dashboard; resolved only by a person or when data proves it.
3. **Effectiveness metrics:** % orders confirmed within 2 h, % dispatched within SLA, average exception age / time-to-resolve,
   overdue-task rate, failed-delivery → re-delivered rate, RTO/cancellation rate, high-value orders delivered late.
4. **Time saved/day** ≈ (orders reviewed manually × seconds per order check) + (status pings × minutes each) − (minutes to upload + work the list).
   Measure it with a 1-week time study before/after, then use tasks-per-day from the audit trail. E.g. 300 orders × 20 s = 100 min of scanning + 20 pings × 3 min = 60 min,
   minus ~15 min of tool use ⇒ **≈ 2.4 h/day** (illustrative numbers – replace with measured ones).
5. **Limitations:** file-based (no live courier/ERP/WhatsApp feeds); no real authentication; SQLite single-instance; confirmation time not in
   standard data (falls back to order date); failed-delivery time unknown, so SLA starts at detection; no reminders/notifications;
   a resolved task is not re-opened if the same problem persists (keeps the list free of repeats).

## Project layout
```
app.py                      Streamlit UI
engine/config.py            statuses, column aliases, default rules
engine/validation.py        file reading + row validation
engine/rules.py             rule engine (pure functions)
engine/db.py                SQLite schema, settings, clock, audit helper
engine/service.py           upload pipeline, task reconcile, reassign, reports
generate_sample_data.py     regenerates the sample CSVs
data/sample_orders.csv      136 rows (normal + seeded exceptions + bad records)
data/sample_orders_with_errors.csv   second file for the dirty-upload demo
tests/test_engine.py
```
