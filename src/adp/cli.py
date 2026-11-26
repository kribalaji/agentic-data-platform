"""Command line: adp ask "question" | adp quality | adp lineage <model>"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from adp import llm as llm_mod
from adp import warehouse as wh_mod
from adp.agents import ask, build_graph
from adp.lineage import Lineage
from adp.quality import run_suite
from adp.semantic import SemanticModel


def main() -> None:
    ap = argparse.ArgumentParser(prog="adp")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask")
    a.add_argument("question")
    a.add_argument("--json", action="store_true")
    sub.add_parser("quality")
    lp = sub.add_parser("lineage")
    lp.add_argument("name")
    args = ap.parse_args()

    root = Path.cwd()
    wh = wh_mod.from_env()
    if args.cmd == "quality":
        for c in run_suite(wh):
            print(f"{c.status.upper():5} {c.table:28} {c.detail}")
        return
    lin = Lineage.load(root / "warehouse/target/manifest.json")
    if args.cmd == "lineage":
        print("upstream:  ", ", ".join(lin.upstream(args.name)) or "-")
        print("downstream:", ", ".join(lin.downstream(args.name)) or "-")
        return
    sm = SemanticModel.load(root / "semantic/semantic_model.yml")
    s = ask(build_graph(llm_mod.from_env(), wh, sm, lin), args.question)
    if args.json:
        print(json.dumps(s, default=str, indent=2))
        return
    print(s.get("answer", ""))
    if s.get("sql"):
        print(f"\n-- {s.get('sql_source')}\n{s['sql']}")
    for row in s.get("rows", [])[:20]:
        print(row)
    print("\ntrace:", " | ".join(s.get("trace", [])))


if __name__ == "__main__":
    main()
