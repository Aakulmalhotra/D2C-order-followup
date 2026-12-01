"""D2C Order Follow-up Automation - Streamlit UI.   Run:  streamlit run app.py"""
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

from engine import db, service
from engine.config import (CATEGORIES, DEFAULT_RULES, MANAGER_USER, PRIORITIES, SAMPLE_AS_OF,
                           SAMPLE_FILE, TASK_STATUSES)

st.set_page_config(page_title="D2C Order Follow-up", page_icon="📦", layout="wide")
db.init_db()
FMT = db.FMT


def flash(kind, msg):
    st.session_state["flash"] = (kind, msg)


def show_flash():
    if "flash" in st.session_state:
        kind, msg = st.session_state.pop("flash")
        getattr(st, kind)(msg)


# ---- first run: auto-load the sample dataset so the app works out of the box --------------
with db.connect() as c:
    if c.execute("SELECT COUNT(*) FROM uploads").fetchone()[0] == 0 and SAMPLE_FILE.exists():
        db.set_clock(c, "simulated", datetime.strptime(SAMPLE_AS_OF, FMT))
        service.process_upload(c, SAMPLE_FILE.name, SAMPLE_FILE.read_bytes(), MANAGER_USER)

with db.connect() as c:
    now = db.get_now(c)
    employees = sorted({r[0] for r in c.execute(
        "SELECT assigned_employee FROM orders WHERE assigned_employee IS NOT NULL "
        "UNION SELECT assigned_to FROM tasks") if r[0]} - {"Unassigned"})
    rules = db.get_rules(c)
    clock_mode = db.get_setting(c, "clock_mode", "simulated")

# ---- sidebar: user + clock ------------------------------------------------------------
with st.sidebar:
    st.title("📦 Order Follow-up")
    user = st.selectbox("Acting as (responsible user)", [MANAGER_USER] + employees,
                        help="Recorded in the audit trail. Only the manager can reassign tasks.")
    is_manager = user == MANAGER_USER
    st.caption("Role: **Manager**" if is_manager else "Role: **Employee** (can update own tasks)")
    st.divider()
    st.subheader("🕒 App clock")
    mode = st.radio("Clock mode", ["simulated", "live"], index=["simulated", "live"].index(clock_mode),
                    format_func=lambda m: "Simulated (sample data)" if m == "simulated" else "Live (system time)")
    if mode != clock_mode:
        with db.connect() as c:
            db.set_clock(c, mode, now if mode == "simulated" else None)
            created, resolved = service.run_engine(c)
        flash("success", f"Clock switched to {mode}. New tasks: {created}, auto-resolved: {resolved}.")
        st.rerun()
    st.metric("App time now", now.strftime("%d-%b-%Y %H:%M"))
    if mode == "simulated":
        cols = st.columns(3)
        for col, (label, delta) in zip(cols, [("+1 h", 1), ("+6 h", 6), ("+1 day", 24)]):
            if col.button(label, width="stretch"):
                with db.connect() as c:
                    db.set_clock(c, "simulated", now + timedelta(hours=delta))
                    created, resolved = service.run_engine(c)
                flash("info", f"Clock advanced {label}. Rules re-run: {created} new task(s), {resolved} auto-resolved.")
                st.rerun()
        if st.button("Reset clock to sample time", width="stretch"):
            with db.connect() as c:
                db.set_clock(c, "simulated", datetime.strptime(SAMPLE_AS_OF, FMT))
                service.run_engine(c)
            st.rerun()

show_flash()
with db.connect() as c:
    tasks = service.tasks_df(c)
    n_orders = c.execute("SELECT COUNT(*) FROM orders").fetchone()[0]

tab_dash, tab_tasks, tab_upload, tab_issues, tab_report, tab_audit, tab_rules = st.tabs(
    ["📊 Dashboard", "✅ Tasks", "⬆️ Upload", "🧹 Data issues", "📄 Daily report", "🧾 Audit trail", "⚙️ Rules"])

