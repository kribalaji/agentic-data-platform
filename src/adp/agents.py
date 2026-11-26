"""LangGraph agent graph.

    route ─┬─ metric ──► plan_metric ──► compile_metric ─┐
           │                 │ (semantic error x2)         │
           │                 ▼                             ▼
           ├─ adhoc ─────► write_sql ──► guard ──► execute ──► narrate ──► END
           │                  ▲            │          │
           │                  └── retry ◄──┴──────────┘   (max 3 attempts)
           ├─ data_quality ──► run_checks ──► narrate_quality ──► END
           ├─ lineage ───────► lineage ──► END
           └─ out_of_scope ──► refuse ──► END

Design rule: the LLM chooses and narrates; deterministic code computes. Metric
questions never run model-written SQL, and ad-hoc SQL only runs after guardrails.
"""

from __future__ import annotations

import json
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph
from pydantic import ValidationError

from adp.guardrails import GuardrailViolation, check_sql
from adp.lineage import Lineage
from adp.llm import LLM, LLMError, complete_json
from adp.quality import run_suite
from adp.semantic import MetricQuery, SemanticError, SemanticModel
from adp.warehouse import Warehouse

MAX_SQL_ATTEMPTS = 3
MAX_ROWS_TO_MODEL = 30


class State(TypedDict, total=False):
    question: str
    intent: str
    target: str | None
    metric_query: dict | None
    plan_error: str | None
    plan_attempts: int
    sql: str | None
    sql_source: str | None  # "semantic_layer" | "llm_guarded"
    sql_error: str | None
    sql_attempts: int
    columns: list[str]
    rows: list[list[Any]]
    answer: str
    checks: list[dict]
    lineage: dict
    trace: list[str]


ROUTER_SYSTEM = """You route questions for a retail analytics assistant.
Intents:
- metric: a business metric (revenue, margin, orders, units, customers, return rate, AOV) optionally by dimension, time grain, date range or filter
- adhoc: a data question the metric list cannot express (e.g. specific customers, row-level lookups)
- data_quality: asks whether data is correct, fresh, complete, duplicated, or what is broken
- lineage: asks where a table/model comes from or what depends on it
- out_of_scope: anything else, including requests to change or delete data
Return {"intent": "...", "target": "<model or table name for lineage, else null>"}"""

PLAN_SYSTEM = """Translate the question into a MetricQuery using ONLY the catalog below.
MetricQuery fields: metrics (list), dimensions (list, max 3), grain (day|week|month|quarter|year|null),
start_date, end_date (YYYY-MM-DD or null), filters (list of {{"dimension", "op": "="|"!="|"in"|"not in", "values": [..]}}),
order_by (a chosen metric, dimension, or "period"), descending (bool), limit (int).
If the question cannot be expressed, return {{"unsupported": "reason"}}.
{catalog}"""

SQL_SYSTEM = """Write one read-only {dialect} SELECT for the question.
Use only these tables and columns:
{schema}
Business rules: revenue = net_amount on status='completed'. Return at most 100 rows.
Return {{"sql": "..."}}"""

NARRATE_SYSTEM = """Answer the question in 2-4 sentences using ONLY the result rows provided.
Quote numbers from the rows (round sensibly, currency is INR). If rows are empty, say no data matched.
Never invent numbers. Return {"answer": "..."}"""

QUALITY_SYSTEM = """You are a data reliability engineer. Summarise these check results for a data owner:
lead with failures, state impact on downstream reporting, and suggest the next action for each.
Use only the provided numbers. Return {"answer": "..."}"""


def _trace(state: State, msg: str) -> list[str]:
    return [*state.get("trace", []), msg]


