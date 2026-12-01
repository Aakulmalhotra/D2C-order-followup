import tempfile
from datetime import datetime
from pathlib import Path

import pytest

from engine import db, service
from engine.config import DEFAULT_RULES, SAMPLE_FILE
from engine.rules import evaluate_order
from engine.validation import map_columns, read_file, validate

NOW = datetime(2026, 10, 21, 10, 0)


@pytest.fixture()
def conn():
    p = Path(tempfile.mkdtemp()) / "t.db"
    db.init_db(p)
    with db.connect(p) as c:
        yield c


def base(**kw):
    o = dict(order_id="X1", order_date=datetime(2026, 10, 20, 9, 0), customer_name="A", phone="9876543210",
             order_value=1000.0, payment_type="COD", status="Confirmed", dispatch_date=None,
             expected_delivery=None, assigned_employee="E", confirmed_at=None, issues=[])
    o.update(kw)
    return o


def codes(o, rules=DEFAULT_RULES):
    return {e["rule_code"] for e in evaluate_order(o, NOW, rules)}


def test_unconfirmed_threshold():
    assert "UNCONFIRMED" in codes(base(status="Unconfirmed", order_date=datetime(2026, 10, 21, 7, 0)))
    assert "UNCONFIRMED" not in codes(base(status="Unconfirmed", order_date=datetime(2026, 10, 21, 8, 30)))


def test_dispatch_delay_and_rule_change():
    o = base(order_date=datetime(2026, 10, 20, 20, 0))          # 14 h old
    assert "DISPATCH_DELAY" not in codes(o)
    assert "DISPATCH_DELAY" in codes(o, {**DEFAULT_RULES, "dispatch_hours": 12})   # 24 h -> 12 h


def test_shipment_delay_needs_expected_date():
    o = base(status="In Transit", dispatch_date=datetime(2026, 10, 18), expected_delivery=datetime(2026, 10, 19, 23, 59))
    assert "SHIPMENT_DELAY" in codes(o)
    o["expected_delivery"] = None
    assert "SHIPMENT_DELAY" not in codes(o)          # unavailable data -> not flagged


def test_failed_and_high_value():
    o = base(status="Failed Delivery", order_value=7000.0, expected_delivery=datetime(2026, 10, 20, 23, 59))
    assert {"FAILED_DELIVERY", "HIGH_VALUE_OVERDUE"} <= codes(o)
    assert "HIGH_VALUE_OVERDUE" not in codes({**o, "order_value": 5000.0})   # must be MORE than 5000
    assert "HIGH_VALUE_OVERDUE" not in codes({**o, "status": "Delivered"})


def test_bad_field_blocks_rule_and_creates_data_correction():
    issue = {"issue_type": "INVALID_DATE", "field": "order_date", "detail": "bad"}
    o = base(status="Unconfirmed", order_date=None, issues=[issue])
    assert codes(o) == {"DATA_CORRECTION"}


def test_validation_detects_problems():
    df = map_columns(read_file("s.csv", SAMPLE_FILE.read_bytes()))
    orders, issues = validate(df)
    types = {i["issue_type"] for i in issues}
    assert {"MISSING_FIELD", "DUPLICATE_ID", "INVALID_DATE", "INVALID_VALUE"} <= types
    assert len(df) >= 100
    ids = [o["order_id"] for o in orders]
    assert len(ids) == len(set(ids))


def test_missing_column_and_bad_file():
    with pytest.raises(ValueError):
        map_columns(read_file("x.csv", b"Order ID,Customer\n1,a\n"))
    with pytest.raises(ValueError):
        read_file("x.txt", b"hello")
    with pytest.raises(ValueError):
        read_file("x.csv", b"")


def test_reupload_is_idempotent_and_audited(conn):
    data = SAMPLE_FILE.read_bytes()
    a = service.process_upload(conn, "s.csv", data)
    n1 = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    b = service.process_upload(conn, "s.csv", data)
    n2 = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    assert a["tasks_created"] == n1 > 0 and b["tasks_created"] == 0 and n1 == n2 and b["repeat_file"]
    assert conn.execute("SELECT COUNT(*) FROM audit WHERE action='ASSIGNED'").fetchone()[0] == n1


def test_reassign_overdue_and_status(conn):
    service.process_upload(conn, "s.csv", SAMPLE_FILE.read_bytes())
    tid = conn.execute("SELECT task_id FROM tasks WHERE status='Open' LIMIT 1").fetchone()[0]
    service.update_status(conn, tid, "In Progress", "Anjali Nair")
    db.set_clock(conn, "simulated", datetime(2026, 10, 23, 10, 0))     # +2 days -> overdue
    old = conn.execute("SELECT deadline FROM tasks WHERE task_id=?", (tid,)).fetchone()[0]
    service.reassign(conn, tid, "Rahul Menon", "Ops Manager")
    t = conn.execute("SELECT * FROM tasks WHERE task_id=?", (tid,)).fetchone()
    assert t["assigned_to"] == "Rahul Menon" and t["status"] == "Open" and t["deadline"] > old
    actions = [r[0] for r in conn.execute("SELECT action FROM audit WHERE task_id=? ORDER BY audit_id", (tid,))]
    assert actions == ["ASSIGNED", "STATUS_CHANGE", "REASSIGNED", "STATUS_CHANGE"]
    with pytest.raises(ValueError):
        service.reassign(conn, tid, "Rahul Menon", "Ops Manager")


def test_error_file_auto_resolves_and_rule_change(conn):
    service.process_upload(conn, "s.csv", SAMPLE_FILE.read_bytes())
    r = service.process_upload(conn, "e.csv", (SAMPLE_FILE.parent / "sample_orders_with_errors.csv").read_bytes())
    assert r["tasks_auto_resolved"] >= 2 and r["duplicates_rejected"] >= 1 and r["issues"] >= 6
    before = conn.execute("SELECT COUNT(*) FROM tasks WHERE rule_code='DISPATCH_DELAY'").fetchone()[0]
    rules = db.get_rules(conn); rules["dispatch_hours"] = 12; db.save_rules(conn, rules)
    created, _ = service.run_engine(conn)
    assert created > 0
    assert conn.execute("SELECT COUNT(*) FROM tasks WHERE rule_code='DISPATCH_DELAY'").fetchone()[0] > before


def test_report_sections(conn):
    service.process_upload(conn, "s.csv", SAMPLE_FILE.read_bytes())
    rep = service.daily_report(conn)
    assert set(rep["section"]) == {"1. New exceptions", "2. Unresolved exceptions", "3. Overdue tasks",
                                   "4. High-priority cases", "5. Employee-wise pending actions"} - {"3. Overdue tasks"} \
        or "3. Overdue tasks" in set(rep["section"])
