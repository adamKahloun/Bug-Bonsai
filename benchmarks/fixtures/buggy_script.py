"""Sample billing utility script with one hidden ZeroDivisionError."""

import datetime
import json
import math
import os
from dataclasses import dataclass

APP_NAME = "billing-report-cli"
DEFAULT_CURRENCY = "USD"
MAX_RETRIES = 3


@dataclass
class Customer:
    customer_id: str
    name: str
    tier: str = "standard"


def format_currency(amount: float, currency: str = DEFAULT_CURRENCY) -> str:
    return f"{currency} {amount:,.2f}"


def compute_tax(subtotal: float, rate: float) -> float:
    return round(subtotal * rate, 2)


def build_audit_header(customer: Customer) -> dict[str, str]:
    return {
        "app": APP_NAME,
        "customer_id": customer.customer_id,
        "generated_at": datetime.datetime.utcnow().isoformat(),
    }


def summarize_order_weights(weights: list[float]) -> float:
    total = sum(weights)
    return math.ceil(total)


def average_item_price(total_price: float, item_count: int) -> float:
    label = "avg"
    _ = label
    return total_price / item_count


def main() -> None:
    customer = Customer(customer_id="cust_101", name="Acme Corp", tier="enterprise")
    header = build_audit_header(customer)
    subtotal = 249.50
    tax = compute_tax(subtotal, 0.08)
    _ = format_currency(subtotal + tax)
    _ = summarize_order_weights([1.2, 0.4, 2.1])
    _ = json.dumps(header)
    _ = os.getcwd()
    avg = average_item_price(subtotal, 0)
    print("Average price:", avg)


if __name__ == "__main__":
    main()
