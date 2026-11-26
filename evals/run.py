"""Execution-accuracy eval: does the agent's answer table equal the reference table?

Modes
  replay : uses each case's recorded replay_plan as the model output. Runs offline in CI
           and tests routing, validation, compilation, guardrails and execution.
  live   : uses the configured LLM (ADP_LLM_PROVIDER + API key). Measures the model.

Result sets are compared order-insensitively with numeric tolerance.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from adp.agents import ask, build_graph
from adp.lineage import Lineage
from adp.llm import ScriptedLLM, from_env
from adp.semantic import SemanticModel
from adp.warehouse import DuckDBWarehouse


def _norm(rows: list) -> list[tuple]:
    out = []
    for r in rows:
        out.append(tuple(round(float(v), 2) if isinstance(v, (int, float)) and not isinstance(v, bool)
                         else str(v) for v in r))
    return sorted(out, key=lambda t: tuple(str(x) for x in t))


def _equal(a: list, b: list) -> bool:
    a, b = _norm(a), _norm(b)
    if len(a) != len(b):
        return False
    for ra, rb in zip(a, b, strict=True):
        if len(ra) != len(rb):
            return False
        for x, y in zip(ra, rb, strict=True):
            if isinstance(x, float) and isinstance(y, float):
                if not math.isclose(x, y, rel_tol=1e-6, abs_tol=0.01):
                    return False
            elif x != y:
                return False
    return True


def replay_llm(cases: list[dict]) -> ScriptedLLM:
    plans = {c["question"]: c["replay_plan"] for c in cases}

    def handler(system: str, user: str) -> str:
        if system.startswith("You route"):
            return json.dumps({"intent": "metric", "target": None})
        if system.startswith("Translate the question"):
            return json.dumps(plans[user.split("\n\n")[0]])
        return json.dumps({"answer": "(replay mode: narration skipped)"})

    return ScriptedLLM(handler)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["replay", "live"], default="replay")
    ap.add_argument("--db", default=str(ROOT / "warehouse/larkspur.duckdb"))
    ap.add_argument("--min-accuracy", type=float, default=1.0)
    args = ap.parse_args()

    cases = yaml.safe_load((ROOT / "evals/golden.yaml").read_text())
    wh = DuckDBWarehouse(args.db)
    sm = SemanticModel.load(ROOT / "semantic/semantic_model.yml")
    llm = replay_llm(cases) if args.mode == "replay" else from_env()
    graph = build_graph(llm, wh, sm, Lineage.load(ROOT / "warehouse/target/manifest.json"))

    passed, report = 0, []
    for c in cases:
        t0 = time.perf_counter()
        expected = wh.query(c["reference_sql"]).rows
        state = ask(graph, c["question"])
        got = state.get("rows", [])
        # compare only the columns present in the reference (agents may add context columns)
        ok = _equal([r[: len(expected[0])] if expected else r for r in got], expected)
        passed += ok
        report.append({"id": c["id"], "pass": ok, "sql_source": state.get("sql_source"),
                       "latency_s": round(time.perf_counter() - t0, 2)})
        print(f"{'PASS' if ok else 'FAIL'}  {c['id']:<36} {state.get('sql_source')}")

    acc = passed / len(cases)
    print(f"\nexecution accuracy: {passed}/{len(cases)} = {acc:.0%} (mode={args.mode})")
    (ROOT / "evals/last_report.json").write_text(json.dumps(
        {"mode": args.mode, "accuracy": acc, "cases": report}, indent=2))
    return 0 if acc >= args.min_accuracy else 1


if __name__ == "__main__":
    raise SystemExit(main())
