"""Reads an uploaded CSV/Excel file and validates it row by row.

Detects: missing mandatory fields, duplicate order IDs, invalid dates, invalid
phone / amount / payment type / status, and date-logic or status conflicts.
Nothing here raises for bad *data* -- bad data becomes an issue record. Only a
structurally unusable file (unreadable, missing columns) raises ValueError.
"""
from __future__ import annotations
import io
import math
import re
import warnings
from datetime import datetime

import pandas as pd

from .config import (COLUMN_ALIASES, IN_SHIPMENT, OPTIONAL_COLUMNS, REQUIRED_COLUMNS,
                     STATUS_ALIASES)

_BLANK = {"", "nan", "nat", "none", "null", "-", "n/a", "na"}
INVALID = object()   # sentinel: value present but unparseable


def is_blank(v) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and math.isnan(v):
        return True
    return str(v).strip().lower() in _BLANK


def _norm_header(h) -> str:
    return re.sub(r"[^a-z0-9]", "", str(h).lower())


def read_file(name: str, data: bytes) -> pd.DataFrame:
    """Load CSV / XLSX bytes into a DataFrame of raw objects."""
    lower = name.lower()
    try:
        if lower.endswith(".csv"):
            for enc in ("utf-8-sig", "latin-1"):
                try:
                    df = pd.read_csv(io.BytesIO(data), dtype=object, keep_default_na=False, encoding=enc)
                    break
                except UnicodeDecodeError:
                    continue
        elif lower.endswith((".xlsx", ".xlsm", ".xls")):
            df = pd.read_excel(io.BytesIO(data), dtype=object)
        else:
            raise ValueError("Unsupported file type. Please upload a .csv or .xlsx file.")
    except ValueError:
        raise
    except Exception as e:  # corrupt file, empty file, etc.
        raise ValueError(f"Could not read the file: {e}") from e
    if df.empty:
        raise ValueError("The file has no data rows.")
    return df


