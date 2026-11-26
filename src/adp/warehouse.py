"""Warehouse adapters. Agents depend on the ``Warehouse`` protocol, not on a vendor."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Protocol

import duckdb


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]

    def as_dicts(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, r, strict=True)) for r in self.rows]


class Warehouse(Protocol):
    dialect: str

    def query(self, sql: str) -> QueryResult: ...


class DuckDBWarehouse:
    """Local development warehouse. Opened read-only so agents cannot mutate data."""

    dialect = "duckdb"

    def __init__(self, path: str):
        self.path = path

    def query(self, sql: str) -> QueryResult:
        con = duckdb.connect(self.path, read_only=True)
        try:
            cur = con.execute(sql)
            cols = [d[0] for d in cur.description]
            return QueryResult(cols, cur.fetchall())
        finally:
            con.close()


class BigQueryWarehouse:
    """Production warehouse. Requires the ``bigquery`` extra and application-default credentials.

    Table names in agent SQL (marts.x) are qualified to the configured project. A
    maximum-bytes-billed cap stops a runaway query from becoming a runaway bill.
    """

    dialect = "bigquery"

    def __init__(self, project: str, max_bytes_billed: int = 2 * 1024**3):
        from google.cloud import bigquery  # optional dependency

        self._bq = bigquery
        self.client = bigquery.Client(project=project)
        self.max_bytes_billed = max_bytes_billed

    def query(self, sql: str) -> QueryResult:
        cfg = self._bq.QueryJobConfig(maximum_bytes_billed=self.max_bytes_billed,
                                      default_dataset=None)
        rows = list(self.client.query(sql, job_config=cfg).result())
        cols = list(rows[0].keys()) if rows else []
        return QueryResult(cols, [tuple(r.values()) for r in rows])


def from_env() -> Warehouse:
    if os.getenv("ADP_TARGET", "dev") == "prod":
        return BigQueryWarehouse(project=os.environ["ADP_GCP_PROJECT"])
    return DuckDBWarehouse(os.getenv("ADP_DUCKDB_PATH", "warehouse/larkspur.duckdb"))