# =============================================================== DASHBOARD
with tab_dash:
    with st.expander("Filters", expanded=True):
        f1, f2, f3, f4 = st.columns(4)
        omin = tasks["order_date"].min().date() if tasks["order_date"].notna().any() else now.date()
        omax = max(tasks["order_date"].max().date(), now.date()) if tasks["order_date"].notna().any() else now.date()
        dr = f1.date_input("Order date range", (omin, omax), min_value=omin - timedelta(days=60), max_value=omax)
        cats = f2.multiselect("Exception type", list(CATEGORIES.values()))
        emps = f3.multiselect("Employee", sorted(tasks["assigned_to"].dropna().unique()))
        pris = f4.multiselect("Priority", PRIORITIES)
    start, end = (dr[0], dr[1]) if isinstance(dr, tuple) and len(dr) == 2 else (None, None)
    ft = service.apply_filters(tasks, start, end, cats, emps, pris)
    pending = ft[ft["status"] != "Resolved"]

    with db.connect() as c:
        o = pd.read_sql_query("SELECT order_id, order_date, assigned_employee FROM orders", c)
    o["order_date"] = pd.to_datetime(o["order_date"])
    if start and end:
        o = o[o["order_date"].isna() | ((o["order_date"].dt.date >= start) & (o["order_date"].dt.date <= end))]
    if emps:
        o = o[o["assigned_employee"].isin(emps)]
    with db.connect() as c:
        rows_total = c.execute("SELECT COALESCE(SUM(rows_total),0) FROM uploads").fetchone()[0]

    m = st.columns(6)
    m[0].metric("Total orders", len(o), help=f"{rows_total} rows uploaded in total across all files")
    m[1].metric("Orders needing attention", pending["order_id"].nunique())
    m[2].metric("Open tasks", int((pending["status"] == "Open").sum()))
    m[3].metric("In progress", int((pending["status"] == "In Progress").sum()))
    m[4].metric("Overdue tasks", int(pending["overdue"].sum()))
    m[5].metric("High priority pending", int((pending["priority"] == "High").sum()))

    cA, cB = st.columns(2)
    with cA:
        st.subheader("Exceptions by category")
        if len(ft):
            ct = ft.assign(state=ft["status"].map(lambda s: "Resolved" if s == "Resolved" else "Pending")) \
                   .pivot_table(index="category", columns="state", values="task_id", aggfunc="count", fill_value=0)
            st.bar_chart(ct)
        else:
            st.info("No exceptions for the selected filters.")
    with cB:
        st.subheader("Employee-wise pending tasks")
        if len(pending):
            et = pending.assign(kind=pending["overdue"].map({True: "Overdue", False: "On time"})) \
                        .pivot_table(index="assigned_to", columns="kind", values="task_id", aggfunc="count", fill_value=0)
            st.bar_chart(et)
            st.dataframe(pending.groupby("assigned_to").agg(pending=("task_id", "count"),
                         overdue=("overdue", "sum"), high=("priority", lambda s: (s == "High").sum())),
                         width="stretch")
        else:
            st.info("Nothing pending.")

    st.subheader("🚨 High-priority cases requiring immediate action")
    hp = pending[pending["priority"] == "High"].sort_values(["overdue", "deadline"], ascending=[False, True])
    st.dataframe(hp[["task_id", "order_id", "customer_name", "phone", "category", "reason", "assigned_to",
                     "action", "deadline", "status", "overdue"]], width="stretch", hide_index=True)

