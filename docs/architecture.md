# Architecture

## Request lifecycle

1. **Route.** The router agent classifies the question as `metric`, `adhoc`, `data_quality`, `lineage` or `out_of_scope`. Any other label is treated as `out_of_scope`. A router failure falls back to `adhoc`, which is still guarded.
2. **Plan (metric path).** The planner sees only the semantic catalog and returns a `MetricQuery` JSON object. Pydantic checks types and bounds (at most 5 metrics, 3 dimensions, limit ≤ 1000). The semantic model then checks that every metric, dimension, filter and `order_by` exists. A rejected plan is returned to the planner once with the error. A second rejection, or an explicit `unsupported`, falls back to the ad-hoc path.
3. **Compile.** `SemanticModel.compile` builds SQL from the YAML definitions. It adds only the joins the query needs and escapes filter values as literals.
4. **Write SQL (ad-hoc path).** The writer sees the column list of the allowlisted tables only. Guardrail and execution errors are sent back to it, for at most 3 attempts.
5. **Guard.** Every query, compiled ones included, goes through `check_sql`. It requires exactly one SELECT, blocks DDL/DML/PRAGMA/ATTACH/COPY and file-reading functions, requires every table to be on the allowlist (CTE names excepted), and enforces a LIMIT.
6. **Execute.** DuckDB opens the database read-only. BigQuery runs with `maximum_bytes_billed`.
7. **Narrate.** The narrator receives the question plus at most 30 result rows, and is told to use only those numbers. The raw rows and SQL are always returned next to the prose, so a reader can check them.

Every node appends to `trace`, so each answer carries an audit trail of what ran and why.

## Data model

```
raw.orders ─┐                      ┌─ marts.fct_order_items (grain: order line)
raw.order_items ─┼─► staging views ─┤      └─► marts.fct_orders (grain: order)
raw.products ─┤   (dedupe, typing)  ├─ marts.dim_products
raw.customers ─┤                     ├─ marts.dim_customers
raw.stores ─┘                      └─ marts.dim_stores
```

- `net_amount = quantity × unit_price × (1 − discount_pct)`
- `margin_amount = net_amount − quantity × unit_cost`
- Revenue, margin, units and AOV count `completed` orders only. Order count and return rate count all statuses.

## Trust boundaries

| Component | Trusted to | Not trusted to |
|---|---|---|
| LLM | classify, map words to catalog entries, write candidate SQL, summarise rows | define metrics, choose tables outside the allowlist, decide data-quality status, produce numbers |
| Semantic model (YAML, reviewed in PRs) | define metrics and joins | — |
| Guardrails | accept or reject SQL | — |
| Warehouse connection | read marts | write anything (read-only / bytes cap) |

## Environments

| | dev | prod |
|---|---|---|
| Engine | DuckDB file | BigQuery |
| dbt profile target | `dev` | `prod` (`ADP_TARGET=prod`) |
| Agent SQL dialect | duckdb | bigquery |
| Cost control | n/a | `maximum_bytes_billed` (default 2 GiB) |