def map_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Rename headers to canonical names; raise if a required column is absent."""
    lookup = {}
    for canon, aliases in COLUMN_ALIASES.items():
        lookup[_norm_header(canon)] = canon
        for a in aliases:
            lookup.setdefault(a, canon)
    rename = {}
    for col in df.columns:
        canon = lookup.get(_norm_header(col))
        if canon and canon not in rename.values():
            rename[col] = canon
    df = df.rename(columns=rename)
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError("Missing required column(s): " + ", ".join(missing) +
                         ". Expected headers: " + ", ".join(REQUIRED_COLUMNS))
    keep = REQUIRED_COLUMNS + [c for c in OPTIONAL_COLUMNS if c in df.columns]
    return df[keep]


# ---------------------------------------------------------------- parsers
def parse_dt(v, end_of_day_if_date_only=False):
    """Return datetime, None (blank) or INVALID."""
    if is_blank(v):
        return None
    try:
        if isinstance(v, (datetime, pd.Timestamp)):
            ts = pd.Timestamp(v)
            date_only = ts.hour == ts.minute == ts.second == 0
        elif isinstance(v, (int, float)):
            if not 20000 < float(v) < 80000:
                return INVALID
            ts = pd.Timestamp("1899-12-30") + pd.to_timedelta(float(v), unit="D")
            date_only = float(v).is_integer()
        else:
            s = str(v).strip()
            date_only = not re.search(r"\d{1,2}:\d{2}", s)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ts = pd.to_datetime(s, dayfirst=True)   # dd/mm/yyyy friendly (India)
        if pd.isna(ts):
            return INVALID
        dt = ts.to_pydatetime().replace(tzinfo=None)
        if end_of_day_if_date_only and date_only:
            dt = dt.replace(hour=23, minute=59, second=59)
        if not 2000 <= dt.year <= 2100:
            return INVALID
        return dt
    except Exception:
        return INVALID


def clean_phone(v):
    if is_blank(v):
        return None
    digits = re.sub(r"\D", "", str(int(v)) if isinstance(v, float) and v == int(v) else str(v))
    if len(digits) > 10 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits if re.fullmatch(r"[6-9]\d{9}", digits) else INVALID


def clean_amount(v):
    if is_blank(v):
        return None
    try:
        s = re.sub(r"[₹,\s]|rs\.?|inr", "", str(v).lower())
        x = float(s)
        return x if x > 0 and math.isfinite(x) else INVALID
    except ValueError:
        return INVALID


def clean_payment(v):
    if is_blank(v):
        return None
    s = str(v).strip().lower().replace(" ", "")
    if s in ("prepaid", "paid", "online"):
        return "Prepaid"
    if s in ("cod", "cashondelivery"):
        return "COD"
    return INVALID


def clean_status(v):
    if is_blank(v):
        return None
    return STATUS_ALIASES.get(re.sub(r"\s+", " ", str(v).strip().lower()), INVALID)


def clean_order_id(v) -> str | None:
    if is_blank(v):
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def clean_text(v):
    return None if is_blank(v) else re.sub(r"\s+", " ", str(v).strip())


# ---------------------------------------------------------------- main
def validate(df: pd.DataFrame):
    """Returns (orders, issues).

    orders: list of clean dicts (one per unique order id) each with an 'issues' list.
    issues: flat list of dicts {row_num, order_id, issue_type, field, detail} for the
            whole file (including rejected duplicate rows and rows without an order id).
    """
    rows, issues = [], []
    seen: dict[str, list[int]] = {}

    def add(row_num, oid, typ, field, detail, order=None):
        item = {"row_num": row_num, "order_id": oid, "issue_type": typ, "field": field, "detail": detail}
        issues.append(item)
        if order is not None:
            order["issues"].append(item)

    for i, (_, r) in enumerate(df.iterrows()):
        row_num = i + 2   # +2 -> spreadsheet row (header is row 1)
        oid = clean_order_id(r["order_id"])
        if oid is None:
            add(row_num, None, "MISSING_FIELD", "order_id",
                "Order ID is missing - row cannot be tracked; fix and re-upload.")
            continue
        key = oid.upper()
        seen.setdefault(key, []).append(row_num)
        o = {"order_id": oid, "row_num": row_num, "issues": [], "_dup": len(seen[key]) > 1}
        o["order_date"] = parse_dt(r["order_date"])
        o["customer_name"] = clean_text(r["customer_name"])
        o["phone"] = clean_phone(r["phone"])
        o["order_value"] = clean_amount(r["order_value"])
        o["payment_type"] = clean_payment(r["payment_type"])
        o["status"] = clean_status(r["status"])
        o["dispatch_date"] = parse_dt(r["dispatch_date"], True)
        o["expected_delivery"] = parse_dt(r["expected_delivery"], True)
        o["assigned_employee"] = clean_text(r["assigned_employee"])
        o["confirmed_at"] = parse_dt(r["confirmed_at"]) if "confirmed_at" in df.columns else None
        o["_raw"] = {k: ("" if is_blank(r[k]) else str(r[k])) for k in df.columns}
        rows.append(o)

    orders = []
    for o in rows:
        oid, rn = o["order_id"], o["row_num"]
        # duplicates: first occurrence is kept, later copies are rejected
        if o["_dup"]:
            first = rows_by_id(rows, oid)[0]
            same = all(first[k] == o[k] for k in ("order_date", "customer_name", "phone", "order_value",
                                                   "payment_type", "status", "dispatch_date",
                                                   "expected_delivery", "assigned_employee"))
            add(rn, oid, "DUPLICATE_ID", "order_id",
                f"Duplicate of row {first['row_num']} ({'identical copy' if same else 'CONFLICTING data'}); "
                "row ignored, first occurrence kept.")
            continue
        n = len(seen[oid.upper()])
        if n > 1:
            add(rn, oid, "DUPLICATE_ID", "order_id",
                f"Order ID appears {n} times in file (rows {', '.join(map(str, seen[oid.upper()]))}); "
                "first occurrence used - confirm which record is correct.", o)

        labels = {"order_date": "Order date", "customer_name": "Customer name", "phone": "Phone number",
                  "order_value": "Order value", "payment_type": "Payment type", "status": "Order status",
                  "assigned_employee": "Assigned employee", "dispatch_date": "Dispatch date",
                  "expected_delivery": "Expected delivery date"}
        for f, lab in labels.items():
            if o[f] is None and f not in ("dispatch_date", "expected_delivery"):
                add(rn, oid, "MISSING_FIELD", f, f"{lab} is missing.", o)
            elif o[f] is INVALID:
                typ = "INVALID_DATE" if f in ("order_date", "dispatch_date", "expected_delivery") else "INVALID_VALUE"
                add(rn, oid, typ, f, f"{lab} has an invalid value: '{o['_raw'].get(f, '')}'.", o)
                o[f] = None

        # conditional requirements depend on status
        st = o["status"]
        if st in IN_SHIPMENT | {"Delivered"} and o["dispatch_date"] is None and not _has_issue(o, "dispatch_date"):
            add(rn, oid, "MISSING_FIELD", "dispatch_date", f"Dispatch date is required when status is {st}.", o)
        if st in IN_SHIPMENT | {"Failed Delivery"} and o["expected_delivery"] is None and not _has_issue(o, "expected_delivery"):
            add(rn, oid, "MISSING_FIELD", "expected_delivery", f"Expected delivery date is required when status is {st}.", o)
        if st in ("Unconfirmed", "Confirmed") and o["dispatch_date"] is not None:
            add(rn, oid, "STATUS_CONFLICT", "dispatch_date",
                f"Status is {st} but a dispatch date is present - status or date is wrong.", o)
        # date logic
        od = o["order_date"]
        if od and o["dispatch_date"] and o["dispatch_date"] < od:
            add(rn, oid, "INVALID_DATE", "dispatch_date", "Dispatch date is earlier than order date.", o)
        if od and o["expected_delivery"] and o["expected_delivery"] < od.replace(hour=0, minute=0, second=0):
            add(rn, oid, "INVALID_DATE", "expected_delivery", "Expected delivery date is earlier than order date.", o)
        orders.append(o)
    return orders, issues


def rows_by_id(rows, oid):
    return [r for r in rows if r["order_id"].upper() == oid.upper()]


def _has_issue(o, field):
    return any(i["field"] == field for i in o["issues"])