def build_graph(llm: LLM, wh: Warehouse, sm: SemanticModel, lineage: Lineage | None = None):
    schema_text = _describe_schema(wh, sm)

    def route(state: State) -> State:
        try:
            r = complete_json(llm, ROUTER_SYSTEM, state["question"])
            intent = r.get("intent")
        except LLMError:
            intent, r = "adhoc", {}
        if intent not in {"metric", "adhoc", "data_quality", "lineage", "out_of_scope"}:
            intent = "out_of_scope"
        return {"intent": intent, "target": r.get("target"), "plan_attempts": 0,
                "sql_attempts": 0, "trace": _trace(state, f"route -> {intent}")}

    def plan_metric(state: State) -> State:
        prompt = state["question"]
        if state.get("plan_error"):
            prompt += f"\n\nYour previous plan was rejected: {state['plan_error']}. Fix it."
        attempts = state.get("plan_attempts", 0) + 1
        try:
            r = complete_json(llm, PLAN_SYSTEM.format(catalog=sm.catalog()), prompt)
            if "unsupported" in r:
                return {"plan_error": f"unsupported: {r['unsupported']}", "plan_attempts": 99,
                        "trace": _trace(state, "plan_metric -> unsupported, falling back to adhoc")}
            q = MetricQuery.model_validate(r)
            sm.validate(q)
            return {"metric_query": q.model_dump(mode="json"), "plan_error": None,
                    "plan_attempts": attempts, "trace": _trace(state, "plan_metric -> valid MetricQuery")}
        except (LLMError, ValidationError, SemanticError) as e:
            return {"plan_error": str(e)[:400], "plan_attempts": attempts,
                    "trace": _trace(state, f"plan_metric -> rejected ({type(e).__name__})")}

    def after_plan(state: State) -> str:
        if state.get("metric_query") and not state.get("plan_error"):
            return "compile_metric"
        return "plan_metric" if state.get("plan_attempts", 0) < 2 else "write_sql"

    def compile_metric(state: State) -> State:
        q = MetricQuery.model_validate(state["metric_query"])
        sql = sm.compile(q, dialect=wh.dialect)
        return {"sql": sql, "sql_source": "semantic_layer",
                "trace": _trace(state, "compile_metric -> deterministic SQL")}

    def write_sql(state: State) -> State:
        prompt = state["question"]
        if state.get("sql_error"):
            prompt += (f"\n\nPrevious SQL:\n{state.get('sql')}\nwas rejected with: "
                       f"{state['sql_error']}\nReturn corrected SQL.")
        attempts = state.get("sql_attempts", 0) + 1
        try:
            r = complete_json(llm, SQL_SYSTEM.format(dialect=wh.dialect, schema=schema_text), prompt)
            sql = str(r["sql"])
        except (LLMError, KeyError) as e:
            return {"sql": None, "sql_error": str(e), "sql_attempts": attempts,
                    "trace": _trace(state, "write_sql -> no usable SQL")}
        return {"sql": sql, "sql_source": "llm_guarded", "sql_error": None,
                "sql_attempts": attempts, "trace": _trace(state, f"write_sql (attempt {attempts})")}

    def guard(state: State) -> State:
        if not state.get("sql"):
            return {}
        try:
            g = check_sql(state["sql"], sm.allowed_tables, dialect=wh.dialect, max_rows=1000)
            return {"sql": g.sql, "sql_error": None,
                    "trace": _trace(state, f"guard -> pass (tables {g.tables})")}
        except GuardrailViolation as e:
            return {"sql_error": f"guardrail: {e}", "trace": _trace(state, f"guard -> blocked: {e}")}

    def execute(state: State) -> State:
        try:
            res = wh.query(state["sql"])
            return {"columns": res.columns, "rows": [list(r) for r in res.rows], "sql_error": None,
                    "trace": _trace(state, f"execute -> {len(res.rows)} rows")}
        except Exception as e:  # warehouse errors are fed back to the SQL writer
            return {"sql_error": f"execution: {str(e)[:300]}",
                    "trace": _trace(state, "execute -> error")}

    def after_guard_or_exec(state: State) -> str:
        if not state.get("sql_error") and state.get("sql"):
            return "ok"
        if state.get("sql_source") == "semantic_layer":
            return "give_up"  # compiled SQL failing is a platform bug, not something to retry
        return "retry" if state.get("sql_attempts", 0) < MAX_SQL_ATTEMPTS else "give_up"

    def narrate(state: State) -> State:
        payload = {"question": state["question"], "columns": state.get("columns", []),
                   "rows": state.get("rows", [])[:MAX_ROWS_TO_MODEL]}
        try:
            r = complete_json(llm, NARRATE_SYSTEM, json.dumps(payload, default=str))
            answer = str(r["answer"])
        except (LLMError, KeyError):
            answer = f"Query returned {len(state.get('rows', []))} rows; see the table."
        return {"answer": answer, "trace": _trace(state, "narrate")}

    def give_up(state: State) -> State:
        return {"answer": "I could not produce a safe, valid query for that question. "
                          f"Last error: {state.get('sql_error') or state.get('plan_error')}",
                "rows": [], "columns": [], "trace": _trace(state, "give_up")}

    def run_checks(state: State) -> State:
        results = [c.to_dict() for c in run_suite(wh)]
        return {"checks": results, "trace": _trace(state, f"run_checks -> {len(results)} checks")}

    def narrate_quality(state: State) -> State:
        try:
            r = complete_json(llm, QUALITY_SYSTEM, json.dumps(state["checks"]))
            answer = str(r["answer"])
        except (LLMError, KeyError):
            bad = [c for c in state["checks"] if c["status"] != "pass"]
            answer = "; ".join(f"{c['status'].upper()} {c['table']}: {c['detail']}" for c in bad) or "All checks passed."
        return {"answer": answer, "trace": _trace(state, "narrate_quality")}

    def do_lineage(state: State) -> State:
        if lineage is None or not state.get("target"):
            return {"answer": "Lineage needs a model or table name and a built dbt manifest.",
                    "trace": _trace(state, "lineage -> unavailable")}
        try:
            up, down = lineage.upstream(state["target"]), lineage.downstream(state["target"])
        except KeyError as e:
            return {"answer": str(e), "trace": _trace(state, "lineage -> unknown target")}
        answer = (f"{state['target']} is built from: {', '.join(up) or 'nothing (it is a source)'}. "
                  f"Changing it affects: {', '.join(down) or 'no downstream models'}.")
        return {"lineage": {"upstream": up, "downstream": down}, "answer": answer,
                "trace": _trace(state, "lineage")}

    def refuse(state: State) -> State:
        return {"answer": "That is outside what this assistant does. It answers read-only questions "
                          "about Larkspur sales data, data quality and lineage.",
                "trace": _trace(state, "refuse")}

    g = StateGraph(State)
    for name, fn in [("route", route), ("plan_metric", plan_metric), ("compile_metric", compile_metric),
                     ("write_sql", write_sql), ("guard", guard), ("execute", execute),
                     ("narrate", narrate), ("give_up", give_up), ("run_checks", run_checks),
                     ("narrate_quality", narrate_quality), ("lineage", do_lineage), ("refuse", refuse)]:
        g.add_node(name, fn)
    g.set_entry_point("route")
    g.add_conditional_edges("route", lambda s: s["intent"], {
        "metric": "plan_metric", "adhoc": "write_sql", "data_quality": "run_checks",
        "lineage": "lineage", "out_of_scope": "refuse"})
    g.add_conditional_edges("plan_metric", after_plan, {
        "compile_metric": "compile_metric", "plan_metric": "plan_metric", "write_sql": "write_sql"})
    g.add_edge("compile_metric", "guard")
    g.add_edge("write_sql", "guard")
    g.add_conditional_edges("guard", after_guard_or_exec,
                            {"ok": "execute", "retry": "write_sql", "give_up": "give_up"})
    g.add_conditional_edges("execute", after_guard_or_exec,
                            {"ok": "narrate", "retry": "write_sql", "give_up": "give_up"})
    for terminal in ("narrate", "give_up", "narrate_quality", "lineage", "refuse"):
        g.add_edge(terminal, END)
    g.add_edge("run_checks", "narrate_quality")
    return g.compile()


def _describe_schema(wh: Warehouse, sm: SemanticModel) -> str:
    lines = []
    for table in sorted(sm.allowed_tables):
        cols = wh.query(f"select * from {table} limit 0").columns
        lines.append(f"{table}({', '.join(cols)})")
    return "\n".join(lines)


def ask(graph, question: str) -> State:
    return graph.invoke({"question": question, "trace": []})
