"""SQLite persistence (orders, tasks, audit trail, uploads, data issues, settings)."""
from __future__ import annotations
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from .config import DB_PATH, DEFAULT_RULES, SAMPLE_AS_OF

FMT = "%Y-%m-%d %H:%M:%S"

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders(
  order_id TEXT PRIMARY KEY, order_date TEXT, customer_name TEXT, phone TEXT, order_value REAL,
  payment_type TEXT, status TEXT, dispatch_date TEXT, expected_delivery TEXT,
  assigned_employee TEXT, confirmed_at TEXT, issues TEXT DEFAULT '[]',
  last_upload_id INTEGER, updated_at TEXT);
CREATE TABLE IF NOT EXISTS tasks(
  task_id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL, rule_code TEXT NOT NULL,
  category TEXT, reason TEXT, priority TEXT, assigned_to TEXT, action TEXT, deadline TEXT,
  status TEXT NOT NULL DEFAULT 'Open', created_at TEXT, updated_at TEXT,
  UNIQUE(order_id, rule_code));              -- one task per order per rule: no duplicates on re-upload
CREATE TABLE IF NOT EXISTS audit(
  audit_id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, app_time TEXT, order_id TEXT, task_id INTEGER,
  action TEXT, old_value TEXT, new_value TEXT, user TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS uploads(
  upload_id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT, sha256 TEXT, uploaded_at TEXT,
  rows_total INTEGER, orders_loaded INTEGER, rows_with_issues INTEGER, duplicates_rejected INTEGER,
  tasks_created INTEGER, tasks_auto_resolved INTEGER, repeat_file INTEGER, user TEXT);
CREATE TABLE IF NOT EXISTS data_issues(
  id INTEGER PRIMARY KEY AUTOINCREMENT, upload_id INTEGER, row_num INTEGER, order_id TEXT,
  issue_type TEXT, field TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""


@contextmanager
def connect(path=None):
    conn = sqlite3.connect(str(path or DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(path=None):
    p = path or DB_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    with connect(p) as c:
        c.executescript(SCHEMA)


# ---- settings / clock ------------------------------------------------------
def get_setting(conn, key, default=None):
    r = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(r["value"]) if r else default


def set_setting(conn, key, value):
    conn.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, json.dumps(value)))


def get_rules(conn) -> dict:
    return {**DEFAULT_RULES, **get_setting(conn, "rules", {})}


def save_rules(conn, rules: dict):
    set_setting(conn, "rules", rules)


def get_now(conn) -> datetime:
    """The app's notion of 'now'. Simulated by default so the sample data stays meaningful."""
    if get_setting(conn, "clock_mode", "simulated") == "live":
        return datetime.now().replace(microsecond=0)
    return datetime.strptime(get_setting(conn, "sim_now", SAMPLE_AS_OF), FMT)


def set_clock(conn, mode: str, sim_now: datetime | None = None):
    set_setting(conn, "clock_mode", mode)
    if sim_now is not None:
        set_setting(conn, "sim_now", sim_now.strftime(FMT))


# ---- audit -----------------------------------------------------------------
def audit(conn, order_id, task_id, action, old, new, user, note=""):
    conn.execute(
        "INSERT INTO audit(ts,app_time,order_id,task_id,action,old_value,new_value,user,note) VALUES(?,?,?,?,?,?,?,?,?)",
        (datetime.now().strftime(FMT), get_now(conn).strftime(FMT), order_id, task_id, action,
         None if old is None else str(old), None if new is None else str(new), user, note))
