"""Orchestration: ingest an upload, reconcile exceptions into tasks, task updates, reports."""
from __future__ import annotations
import hashlib
import json
from datetime import datetime, timedelta

import pandas as pd

from . import db
from .config import CATEGORIES, MANAGER_USER, SYSTEM_USER, TASK_STATUSES
from .rules import deadline_for, evaluate_order
from .validation import map_columns, read_file, validate

FMT = db.FMT
ORDER_COLS = ["order_date", "dispatch_date", "expected_delivery", "confirmed_at"]


def _s(dt):
    return dt.strftime(FMT) if dt else None


def _load_order(row) -> dict:
    o = dict(row)
    for c in ORDER_COLS:
        o[c] = datetime.strptime(o[c], FMT) if o.get(c) else None
    o["issues"] = json.loads(o.get("issues") or "[]")
    return o


# ------------------------------------------------------------------ ingest
def process_upload(conn, filename: str, data: bytes, user: str = MANAGER_USER) -> dict:
    """Validate file -> upsert orders -> store data issues -> run rule engine. Returns a summary."""
    df = map_columns(read_file(filename, data))          # may raise ValueError (shown to the user)
    sha = hashlib.sha256(data).hexdigest()
    repeat = conn.execute("SELECT 1 FROM uploads WHERE sha256=?", (sha,)).fetchone() is not None
    orders, issues = validate(df)
    now = db.get_now(conn)

    cur = conn.execute(
        "INSERT INTO uploads(filename,sha256,uploaded_at,rows_total,repeat_file,user) VALUES(?,?,?,?,?,?)",
        (filename, sha, datetime.now().strftime(FMT), len(df), int(repeat), user))
    upload_id = cur.lastrowid

    for o in orders:
        conn.execute(
            """INSERT INTO orders(order_id,order_date,customer_name,phone,order_value,payment_type,status,
                 dispatch_date,expected_delivery,assigned_employee,confirmed_at,issues,last_upload_id,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(order_id) DO UPDATE SET order_date=excluded.order_date,
                 customer_name=excluded.customer_name, phone=excluded.phone, order_value=excluded.order_value,
                 payment_type=excluded.payment_type, status=excluded.status, dispatch_date=excluded.dispatch_date,
                 expected_delivery=excluded.expected_delivery, assigned_employee=excluded.assigned_employee,
                 confirmed_at=excluded.confirmed_at, issues=excluded.issues,
                 last_upload_id=excluded.last_upload_id, updated_at=excluded.updated_at""",
            (o["order_id"], _s(o["order_date"]), o["customer_name"], o["phone"], o["order_value"],
             o["payment_type"], o["status"], _s(o["dispatch_date"]), _s(o["expected_delivery"]),
             o["assigned_employee"], _s(o["confirmed_at"]), json.dumps(o["issues"]), upload_id, _s(now)))
    for i in issues:
        conn.execute("INSERT INTO data_issues(upload_id,row_num,order_id,issue_type,field,detail) VALUES(?,?,?,?,?,?)",
                     (upload_id, i["row_num"], i["order_id"], i["issue_type"], i["field"], i["detail"]))

    created, resolved = run_engine(conn, user=SYSTEM_USER)
    dup_rejected = sum(1 for i in issues if i["issue_type"] == "DUPLICATE_ID" and "row ignored" in i["detail"])
    bad_rows = len({i["row_num"] for i in issues})
    conn.execute("""UPDATE uploads SET orders_loaded=?, rows_with_issues=?, duplicates_rejected=?,
                    tasks_created=?, tasks_auto_resolved=? WHERE upload_id=?""",
                 (len(orders), bad_rows, dup_rejected, created, resolved, upload_id))
    return dict(upload_id=upload_id, rows=len(df), orders_loaded=len(orders), rows_with_issues=bad_rows,
                duplicates_rejected=dup_rejected, issues=len(issues), tasks_created=created,
                tasks_auto_resolved=resolved, repeat_file=repeat)


# ------------------------------------------------------------------ engine
def run_engine(conn, user: str = SYSTEM_USER) -> tuple[int, int]:
    """Reconcile desired exceptions with stored tasks. Idempotent: running it twice creates nothing new.

    * new exception            -> create task (UNIQUE(order_id, rule_code) prevents duplicates)
    * existing open task       -> refresh reason/priority only (assignee/status/deadline untouched)
    * condition no longer true -> task auto-resolved + audited
    """
    now, rules = db.get_now(conn), db.get_rules(conn)
    existing = {(r["order_id"], r["rule_code"]): r for r in conn.execute("SELECT * FROM tasks")}
    desired, created = set(), 0
    for row in conn.execute("SELECT * FROM orders").fetchall():
        o = _load_order(row)
        for ex in evaluate_order(o, now, rules):
            key = (o["order_id"], ex["rule_code"])
            desired.add(key)
            if key in existing:
                t = existing[key]
                if t["status"] != "Resolved":
                    conn.execute("UPDATE tasks SET reason=?, priority=? WHERE task_id=?",
                                 (ex["reason"], ex["priority"], t["task_id"]))
                continue
            assignee = o.get("assigned_employee") or "Unassigned"
            cur = conn.execute(
                """INSERT INTO tasks(order_id,rule_code,category,reason,priority,assigned_to,action,deadline,
                   status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,'Open',?,?)""",
                (o["order_id"], ex["rule_code"], CATEGORIES[ex["rule_code"]], ex["reason"], ex["priority"],
                 assignee, ex["action"], _s(deadline_for(ex["rule_code"], now, rules)), _s(now), _s(now)))
            db.audit(conn, o["order_id"], cur.lastrowid, "ASSIGNED", None, assignee, user,
                     f"Task created by rule {ex['rule_code']}")
            created += 1
    resolved = 0
    for key, t in existing.items():
        if key not in desired and t["status"] != "Resolved":
            conn.execute("UPDATE tasks SET status='Resolved', updated_at=? WHERE task_id=?", (_s(now), t["task_id"]))
            db.audit(conn, t["order_id"], t["task_id"], "STATUS_CHANGE", t["status"], "Resolved", user,
                     "Auto-resolved: exception condition no longer true in latest data/rules")
            resolved += 1
    return created, resolved