# =============================================================== TASKS
with tab_tasks:
    st.subheader("Exception tasks")
    t1, t2, t3, t4 = st.columns(4)
    sf = t1.multiselect("Status", TASK_STATUSES, default=["Open", "In Progress"], key="t_status")
    cf = t2.multiselect("Category", list(CATEGORIES.values()), key="t_cat")
    pf = t3.multiselect("Priority", PRIORITIES, key="t_pri")
    ef = t4.multiselect("Assignee", sorted(tasks["assigned_to"].dropna().unique()), key="t_emp")
    only_over = st.checkbox("Overdue only")
    view = tasks.copy()
    if sf: view = view[view["status"].isin(sf)]
    if cf: view = view[view["category"].isin(cf)]
    if pf: view = view[view["priority"].isin(pf)]
    if ef: view = view[view["assigned_to"].isin(ef)]
    if only_over: view = view[view["overdue"]]
    view = view.sort_values(["overdue", "deadline"], ascending=[False, True])
    st.caption(f"{len(view)} task(s)")
    st.dataframe(view[["task_id", "order_id", "customer_name", "phone", "order_value", "category", "reason",
                       "priority", "assigned_to", "action", "deadline", "status", "overdue"]],
                 width="stretch", hide_index=True)

    st.markdown("#### Update a task")
    if len(view) == 0:
        st.info("No tasks match the filters.")
    else:
        ids = view["task_id"].tolist()
        tid = st.selectbox("Task", ids, format_func=lambda i: f"#{i} · {view.set_index('task_id').loc[i, 'order_id']} · "
                           f"{view.set_index('task_id').loc[i, 'category']} · {view.set_index('task_id').loc[i, 'assigned_to']}")
        row = tasks.set_index("task_id").loc[tid]
        st.write(f"**{row['customer_name']}** · {row['phone']} · ₹{row['order_value']:,.0f} · {row['payment_type']} · "
                 f"Order status: {row['order_status']}")
        st.write(f"**Reason:** {row['reason']}  \n**Action:** {row['action']}  \n"
                 f"**Deadline:** {row['deadline']:%d-%b-%Y %H:%M}" + ("  🔴 OVERDUE" if row["overdue"] else ""))
        can_edit = is_manager or row["assigned_to"] == user
        if not can_edit:
            st.warning("Only the manager or the assignee can update this task.")
        else:
            a, b = st.columns(2)
            with a.form("status_form"):
                ns = st.selectbox("Status", TASK_STATUSES, index=TASK_STATUSES.index(row["status"]))
                if st.form_submit_button("Update status"):
                    try:
                        with db.connect() as c:
                            changed = service.update_status(c, int(tid), ns, user)
                        flash("success" if changed else "info", "Status updated." if changed else "No change.")
                        st.rerun()
                    except ValueError as e:
                        st.error(str(e))
            with b.form("reassign_form"):
                if is_manager:
                    pool = sorted(set(employees) | {"Unassigned"})
                    ne = st.selectbox("Reassign to", pool, index=pool.index(row["assigned_to"]) if row["assigned_to"] in pool else 0)
                    custom = st.text_input("…or new employee name (optional)")
                    rd = st.checkbox("Reset deadline if overdue", value=True)
                    if st.form_submit_button("Reassign"):
                        try:
                            with db.connect() as c:
                                service.reassign(c, int(tid), custom or ne, user, rd)
                            flash("success", f"Task #{tid} reassigned to {custom or ne}.")
                            st.rerun()
                        except ValueError as e:
                            st.error(str(e))
                else:
                    st.info("Reassigning is restricted to the manager.")
                    st.form_submit_button("Reassign", disabled=True)

# =============================================================== UPLOAD
with tab_upload:
    st.subheader("Import orders (CSV or Excel)")
    st.caption("Required columns: Order ID, Order Date, Customer Name, Phone Number, Order Value, Payment Type, "
               "Order Status, Dispatch Date, Expected Delivery Date, Assigned Employee. "
               "Re-uploading a file never creates duplicate tasks; orders are updated by Order ID.")
    up = st.file_uploader("Choose file", type=["csv", "xlsx", "xls"])
    cu1, cu2, cu3 = st.columns([1, 1, 2])
    if cu1.button("Process upload", type="primary", disabled=up is None):
        try:
            with db.connect() as c:
                res = service.process_upload(c, up.name, up.getvalue(), user)
            flash("success", f"Processed **{up.name}**: {res['rows']} rows → {res['orders_loaded']} orders loaded, "
                  f"{res['issues']} data issue(s) in {res['rows_with_issues']} row(s), "
                  f"{res['duplicates_rejected']} duplicate row(s) rejected, {res['tasks_created']} new task(s), "
                  f"{res['tasks_auto_resolved']} auto-resolved."
                  + (" ⚠️ This exact file was uploaded before - no duplicate tasks were created." if res["repeat_file"] else ""))
            st.rerun()
        except ValueError as e:
            st.error(f"Upload rejected: {e}")
        except Exception as e:
            st.error(f"Unexpected error while processing the file: {e}")
    if cu2.button("Load sample dataset"):
        with db.connect() as c:
            res = service.process_upload(c, SAMPLE_FILE.name, SAMPLE_FILE.read_bytes(), user)
        flash("success", f"Sample loaded ({res['rows']} rows). New tasks: {res['tasks_created']}.")
        st.rerun()
    st.markdown("#### Upload history")
    with db.connect() as c:
        st.dataframe(pd.read_sql_query(
            "SELECT upload_id, filename, uploaded_at, rows_total, orders_loaded, rows_with_issues, duplicates_rejected, "
            "tasks_created, tasks_auto_resolved, repeat_file, user FROM uploads ORDER BY upload_id DESC", c),
            width="stretch", hide_index=True)

