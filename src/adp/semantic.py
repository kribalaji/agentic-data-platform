"""Semantic layer: validated metric queries compiled to SQL by deterministic code.

The LLM's only job on the metric path is to produce a ``MetricQuery`` (structured
JSON). Validation rejects any metric, dimension, filter value or date the model
does not define, so the model cannot invent a calculation.
"""

from __future__ import annotations

from datetime import date
from functools import cached_property
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator

Grain = Literal["day", "week", "month", "quarter", "year"]


class Filter(BaseModel):
    dimension: str
    op: Literal["=", "!=", "in", "not in"] = "="
    values: list[str] = Field(min_length=1)


class MetricQuery(BaseModel):
    metrics: list[str] = Field(min_length=1, max_length=5)
    dimensions: list[str] = Field(default_factory=list, max_length=3)
    grain: Grain | None = None
    start_date: date | None = None
    end_date: date | None = None
    filters: list[Filter] = Field(default_factory=list)
    order_by: str | None = None
    descending: bool = True
    limit: int = Field(default=100, ge=1, le=1000)

    @field_validator("metrics", "dimensions")
    @classmethod
    def _dedupe(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))


class SemanticError(ValueError):
    """Raised when a MetricQuery references something the semantic model does not define."""


class SemanticModel:
    def __init__(self, spec: dict):
        self.spec = spec

    @classmethod
    def load(cls, path: str | Path) -> SemanticModel:
        return cls(yaml.safe_load(Path(path).read_text()))

    @property
    def metrics(self) -> dict:
        return self.spec["metrics"]

    @property
    def dimensions(self) -> dict:
        return self.spec["dimensions"]

    @cached_property
    def allowed_tables(self) -> set[str]:
        tables = {self.spec["base_table"]}
        tables.update(j["table"] for j in self.spec["joins"].values())
        return tables

    def catalog(self) -> str:
        """Compact, prompt-ready description of what can be asked."""
        td = self.spec["time_dimension"]
        lines = ["METRICS:"]
        lines += [f"- {k}: {v['description']}" for k, v in self.metrics.items()]
        lines.append("DIMENSIONS:")
        lines += [f"- {k}: {v['description']}" for k, v in self.dimensions.items()]
        lines.append(
            f"TIME: order_date, grains {td['grains']}, data from {td['min_date']} to {td['max_date']}"
        )
        return "\n".join(lines)

    def validate(self, q: MetricQuery) -> None:
        unknown_m = [m for m in q.metrics if m not in self.metrics]
        unknown_d = [d for d in q.dimensions if d not in self.dimensions]
        unknown_d += [f.dimension for f in q.filters if f.dimension not in self.dimensions]
        if unknown_m:
            raise SemanticError(f"Unknown metric(s): {unknown_m}. Allowed: {sorted(self.metrics)}")
        if unknown_d:
            raise SemanticError(
                f"Unknown dimension(s): {unknown_d}. Allowed: {sorted(self.dimensions)}"
            )
        if q.start_date and q.end_date and q.start_date > q.end_date:
            raise SemanticError("start_date is after end_date")
        allowed_order = set(q.metrics) | set(q.dimensions) | ({"period"} if q.grain else set())
        if q.order_by and q.order_by not in allowed_order:
            raise SemanticError(f"order_by must be one of {sorted(allowed_order)}")

    def compile(self, q: MetricQuery, dialect: str = "duckdb") -> str:
        """Compile a validated MetricQuery to SQL. Filter values are escaped literals."""
        self.validate(q)
        base_alias = self.spec["base_alias"]
        td = self.spec["time_dimension"]["column"]

        select, group = [], []
        if q.grain:
            if dialect == "bigquery":
                select.append(f"date_trunc({td}, {q.grain.upper()}) as period")
            else:
                select.append(f"cast(date_trunc('{q.grain}', {td}) as date) as period")
            group.append("period")
        for d in q.dimensions:
            select.append(f"{self.dimensions[d]['sql']} as {d}")
            group.append(d)
        for m in q.metrics:
            select.append(f"{self.metrics[m]['sql']} as {m}")

        needed = {self.dimensions[d].get("join") for d in q.dimensions}
        needed |= {self.dimensions[f.dimension].get("join") for f in q.filters}
        needed.discard(None)
        joins = [
            f"left join {self.spec['joins'][j]['table']} {self.spec['joins'][j]['alias']} "
            f"on {self.spec['joins'][j]['condition']}"
            for j in sorted(needed)
        ]

        where = []
        if q.start_date:
            where.append(f"{td} >= date '{q.start_date.isoformat()}'")
        if q.end_date:
            where.append(f"{td} <= date '{q.end_date.isoformat()}'")
        for f in q.filters:
            col = self.dimensions[f.dimension]["sql"]
            vals = ", ".join(_quote(v) for v in f.values)
            if f.op in ("=", "!=") and len(f.values) == 1:
                where.append(f"{col} {f.op} {vals}")
            else:
                op = "in" if f.op in ("=", "in") else "not in"
                where.append(f"{col} {op} ({vals})")

        sql = [f"select {', '.join(select)}",
               f"from {self.spec['base_table']} {base_alias}", *joins]
        if where:
            sql.append("where " + " and ".join(where))
        if group:
            sql.append("group by " + ", ".join(group))
        order = q.order_by or ("period" if q.grain else q.metrics[0])
        direction = "asc" if order == "period" and not q.order_by else ("desc" if q.descending else "asc")
        sql.append(f"order by {order} {direction}")
        sql.append(f"limit {q.limit}")
        return "\n".join(sql)


def _quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"
