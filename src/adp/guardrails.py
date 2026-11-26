"""SQL guardrails applied to every query before it reaches the warehouse.

Policy:
  * exactly one statement, and it must be a read-only SELECT (CTEs allowed)
  * no DDL, DML, PRAGMA, ATTACH, COPY, EXPORT or table functions that read files
  * every referenced table must be on the allowlist (the governed marts)
  * a LIMIT is enforced and capped
The SQL is parsed with sqlglot; string matching is never used for decisions.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

FORBIDDEN = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter,
    exp.Command, exp.Pragma, exp.Copy, exp.Set, exp.Use, exp.Transaction,
)
FILE_READERS = {"read_csv", "read_csv_auto", "read_parquet", "read_json", "read_json_auto",
                "glob", "read_text", "read_blob", "external_query", "sqlite_scan", "postgres_scan"}


class GuardrailViolation(ValueError):
    pass


@dataclass
class GuardrailResult:
    sql: str
    tables: list[str] = field(default_factory=list)
    limit_applied: bool = False


def check_sql(sql: str, allowed_tables: set[str], dialect: str = "duckdb",
              max_rows: int = 1000) -> GuardrailResult:
    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except sqlglot.errors.ParseError as e:
        raise GuardrailViolation(f"SQL does not parse: {e.errors[0]['description'] if e.errors else e}") from e
    if len(statements) != 1:
        raise GuardrailViolation(f"Exactly one statement allowed, got {len(statements)}")
    tree = statements[0]

    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise GuardrailViolation(f"Only SELECT queries are allowed, got {tree.key.upper()}")
    for node in tree.walk():
        if isinstance(node, FORBIDDEN):
            raise GuardrailViolation(f"Forbidden operation: {node.key.upper()}")
        if isinstance(node, (exp.Anonymous, exp.Func)):
            name = (node.name if isinstance(node, exp.Anonymous) else node.sql_name()).lower()
            if name in FILE_READERS:
                raise GuardrailViolation(f"Function not allowed: {name}")

    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    allowed = {t.lower() for t in allowed_tables}
    tables = []
    for t in tree.find_all(exp.Table):
        if not t.name:
            raise GuardrailViolation("Table-valued functions are not allowed")
        if t.name.lower() in cte_names and not t.db:
            continue
        qualified = f"{t.db}.{t.name}".lower() if t.db else t.name.lower()
        if qualified not in allowed:
            raise GuardrailViolation(
                f"Table not allowed: {qualified}. Allowed: {sorted(allowed)}"
            )
        tables.append(qualified)

    limit_applied = False
    limit = tree.args.get("limit")
    current = None
    if limit is not None:
        try:
            current = int(limit.expression.this)
        except (AttributeError, ValueError, TypeError):
            current = None
    if current is None or current > max_rows:
        tree = tree.limit(max_rows, copy=True)
        limit_applied = True
    return GuardrailResult(sql=tree.sql(dialect=dialect), tables=sorted(set(tables)),
                           limit_applied=limit_applied)


def transpile(sql: str, read: str = "duckdb", write: str = "bigquery") -> str:
    """Translate SQL between warehouse dialects (used when promoting to BigQuery)."""
    return sqlglot.transpile(sql, read=read, write=write)[0]
