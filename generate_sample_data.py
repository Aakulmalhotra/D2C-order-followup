"""Generates data/sample_orders.csv (>=100 orders with deliberate exceptions) and
data/sample_orders_with_errors.csv (a second file for the 'upload a dirty dataset' demo).

Reference 'now' for the sample is 21-Oct-2026 10:00 (the app's default simulated clock).
Run:  python generate_sample_data.py
"""
import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

random.seed(42)
NOW = datetime(2026, 10, 21, 10, 0)
OUT = Path(__file__).parent / "data"
EMP = ["Anjali Nair", "Rahul Menon", "Fathima Rizwan", "Arjun Das", "Sneha Pillai"]
FIRST = ["Aarav", "Vivaan", "Aditi", "Diya", "Ishaan", "Meera", "Rohan", "Kavya", "Nikhil", "Anaya", "Sana", "Joseph",
         "Neha", "Karthik", "Lakshmi", "Imran", "Priya", "Suresh", "Divya", "Manoj", "Nithya", "Faisal", "Ritu", "Gokul"]
LAST = ["Nair", "Menon", "Kumar", "Sharma", "Pillai", "Khan", "Thomas", "Das", "Iyer", "Reddy", "Singh", "Joshi", "Varma"]
HDR = ["Order ID", "Order Date", "Customer Name", "Phone Number", "Order Value", "Payment Type",
       "Order Status", "Dispatch Date", "Expected Delivery Date", "Assigned Employee"]
f = lambda d: d.strftime("%Y-%m-%d %H:%M") if d else ""
fd = lambda d: d.strftime("%Y-%m-%d") if d else ""
rows, n = [], [10000]


def order(status, hrs_ago, value=None, disp_ago=None, edd_offset_days=None, **kw):
    """hrs_ago: order placed this many hours before NOW. disp_ago: hours since dispatch.
    edd_offset_days: expected delivery relative to NOW date (negative = overdue)."""
    n[0] += 1
    od = NOW - timedelta(hours=hrs_ago)
    disp = NOW - timedelta(hours=disp_ago) if disp_ago is not None else None
    edd = (NOW + timedelta(days=edd_offset_days)) if edd_offset_days is not None else None
    r = {
        "Order ID": f"ORD-{n[0]}", "Order Date": f(od),
        "Customer Name": f"{random.choice(FIRST)} {random.choice(LAST)}",
        "Phone Number": f"{random.choice('6789')}{random.randint(10**8, 10**9 - 1)}",
        "Order Value": value if value is not None else random.choice([499, 799, 1199, 1499, 1999, 2499, 2999, 3499, 4299, 4799]),
        "Payment Type": random.choice(["Prepaid", "COD"]), "Order Status": status,
        "Dispatch Date": f(disp), "Expected Delivery Date": fd(edd), "Assigned Employee": random.choice(EMP)}
    r.update(kw)
    rows.append(r)
    return r


# ---- normal orders -------------------------------------------------------
for _ in range(45):   # delivered
    h = random.randint(72, 240)
    order("Delivered", h, disp_ago=h - random.randint(5, 20), edd_offset_days=-random.randint(1, 4))
for _ in range(14):   # in transit / dispatched, on time
    h = random.randint(30, 70)
    order(random.choice(["Dispatched", "In Transit", "Out for Delivery"]), h, disp_ago=random.randint(6, 24),
          edd_offset_days=random.randint(1, 4))
for _ in range(8):    # confirmed, still inside 24 h window
    order("Confirmed", random.randint(2, 20))
for _ in range(5):    # unconfirmed but fresh (< 2 h)
    order("Unconfirmed", random.choice([0.2, 0.5, 0.8, 1.1, 1.6]))
for _ in range(3):
    order("Cancelled", random.randint(30, 100))
order("RTO", 200, disp_ago=180, edd_offset_days=-6)
order("Delivered", 90, value=9800, disp_ago=70, edd_offset_days=-2)   # high value but delivered -> no flag

# ---- deliberately inserted exceptions ------------------------------------
for h in [2.5, 3, 4.5, 6, 9, 12, 20, 30]:                           # Rule 1 unconfirmed > 2 h
    order("Unconfirmed", h)
for h in [26, 28, 31, 36, 44, 50, 60, 75]:                          # Rule 2 dispatch delay
    order("Confirmed", h, edd_offset_days=2)
for d in [-1, -1, -2, -2, -3, -4, -5, -6, -8]:                      # Rule 3 shipment delay
    order(random.choice(["Dispatched", "In Transit", "Out for Delivery"]), 24 * (abs(d) + 3),
          disp_ago=24 * (abs(d) + 2), edd_offset_days=d)
