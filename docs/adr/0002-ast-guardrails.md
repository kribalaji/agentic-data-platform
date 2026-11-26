# ADR 0002: Enforce SQL policy on the parse tree with sqlglot

**Status:** accepted

## Context
Regex and keyword blocklists are easy to bypass with comments, casing, CTEs, or table functions such as `read_csv`.

## Decision
Parse every query with sqlglot in the warehouse dialect, and walk the tree to enforce: one statement; root is SELECT or a set operation; no forbidden node types; no file-reading functions; every table on the allowlist (CTE aliases excepted); LIMIT present and capped. The connection itself is also read-only (defence in depth).

## Consequences
- Policy decisions can be tested. `tests/test_guardrails.py` holds the attack cases.
- The same module transpiles SQL between DuckDB and BigQuery.
- A parse failure is treated as a violation, and the error is returned to the writer agent.
