# ADR 0004: Data-quality verdicts are deterministic; the LLM only explains them

**Status:** accepted

## Context
Asking an LLM "is this data OK?" gives confident but unrepeatable judgements.

## Decision
`quality.py` runs a fixed suite (duplicates, null rate, orphans, freshness, volume z-score) with explicit thresholds and pass/warn/fail rules. The agent receives the results and writes a prioritised summary for the data owner. Fault injection in the generator provides ground truth, and tests assert each injected fault is detected.

## Consequences
- Alerts can be reproduced and wired into on-call tooling without involving the LLM.
- New checks are code changes with tests.
