"""HTTP API. Run: uvicorn adp.api:app --reload"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from adp import llm as llm_mod
from adp import warehouse as wh_mod
from adp.agents import ask, build_graph
from adp.lineage import Lineage
from adp.quality import run_suite
from adp.semantic import SemanticModel

ROOT = Path(os.getenv("ADP_ROOT", Path(__file__).resolve().parents[2]))
app = FastAPI(title="Agentic Data Platform", version="0.1.0")


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)


class AskResponse(BaseModel):
    intent: str
    answer: str
    sql: str | None = None
    sql_source: str | None = None
    columns: list[str] = []
    rows: list[list] = []
    trace: list[str] = []


@lru_cache
def _deps():
    wh = wh_mod.from_env()
    sm = SemanticModel.load(ROOT / "semantic/semantic_model.yml")
    lin = Lineage.load(ROOT / "warehouse/target/manifest.json")
    return wh, sm, lin


@lru_cache
def _graph():
    wh, sm, lin = _deps()
    return build_graph(llm_mod.from_env(), wh, sm, lin)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/semantic/catalog")
def catalog() -> dict:
    return {"catalog": _deps()[1].catalog()}


@app.post("/ask", response_model=AskResponse)
def ask_endpoint(req: AskRequest) -> AskResponse:
    s = ask(_graph(), req.question)
    return AskResponse(intent=s.get("intent", ""), answer=s.get("answer", ""), sql=s.get("sql"),
                       sql_source=s.get("sql_source"), columns=s.get("columns", []),
                       rows=[[str(v) if not isinstance(v, (int, float)) else v for v in r]
                             for r in s.get("rows", [])], trace=s.get("trace", []))


@app.get("/quality")
def quality() -> dict:
    return {"checks": [c.to_dict() for c in run_suite(_deps()[0])]}


@app.get("/lineage/{name}")
def lineage(name: str) -> dict:
    lin = _deps()[2]
    try:
        return {"name": name, "upstream": lin.upstream(name), "downstream": lin.downstream(name)}
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
