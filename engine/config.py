"""Static configuration + default (editable) business rules."""
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "d2c.db"
SAMPLE_FILE = BASE_DIR / "data" / "sample_orders.csv"
SAMPLE_AS_OF = "2026-10-21 10:00:00"   # simulated "now" the sample data was built around
MANAGER_USER = "Ops Manager"
SYSTEM_USER = "System (rule engine)"

# Rules the manager can change from the UI (stored in the DB, so changes persist).
DEFAULT_RULES = {
    "unconfirmed_hours": 2,        # Rule 1: unconfirmed for more than N hours
    "dispatch_hours": 24,          # Rule 2: confirmed but not dispatched within N hours
    "high_value_threshold": 5000,  # Rule 5: orders worth more than Rs N
    # Response SLA (hours from detection) -> task deadline
    "sla_UNCONFIRMED": 2,
    "sla_DISPATCH_DELAY": 4,
    "sla_SHIPMENT_DELAY": 24,
    "sla_FAILED_DELIVERY": 2,
    "sla_HIGH_VALUE_OVERDUE": 4,
    "sla_DATA_CORRECTION": 24,
}

CATEGORIES = {
    "UNCONFIRMED": "Unconfirmed order",
    "DISPATCH_DELAY": "Dispatch delay",
    "SHIPMENT_DELAY": "Shipment delay",
    "FAILED_DELIVERY": "Failed delivery",
    "HIGH_VALUE_OVERDUE": "High-value overdue",
    "DATA_CORRECTION": "Data correction",
}

PRIORITIES = ["High", "Medium", "Low"]
TASK_STATUSES = ["Open", "In Progress", "Resolved"]

# ---- order status handling -------------------------------------------------
STATUS_ALIASES = {
    "unconfirmed": "Unconfirmed", "pending": "Unconfirmed", "new": "Unconfirmed",
    "awaiting confirmation": "Unconfirmed", "pending confirmation": "Unconfirmed",
    "confirmed": "Confirmed",
    "dispatched": "Dispatched", "shipped": "Dispatched", "picked up": "Dispatched",
    "in transit": "In Transit", "intransit": "In Transit",
    "out for delivery": "Out for Delivery", "ofd": "Out for Delivery",
    "delivered": "Delivered",
    "failed delivery": "Failed Delivery", "delivery failed": "Failed Delivery",
    "failed": "Failed Delivery", "undelivered": "Failed Delivery", "ndr": "Failed Delivery",
    "cancelled": "Cancelled", "canceled": "Cancelled",
    "rto": "RTO", "returned": "RTO", "returned to origin": "RTO",
}
IN_SHIPMENT = {"Dispatched", "In Transit", "Out for Delivery"}
TERMINAL = {"Delivered", "Cancelled", "RTO"}
UNDELIVERED_ACTIVE = {"Confirmed", "Failed Delivery"} | IN_SHIPMENT

# ---- upload column handling ------------------------------------------------
REQUIRED_COLUMNS = ["order_id", "order_date", "customer_name", "phone", "order_value",
                    "payment_type", "status", "dispatch_date", "expected_delivery",
                    "assigned_employee"]
OPTIONAL_COLUMNS = ["confirmed_at"]   # if present, dispatch SLA is measured from confirmation
COLUMN_ALIASES = {
    "order_id": ["orderid", "order", "orderno", "ordernumber", "id"],
    "order_date": ["orderdate", "orderdatetime", "orderplacedat", "createdat", "orderedon", "date"],
    "customer_name": ["customername", "customer", "name"],
    "phone": ["phone", "phonenumber", "mobile", "mobilenumber", "contact", "contactnumber"],
    "order_value": ["ordervalue", "amount", "value", "ordertotal", "total", "ordervalueinr"],
    "payment_type": ["paymenttype", "payment", "paymentmode", "paymentmethod"],
    "status": ["orderstatus", "status"],
    "dispatch_date": ["dispatchdate", "dispatchedon", "shippeddate", "dispatchdatetime"],
    "expected_delivery": ["expecteddeliverydate", "expecteddelivery", "edd", "deliverydate"],
    "assigned_employee": ["assignedemployee", "assignedto", "employee", "owner"],
    "confirmed_at": ["confirmedat", "confirmationtime", "confirmeddate", "confirmationdate"],
}
