# ADR 0001: Answer metric questions through a semantic layer, not free-form text-to-SQL

**Status:** accepted

## Context
LLM-written SQL for business metrics drifts. The same question can produce different definitions of revenue (gross or net, returns included or not). The results look plausible, so the error goes unnoticed.

## Decision
The LLM produces a structured `MetricQuery` that refers to names in `semantic_model.yml`. Deterministic code validates it and compiles the SQL. Free-form SQL is a fallback for questions the catalog cannot express, and always passes the guardrails.

## Consequences
- Metric definitions are reviewed in pull requests, like any other code.
- Metric answers are reproducible: the same plan always gives the same SQL.
- New metrics need a YAML change, which is a deliberate governance step.
- The planner prompt is small (catalog only), which lowers cost and the chance of error.
