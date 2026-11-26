"""Synthetic snapshots from a single support shift, after each promised delivery date."""
ORDERS = {
    "HYD-1001": "dispatched",
    "HYD-1002": "processing",
    "HYD-1003": "dispatched",
    "HYD-1004": "processing",
}
SOURCES = {
    "warehouse": {
        "HYD-1001": "handed_over",
        "HYD-1002": "stock_shortage",
        "HYD-1003": "handed_over",
        "HYD-1004": "handed_over",
    },
    "carrier": {
        "HYD-1001": "weather_hold",
        "HYD-1002": "no_scan",
        "HYD-1003": "delivered",
        "HYD-1004": "no_scan",
    },
}
OUTCOMES = {
    "weather_hold": ("carrier_delay", "Carrier operations", "Request a revised delivery estimate from the carrier."),
    "stock_shortage": ("warehouse_delay", "Inventory team", "Confirm replenishment or an available substitute."),
    "delivered": ("delivery_recorded", "Customer support", "Confirm receipt with the customer and request proof of delivery if disputed."),
}
REVIEW = ("needs_review", "Fulfilment support", "Reconcile the warehouse handover with the carrier scans before promising a delivery date.")


def assess(evidence: dict[str, str]):
    for source, status in evidence.items():
        if source == "carrier" and status in {"weather_hold", "delivered"}:
            return OUTCOMES[status]
        if source == "warehouse" and status == "stock_shortage":
            return OUTCOMES[status]
    return REVIEW if {"carrier", "warehouse"} <= evidence.keys() else None
