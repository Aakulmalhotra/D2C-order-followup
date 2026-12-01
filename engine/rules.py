"""Pure rule engine: given one order + 'now' + rule settings -> list of exceptions.

No database access here, so the logic is easy to unit-test and to change.
A rule is only evaluated when ALL the fields it needs are present and valid;
otherwise the rule is skipped and the order gets a DATA_CORRECTION exception.
"""
from __future__ import annotations
from datetime import datetime, timedelta

from .config import IN_SHIPMENT, UNDELIVERED_ACTIVE


def _hours(a: datetime, b: datetime) -> float:
    return (a - b).total_seconds() / 3600


def _bad(o: dict, fields) -> bool:
    """True if any required field is missing/invalid (so the rule cannot be trusted)."""
    bad_fields = {i["field"] for i in o.get("issues", []) if i["issue_type"] != "DUPLICATE_ID"}
    return any(o.get(f) is None or f in bad_fields for f in fields)


def evaluate_order(o: dict, now: datetime, rules: dict) -> list[dict]:
    """o has parsed datetimes (or None). Returns exception dicts (rule_code, reason, priority, action)."""
    out = []
    st = o.get("status")
    od = o.get("order_date")

    # 1. Unconfirmed > N hours
    if st == "Unconfirmed" and not _bad(o, ["order_date", "status"]):
        age = _hours(now, od)
        if age > rules["unconfirmed_hours"]:
            out.append(dict(
                rule_code="UNCONFIRMED",
                reason=f"Order unconfirmed for {age:.1f} h (limit {rules['unconfirmed_hours']} h).",
                priority="High" if age > 8 else "Medium",
                action=f"Call customer on {o.get('phone') or 'phone n/a'} to confirm the order"
                       + (" (COD - confirm intent to prevent RTO)." if o.get("payment_type") == "COD" else ".")))

    # 2. Confirmed but not dispatched within N hours (clock starts at confirmation if known)
    if st == "Confirmed" and not _bad(o, ["order_date", "status"]) and not o.get("dispatch_date"):
        base = o.get("confirmed_at") or od
        age = _hours(now, base)
        if age > rules["dispatch_hours"]:
            out.append(dict(
                rule_code="DISPATCH_DELAY",
                reason=f"Confirmed but not dispatched after {age:.1f} h (limit {rules['dispatch_hours']} h).",
                priority="High" if age > 2 * rules["dispatch_hours"] else "Medium",
                action="Check with warehouse, pack and hand over to courier today."))

    # 3. Dispatched, expected delivery passed, not delivered
    if st in IN_SHIPMENT and not _bad(o, ["status", "expected_delivery", "dispatch_date"]):
        late_days = _hours(now, o["expected_delivery"]) / 24
        if late_days > 0:
            out.append(dict(
                rule_code="SHIPMENT_DELAY",
                reason=f"Shipment ({st}) is {late_days:.1f} day(s) past expected delivery "
                       f"{o['expected_delivery']:%d-%b-%Y}.",
                priority="High" if late_days > 3 else "Medium" if late_days >= 1 else "Low",
                action="Raise a ticket with the courier, get a revised ETA and update the customer."))

    # 4. Failed delivery attempt -> immediate follow-up
    if st == "Failed Delivery" and not _bad(o, ["status"]):
        out.append(dict(
            rule_code="FAILED_DELIVERY",
            reason="Delivery attempt failed - needs immediate follow-up.",
            priority="High",
            action=f"Call customer ({o.get('phone') or 'phone n/a'}) to confirm address/availability and "
                   "request courier re-attempt."))

    # 5. High-value order undelivered beyond expected delivery date
    if (st in UNDELIVERED_ACTIVE and not _bad(o, ["status", "order_value", "expected_delivery"])
            and o["order_value"] > rules["high_value_threshold"]
            and now > o["expected_delivery"]):
        out.append(dict(
            rule_code="HIGH_VALUE_OVERDUE",
            reason=f"High-value order (Rs {o['order_value']:,.0f} > Rs {rules['high_value_threshold']:,.0f}) "
                   f"still {st} after expected delivery {o['expected_delivery']:%d-%b-%Y}.",
            priority="High",
            action="Escalate to manager and courier; arrange priority delivery or replacement/refund plan."))

    # Data problems: tell someone to fix the record instead of guessing
    real_issues = [i for i in o.get("issues", [])]
    if real_issues:
        txt = "; ".join(f"{i['issue_type']}({i['field']}): {i['detail']}" for i in real_issues[:4])
        if len(real_issues) > 4:
            txt += f"; +{len(real_issues) - 4} more"
        out.append(dict(
            rule_code="DATA_CORRECTION",
            reason="Record needs data correction - rules relying on bad fields were not evaluated. " + txt,
            priority="Low",
            action="Correct the order record at source (see Data Issues tab) and re-upload."))
    return out


def deadline_for(rule_code: str, created: datetime, rules: dict) -> datetime:
    return created + timedelta(hours=rules.get(f"sla_{rule_code}", 24))
