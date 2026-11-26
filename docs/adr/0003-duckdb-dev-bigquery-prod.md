# ADR 0003: DuckDB for development and CI, BigQuery for production

**Status:** accepted

## Context
The project must run on a laptop with no GPU and no cloud account, and CI must rebuild the whole lakehouse on every pull request. Production analytics runs on BigQuery.

## Decision
One dbt project with two targets. Models use only cross-database SQL. Agents depend on a `Warehouse` protocol, with `DuckDBWarehouse` and `BigQueryWarehouse` implementations. The semantic compiler and guardrails take the dialect as a parameter.

## Consequences
- The full build, tests and eval run in about a minute on CI.
- Dialect differences are handled in one place, not throughout the codebase.
- The data-quality SQL is DuckDB-flavoured today. A BigQuery variant is a known gap, listed in the README.