# ------------------------------------------------------------------ manual task actions
def update_status(conn, task_id: int, new_status: str, user: str):
    if new_status not in TASK_STATUSES:
        raise ValueError(f"Invalid status '{new_status}'.")
    t = conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
    if t is None:
        raise ValueError(f"Task {task_id} not found.")
    if t["status"] == new_status:
        return False
    now = db.get_now(conn)
    conn.execute("UPDATE tasks SET status=?, updated_at=? WHERE task_id=?", (new_status, _s(now), task_id))
    db.audit(conn, t["order_id"], task_id, "STATUS_CHANGE", t["status"], new_status, user)
    return True


def reassign(conn, task_id: int, new_employee: str, user: str, reset_deadline: bool = True):
    new_employee = (new_employee or "").strip()
    if not new_employee:
        raise ValueError("Please choose or enter an employee.")
    t = conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
    if t is None:
        raise ValueError(f"Task {task_id} not found.")
    if t["status"] == "Resolved":
        raise ValueError("Resolved tasks cannot be reassigned. Reopen the task first.")
    if t["assigned_to"] == new_employee:
        raise ValueError("Task is already assigned to this employee.")
    now, rules = db.get_now(conn), db.get_rules(conn)
    was_overdue = datetime.strptime(t["deadline"], FMT) < now
    new_deadline = t["deadline"]
    if reset_deadline and was_overdue:
        new_deadline = _s(deadline_for(t["rule_code"], now, rules))
    conn.execute("UPDATE tasks SET assigned_to=?, deadline=?, status='Open', updated_at=? WHERE task_id=?",
                 (new_employee, new_deadline, _s(now), task_id))
    note = ""
    if new_deadline != t["deadline"]:
        note = f"Task was overdue; deadline reset {t['deadline']} -> {new_deadline}"
    db.audit(conn, t["order_id"], task_id, "REASSIGNED", t["assigned_to"], new_employee, user, note)
    if t["status"] != "Open":
        db.audit(conn, t["order_id"], task_id, "STATUS_CHANGE", t["status"], "Open", user,
                 "Reset to Open on reassignment")


# ------------------------------------------------------------------ queries / reports
def tasks_df(conn) -> pd.DataFrame:
    now = db.get_now(conn)
    df = pd.read_sql_query(
        """SELECT t.task_id, t.order_id, o.customer_name, o.phone, o.order_value, o.payment_type,
                  o.status AS order_status, o.order_date, t.rule_code, t.category, t.reason, t.priority,
                  t.assigned_to, t.action, t.deadline, t.status, t.created_at
           FROM tasks t LEFT JOIN orders o ON o.order_id=t.order_id""", conn)
    for c in ("order_date", "deadline", "created_at"):
        df[c] = pd.to_datetime(df[c])
    df["overdue"] = (df["status"] != "Resolved") & (df["deadline"] < pd.Timestamp(now))
    return df


def apply_filters(df, start=None, end=None, categories=None, employees=None, priorities=None):
    if start is not None:
        df = df[df["order_date"].dt.date >= start]
    if end is not None:
        df = df[df["order_date"].dt.date <= end]
    if categories:
        df = df[df["category"].isin(categories)]
    if employees:
        df = df[df["assigned_to"].isin(employees)]
    if priorities:
        df = df[df["priority"].isin(priorities)]
    return df


REPORT_COLS = ["task_id", "order_id", "customer_name", "phone", "category", "reason", "priority",
               "assigned_to", "action", "deadline", "status", "overdue"]


def daily_report(conn, report_date=None) -> pd.DataFrame:
    """One long-format table; 'section' says which report list a row belongs to."""
    now = db.get_now(conn)
    rd = report_date or now.date()
    df = tasks_df(conn)
    unresolved = df[df["status"] != "Resolved"]
    sections = [
        ("1. New exceptions", df[df["created_at"].dt.date == rd]),
        ("2. Unresolved exceptions", unresolved),
        ("3. Overdue tasks", unresolved[unresolved["overdue"]]),
        ("4. High-priority cases", unresolved[unresolved["priority"] == "High"]),
        ("5. Employee-wise pending actions", unresolved.sort_values(["assigned_to", "deadline"])),
    ]
    parts = []
    for name, part in sections:
        p = part[REPORT_COLS].copy()
        p.insert(0, "section", name)
        parts.append(p)
    out = pd.concat(parts, ignore_index=True)
    out.insert(0, "report_date", rd.isoformat())
    out["deadline"] = out["deadline"].dt.strftime(FMT)
    return out
