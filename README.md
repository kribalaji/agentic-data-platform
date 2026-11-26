# Agentic Data Platform

Governed agentic analytics over a dbt lakehouse. Business users ask questions in plain English. LangGraph agents answer them through a **semantic layer**, **SQL guardrails**, **data-quality checks** and **dbt lineage**, so the answers can be trusted and audited.

[![ci](https://github.com/kribalaji/agentic-data-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/kribalaji/agentic-data-platform/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![dbt](https://img.shields.io/badge/dbt-DuckDB%20%7C%20BigQuery-FF694B)
![LangGraph](https://img.shields.io/badge/agents-LangGraph-1C3C3C)

> **Design rule: the LLM chooses and narrates; deterministic code computes.**
> Metric questions never run model-written SQL. Ad-hoc SQL runs only after it passes a parser-based guardrail, against a read-only connection.

---

## The problem

Text-to-SQL demos break in enterprises for three reasons:

1. **Metric drift.** The model invents its own definition of "revenue" (with or without returns? before or after discount?).
2. **Unsafe access.** Model-written SQL can read raw PII tables, run DDL, or scan a whole warehouse.
3. **Untrusted data.** A correct query over broken data is still a wrong answer, and nobody is told.

This project treats those as platform problems and solves each with an explicit control.

## Architecture

```mermaid
flowchart LR
    subgraph Lakehouse["dbt lakehouse (DuckDB dev / BigQuery prod)"]
        RAW[(raw)] --> STG[staging views<br/>dedupe, typing] --> MARTS[(marts<br/>facts + dims)]
    end
    SEM[[semantic_model.yml<br/>governed metrics & dimensions]]
    Q([Question]) --> R{Router agent}
    R -->|metric| P[Planner agent<br/>→ MetricQuery JSON] --> V[Pydantic + semantic<br/>validation] --> C[Deterministic<br/>SQL compiler]
    V -.->|rejected twice| W
    R -->|ad-hoc| W[SQL writer agent] --> G{sqlglot guardrails}
    C --> G
    G -->|blocked: error fed back, max 3| W
    G -->|pass| X[Read-only execution] --> N[Narrator agent<br/>numbers from rows only]
    X -.->|DB error fed back| W
    R -->|data quality| DQ[Check suite<br/>duplicates, nulls, orphans,<br/>freshness, volume z-score] --> DN[Reliability narrator]
    R -->|lineage| L[dbt manifest<br/>upstream / downstream]
    R -->|out of scope| F[Refuse]
    SEM --- P & C
    MARTS --- X & DQ
```

| Layer | Implementation | Why |
|---|---|---|
| Ingestion | `data_gen/generate.py`: deterministic, fictional retail data (30k orders, 56k lines) with **optional injected faults** | Gives the data-quality agent known ground truth |
| Transformation | **dbt**: staging views (dedupe, typing) → marts (`fct_order_items`, `fct_orders`, 3 dims), **38 data tests** | Version-controlled, tested models; one codebase for DuckDB and BigQuery |
| Semantic layer | `semantic/semantic_model.yml`: 7 metrics, 8 dimensions, join graph, time grains | One definition of "revenue", owned by the data team, not the prompt |
| Agents | **LangGraph** state graph: router, planner, SQL writer, narrator, data-quality, lineage | Explicit control flow, bounded retries, a full trace per answer |
| Guardrails | **sqlglot** AST checks: single SELECT, table allowlist, no file readers or DDL/DML, enforced LIMIT | Decisions come from a parse tree, never from regex |
| Warehouse | `Warehouse` protocol: DuckDB (read-only) for dev, BigQuery with a bytes-billed cap for prod | Swap engines with one env var |
| Serving | FastAPI (`/ask`, `/quality`, `/lineage/{model}`, `/semantic/catalog`) and a CLI | |
| Quality gates | pytest (35 tests), offline execution-accuracy eval, ruff, GitHub Actions | Every PR rebuilds the lakehouse and re-runs the agents |

More detail: [docs/architecture.md](docs/architecture.md) and the [decision records](docs/adr/).

## Results

All numbers below were produced by this repository's own commands on the fictional dataset.

**Lakehouse build** (`make build`): 38 dbt tests, **35 pass, 3 warn**. The three warnings are exactly the injected faults: 5 duplicate order rows, 20 customers without email, and 37 order lines pointing to a non-existent product. The marts are clean because staging deduplicates and the fact model excludes orphan lines.

**Data-quality agent** (`adp quality`):

```
FAIL  raw.orders                   5 duplicate order_id values
WARN  raw.customers                1.00% of email values are null (limit 0.50%)
FAIL  raw.order_items              37 rows reference a product_id missing from raw.products
PASS  marts.fct_order_items        latest order_date is 1 day(s) before 2025-12-31
PASS  marts.fct_orders             latest day has 51 rows vs 28-day mean 49.3 (z=0.30)
PASS  marts.fct_orders             0 duplicate order_id values
```

**Execution-accuracy eval** (`make eval`): 10 golden questions. Each one is compared against **hand-written reference SQL** that does not use the semantic compiler, so compiler bugs are caught too. Replay mode feeds recorded planner outputs, which tests routing, validation, compilation, guardrails and execution: **10/10**. Live mode (`make eval-live`) measures a real model end to end. Run it with your own API key; its results are not published here yet.

**Guardrail tests**: 16 attack cases are blocked, including `DROP`, `DELETE`, raw-table reads, `read_csv('/etc/passwd')`, stacked statements, `ATTACH`, `COPY`, `PRAGMA`, `information_schema` via `UNION`, and a CTE that wraps a raw table. Filter values are escaped, so `x' or '1'='1` matches nothing.

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). No GPU, cloud account or API key is needed for the build, tests and offline eval.

```bash
git clone https://github.com/kribalaji/agentic-data-platform.git
cd agentic-data-platform
make setup        # install
make build        # generate data + dbt build (38 tests)
make test         # 35 tests
make eval         # offline execution-accuracy eval
uv run adp quality
uv run adp lineage raw.orders
```

Ask questions with a real model:

```bash
cp .env.example .env     # set ANTHROPIC_API_KEY (or ADP_LLM_PROVIDER=gemini + GEMINI_API_KEY)
set -a; source .env; set +a
uv run adp ask "Gross margin by store region for in-store sales in 2025"
make api                 # then POST http://localhost:8000/ask {"question": "..."}
```

Example response shape (`/ask`):

```json
{
  "intent": "metric",
  "sql_source": "semantic_layer",
  "sql": "select s.region as region, sum(case when f.status = 'completed' then f.margin_amount else 0 end) as gross_margin ...",
  "columns": ["region", "gross_margin"],
  "rows": [["South", "..."], ["North", "..."]],
  "answer": "...",
  "trace": ["route -> metric", "plan_metric -> valid MetricQuery", "compile_metric -> deterministic SQL",
            "guard -> pass (tables ['marts.dim_stores', 'marts.fct_order_items'])", "execute -> 4 rows", "narrate"]
}
```

## Deploying on BigQuery

```bash
export ADP_TARGET=prod ADP_GCP_PROJECT=<your-project> ADP_BQ_LOCATION=asia-south1
uv sync --extra bigquery
cd warehouse && uv run dbt build --profiles-dir .   # same models, BigQuery adapter
```

The semantic compiler emits BigQuery `date_trunc` syntax when the warehouse dialect is `bigquery`. Guardrails parse SQL in the target dialect. `BigQueryWarehouse` sets `maximum_bytes_billed`, so a runaway query fails instead of running up a bill. The raw-layer loader is DuckDB-only today. On BigQuery, land the raw tables with your ingestion tool of choice.

## Repository layout

```
data_gen/            fictional data generator with fault injection
warehouse/           dbt project (sources, staging, marts, tests, dev/prod profiles)
semantic/            governed semantic model
src/adp/
  agents.py          LangGraph graph: routing, planning, guarded SQL, narration, DQ, lineage
  semantic.py        MetricQuery schema, validation, deterministic SQL compiler
  guardrails.py      sqlglot policy checks and dialect transpilation
  quality.py         data-quality check suite
  lineage.py         dbt-manifest lineage
  warehouse.py       DuckDB / BigQuery adapters
  llm.py             Anthropic, Gemini and scripted (test) providers
  api.py, cli.py     FastAPI service and CLI
evals/               golden questions, reference SQL, eval runner
tests/               guardrail, semantic, agent and API tests
docs/                architecture and decision records
```

## Limitations and next steps

- The data is synthetic. Distributions are plausible but not modelled on any real retailer.
- Lineage is model-level. Column-level lineage (from compiled SQL via sqlglot) is the next step.
- Quality checks use DuckDB SQL. A BigQuery variant of `quality.py` is needed for prod.
- The live eval set has 10 questions. It should grow to 50+ with paraphrases and adversarial prompts before the accuracy figure means much.
- There is no authentication or row-level security on the API yet. In BigQuery, row-level access policies are the intended mechanism.

## License

MIT. All data is fictional. "Larkspur Retail" is an invented company.
