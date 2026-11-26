"""Generate a deterministic, fictional retail dataset into the DuckDB `raw` schema.

Every value is synthetic. "Larkspur Retail" is an invented company.

Optional fault injection (--inject-faults) adds known data-quality defects so the
data-quality agent can be tested against ground truth:
  * duplicate order_id rows
  * null customer emails
  * order_items that reference a product_id that does not exist
"""

from __future__ import annotations

import argparse
import random
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb

SEED = 42
REGIONS = {
    "South": ["Chennai", "Bengaluru", "Hyderabad", "Kochi"],
    "West": ["Mumbai", "Pune", "Ahmedabad"],
    "North": ["Delhi", "Jaipur", "Lucknow"],
    "East": ["Kolkata", "Bhubaneswar"],
}
CATEGORIES = {
    "Grocery": (40, 600),
    "Electronics": (900, 45000),
    "Apparel": (300, 4000),
    "Home": (200, 9000),
    "Beauty": (150, 2500),
}
CHANNELS = ["store", "web", "app"]
STATUSES = ["completed"] * 90 + ["returned"] * 6 + ["cancelled"] * 4


def build(db_path: Path, inject_faults: bool, n_customers: int = 2000, n_orders: int = 30000) -> dict:
    rnd = random.Random(SEED)
    con = duckdb.connect(str(db_path))
    con.execute("create schema if not exists raw")

    stores = []
    sid = 1
    for region, cities in REGIONS.items():
        for city in cities:
            stores.append((sid, f"Larkspur {city}", city, region, date(2022, 1, 1) + timedelta(days=rnd.randint(0, 600))))
            sid += 1

    products = []
    for pid in range(1, 201):
        cat = rnd.choice(list(CATEGORIES))
        lo, hi = CATEGORIES[cat]
        price = round(rnd.uniform(lo, hi), 2)
        cost = round(price * rnd.uniform(0.55, 0.8), 2)
        products.append((pid, f"{cat} item {pid:03d}", cat, price, cost))

    customers = []
    start = date(2023, 1, 1)
    for cid in range(1, n_customers + 1):
        signup = start + timedelta(days=rnd.randint(0, 900))
        tier = rnd.choices(["bronze", "silver", "gold"], weights=[70, 22, 8])[0]
        email = f"customer{cid}@example.com"
        if inject_faults and cid % 97 == 0:
            email = None
        customers.append((cid, f"Customer {cid}", email, rnd.choice(stores)[2], tier, signup))

    orders, items = [], []
    item_id = 1
    first = datetime(2024, 1, 1)
    span_days = 730
    for oid in range(1, n_orders + 1):
        # mild growth + weekend lift
        day = int(span_days * (rnd.random() ** 0.85))
        ts = first + timedelta(days=day, minutes=rnd.randint(8 * 60, 22 * 60))
        if ts.weekday() >= 5 and rnd.random() < 0.15:
            ts += timedelta(minutes=30)
        cust = rnd.randint(1, n_customers)
        store = rnd.choice(stores)
        channel = rnd.choices(CHANNELS, weights=[55, 25, 20])[0]
        status = rnd.choice(STATUSES)
        orders.append((oid, cust, store[0] if channel == "store" else None, channel, status, ts))
        for _ in range(rnd.choices([1, 2, 3, 4], weights=[45, 30, 17, 8])[0]):
            p = rnd.choice(products)
            qty = rnd.choices([1, 2, 3], weights=[75, 20, 5])[0]
            discount = rnd.choice([0, 0, 0, 0.05, 0.1, 0.15])
            pid = p[0]
            if inject_faults and item_id % 1501 == 0:
                pid = 9999  # orphan product reference
            items.append((item_id, oid, pid, qty, p[3], discount))
            item_id += 1

    if inject_faults:
        orders.extend(orders[i] for i in range(10, 2000, 400))  # 5 duplicate order rows

    con.execute("create or replace table raw.stores (store_id int, store_name varchar, city varchar, region varchar, opened_on date)")
    con.executemany("insert into raw.stores values (?,?,?,?,?)", stores)
    con.execute("create or replace table raw.products (product_id int, product_name varchar, category varchar, list_price double, unit_cost double)")
    con.executemany("insert into raw.products values (?,?,?,?,?)", products)
    con.execute("create or replace table raw.customers (customer_id int, full_name varchar, email varchar, home_city varchar, loyalty_tier varchar, signup_date date)")
    con.executemany("insert into raw.customers values (?,?,?,?,?,?)", customers)
    con.execute("create or replace table raw.orders (order_id int, customer_id int, store_id int, channel varchar, status varchar, ordered_at timestamp)")
    con.executemany("insert into raw.orders values (?,?,?,?,?,?)", orders)
    con.execute("create or replace table raw.order_items (order_item_id int, order_id int, product_id int, quantity int, unit_price double, discount_pct double)")
    con.executemany("insert into raw.order_items values (?,?,?,?,?,?)", items)
    con.close()
    return {"stores": len(stores), "products": len(products), "customers": len(customers),
            "orders": len(orders), "order_items": len(items), "faults_injected": inject_faults}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="warehouse/larkspur.duckdb")
    ap.add_argument("--inject-faults", action="store_true")
    args = ap.parse_args()
    path = Path(args.db)
    path.parent.mkdir(parents=True, exist_ok=True)
    print(build(path, args.inject_faults))


if __name__ == "__main__":
    main()
