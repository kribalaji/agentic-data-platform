"""Data-quality checks. Deterministic SQL owned by the platform, never written by an LLM.

Each check returns a CheckResult with a severity. The data-quality agent only
explains and prioritises these results; it does not decide pass or fail.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date

from adp.warehouse import Warehouse


@dataclass
class CheckResult:
    name: str
    table: str
    status: str  # pass | warn | fail
    observed: float
    threshold: float
    detail: str

    def to_dict(self) -> dict:
        return asdict(self)


def _scalar(wh: Warehouse, sql: str) -> float:
    v = wh.query(sql).rows[0][0]
    return float(v or 0)


def duplicate_keys(wh: Warehouse, table: str, key: str, threshold: int = 0) -> CheckResult:
    n = _scalar(wh, f"select count(*) - count(distinct {key}) from {table}")
    return CheckResult(f"duplicate_{key}", table, "fail" if n > threshold else "pass", n, threshold,
                       f"{int(n)} duplicate {key} values")


def null_rate(wh: Warehouse, table: str, column: str, max_rate: float) -> CheckResult:
    rate = _scalar(wh, f"select avg(case when {column} is null then 1.0 else 0 end) from {table}")
    status = "warn" if rate > max_rate else "pass"
    return CheckResult(f"null_rate_{column}", table, status, round(rate, 4), max_rate,
                       f"{rate:.2%} of {column} values are null (limit {max_rate:.2%})")


def orphans(wh: Warehouse, child: str, fk: str, parent: str, pk: str) -> CheckResult:
    n = _scalar(wh, f"select count(*) from {child} c left join {parent} p on c.{fk} = p.{pk} "
                    f"where p.{pk} is null and c.{fk} is not null")
    return CheckResult(f"orphan_{fk}", child, "fail" if n else "pass", n, 0,
                       f"{int(n)} rows reference a {fk} missing from {parent}")


def freshness(wh: Warehouse, table: str, column: str, as_of: date, max_lag_days: int) -> CheckResult:
    lag = _scalar(wh, f"select date_diff('day', max(cast({column} as date)), date '{as_of}') from {table}")
    status = "fail" if lag > max_lag_days else "pass"
    return CheckResult(f"freshness_{column}", table, status, lag, max_lag_days,
                       f"latest {column} is {int(lag)} day(s) before {as_of}")


def volume_anomaly(wh: Warehouse, table: str, date_col: str, z_limit: float = 3.0) -> CheckResult:
    """Compare the latest day's row count with the trailing 28-day mean (z-score)."""
    sql = f"""
    with daily as (
        select cast({date_col} as date) d, count(*) n from {table} group by 1
    ), latest as (select max(d) d from daily),
    hist as (
        select avg(n) mu, stddev_samp(n) sd from daily, latest
        where daily.d < latest.d and daily.d >= latest.d - interval 28 day
    )
    select (select n from daily where d = (select d from latest)), mu, sd from hist
    """
    n, mu, sd = wh.query(sql).rows[0]
    z = 0.0 if not sd else (float(n) - float(mu)) / float(sd)
    status = "warn" if abs(z) > z_limit else "pass"
    return CheckResult("volume_anomaly", table, status, round(z, 2), z_limit,
                       f"latest day has {n} rows vs 28-day mean {float(mu):.1f} (z={z:.2f})")


def run_suite(wh: Warehouse, as_of: date = date(2025, 12, 31)) -> list[CheckResult]:
    return [
        duplicate_keys(wh, "raw.orders", "order_id"),
        null_rate(wh, "raw.customers", "email", max_rate=0.005),
        orphans(wh, "raw.order_items", "product_id", "raw.products", "product_id"),
        freshness(wh, "marts.fct_order_items", "order_date", as_of, max_lag_days=2),
        volume_anomaly(wh, "marts.fct_orders", "order_date"),
        duplicate_keys(wh, "marts.fct_orders", "order_id"),
    ]