for _ in range(7):                                                  # Rule 4 failed delivery
    order("Failed Delivery", random.randint(60, 120), disp_ago=random.randint(30, 80),
          edd_offset_days=random.choice([0, -1, 1]))
order("Failed Delivery", 100, value=7400, disp_ago=60, edd_offset_days=-1)          # failed + high value
for v, st, d in [(6200, "In Transit", -2), (8900, "Dispatched", -1), (12500, "Out for Delivery", -3),
                 (5400, "Failed Delivery", -2), (15999, "In Transit", -5), (7300, "Confirmed", -1)]:   # Rule 5
    order(st, 24 * (abs(d) + 3), value=v, disp_ago=None if st == "Confirmed" else 24 * (abs(d) + 2),
          edd_offset_days=d)
order("In Transit", 40, value=11000, disp_ago=20, edd_offset_days=2)   # high value but NOT late -> no flag

# ---- duplicate / incomplete / invalid records ----------------------------
dups = [rows[3], rows[20], rows[70]]
for d in dups:                                                       # exact duplicate order IDs
    rows.append(dict(d))
conflict = dict(rows[10]); conflict["Order Status"] = "Failed Delivery"; conflict["Customer Name"] += " (dup)"
rows.append(conflict)                                                # duplicate with CONFLICTING data
order("Confirmed", 10, **{"Phone Number": ""})                       # missing phone
order("Confirmed", 8, **{"Customer Name": ""})                       # missing customer
order("Dispatched", 30, disp_ago=10, edd_offset_days=1, **{"Assigned Employee": ""})   # missing employee
order("Confirmed", 6, **{"Payment Type": ""})
order("Unconfirmed", 5, **{"Order Value": ""})                       # missing value, otherwise a Rule-1 case
order("In Transit", 70, disp_ago=40, **{"Expected Delivery Date": ""})   # missing EDD -> shipment rule must NOT fire
order("Dispatched", 72, edd_offset_days=-2, **{"Dispatch Date": ""})     # missing dispatch date
order("Unconfirmed", 6, **{"Order Date": "31-02-2026 10:00"})        # impossible date -> rule 1 not evaluated
order("Confirmed", 40, **{"Order Date": "yesterday"})
order("In Transit", 50, disp_ago=20, **{"Expected Delivery Date": "2026-13-45"})
order("In Transit", 50, disp_ago=-30, edd_offset_days=1)             # dispatch after 'now' ...
rows[-1]["Dispatch Date"] = f(NOW - timedelta(hours=90))             # ... dispatch BEFORE order date
order("Confirmed", 12, **{"Phone Number": "98765"})                  # invalid phone
order("Confirmed", 12, **{"Order Value": "abc"})                     # invalid amount
order("Packed??", 12)                                                # unknown status
order("Confirmed", 30, disp_ago=5)                                   # Confirmed but has dispatch date (conflict)
for r in rows:                                                       # a few dd/mm/yyyy dates (mixed formats)
    pass
for r in random.sample([r for r in rows if r["Order Status"] == "Delivered"], 4):
    d = datetime.strptime(r["Order Date"], "%Y-%m-%d %H:%M")
    r["Order Date"] = d.strftime("%d/%m/%Y %H:%M")

random.shuffle(rows)
with open(OUT / "sample_orders.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=HDR); w.writeheader(); w.writerows(rows)
print("sample_orders.csv:", len(rows), "rows")

# ---- second file for the live 'dirty upload' demo -------------------------
ids = [r["Order ID"] for r in rows if r["Order Status"] == "Failed Delivery"][:2]
rows2 = []
n[0] = 20000
rows.clear()
order("Unconfirmed", 5)
order("Confirmed", 40)
order("In Transit", 50, disp_ago=30, edd_offset_days=-2)
order("Failed Delivery", 20, value=6100, disp_ago=10, edd_offset_days=0)
order("Confirmed", 9, **{"Phone Number": "", "Customer Name": ""})
order("Dispatched", 30, disp_ago=10, **{"Expected Delivery Date": "not a date"})
order("Confirmed", 4, **{"Order Value": "-500"})
order("Unconfirmed", 3, **{"Order Date": "45/13/2026"})
rows.append(dict(rows[0]))                                           # duplicate inside file
bad_empty = dict(rows[1]); bad_empty["Order ID"] = ""; rows.append(bad_empty)   # no order id
# updates to existing orders: first two failed deliveries are now Delivered -> tasks should auto-resolve
base = {r["Order ID"]: r for r in csv.DictReader(open(OUT / "sample_orders.csv", encoding="utf-8"))}
for i in ids:
    u = dict(base[i]); u["Order Status"] = "Delivered"; rows.append(u)
with open(OUT / "sample_orders_with_errors.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=HDR); w.writeheader(); w.writerows(rows)
print("sample_orders_with_errors.csv:", len(rows), "rows")