# =============================================================== DATA ISSUES
with tab_issues:
    st.subheader("Data issues found during import")
    with db.connect() as c:
        di = pd.read_sql_query(
            "SELECT d.upload_id, u.filename, d.row_num, d.order_id, d.issue_type, d.field, d.detail "
            "FROM data_issues d JOIN uploads u USING(upload_id) ORDER BY d.upload_id DESC, d.row_num", c)
    if di.empty:
        st.success("No data issues.")
    else:
        sel = st.multiselect("Issue type", sorted(di["issue_type"].unique()))
        last_only = st.checkbox("Latest upload only", value=False)
        if sel: di = di[di["issue_type"].isin(sel)]
        if last_only: di = di[di["upload_id"] == di["upload_id"].max()]
        st.dataframe(di, width="stretch", hide_index=True)
        st.download_button("Download data issues (CSV)", di.to_csv(index=False), "data_issues.csv", "text/csv")

# =============================================================== REPORT
with tab_report:
    st.subheader("Daily exception report")
    rdate = st.date_input("Report date (for 'new exceptions')", now.date())
    with db.connect() as c:
        rep = service.daily_report(c, rdate)
    counts = rep.groupby("section").size()
    st.write(" · ".join(f"**{k}**: {v}" for k, v in counts.items()))
    st.dataframe(rep, width="stretch", hide_index=True)
    st.download_button("⬇️ Download report (CSV)", rep.to_csv(index=False),
                       f"daily_exception_report_{rdate.isoformat()}.csv", "text/csv", type="primary")

# =============================================================== AUDIT
with tab_audit:
    st.subheader("Audit trail")
    with db.connect() as c:
        au = pd.read_sql_query("SELECT audit_id, ts AS timestamp, app_time, order_id, task_id, action, old_value, "
                               "new_value, user, note FROM audit ORDER BY audit_id DESC", c)
    q = st.text_input("Search by order ID")
    if q: au = au[au["order_id"].str.contains(q, case=False, na=False)]
    st.dataframe(au, width="stretch", hide_index=True)
    st.download_button("Download audit trail (CSV)", au.to_csv(index=False), "audit_trail.csv", "text/csv")

# =============================================================== RULES
with tab_rules:
    st.subheader("Business rules")
    if not is_manager:
        st.info("Only the manager can change rules.")
    with st.form("rules"):
        r = dict(rules)
        c1, c2, c3 = st.columns(3)
        r["unconfirmed_hours"] = c1.number_input("Rule 1 – unconfirmed after (hours)", 0.0, 168.0, float(rules["unconfirmed_hours"]), 0.5)
        r["dispatch_hours"] = c2.number_input("Rule 2 – dispatch within (hours)", 0.0, 720.0, float(rules["dispatch_hours"]), 1.0)
        r["high_value_threshold"] = c3.number_input("Rule 5 – high value above (₹)", 0.0, 1e7, float(rules["high_value_threshold"]), 100.0)
        st.caption("Task response SLAs (hours from detection → task deadline)")
        sc = st.columns(6)
        for col, code in zip(sc, CATEGORIES):
            r[f"sla_{code}"] = col.number_input(CATEGORIES[code], 0.5, 720.0, float(rules[f"sla_{code}"]), 0.5)
        ok = st.form_submit_button("Save rules & re-run engine", disabled=not is_manager)
    if ok:
        with db.connect() as c:
            db.save_rules(c, r)
            created, resolved = service.run_engine(c, user)
        flash("success", f"Rules saved. Engine re-run: {created} new task(s), {resolved} auto-resolved.")
        st.rerun()
    if is_manager and st.button("Restore default rules"):
        with db.connect() as c:
            db.save_rules(c, dict(DEFAULT_RULES)); service.run_engine(c, user)
        st.rerun()
    st.caption("Priority logic: Unconfirmed High if >8 h · Dispatch delay High if >2× limit · Shipment delay High if >3 days late, "
               "Medium 1–3 days, Low <1 day · Failed delivery & High-value overdue always High · Data correction Low.")
