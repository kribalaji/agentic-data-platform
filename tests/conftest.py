import json
from pathlib import Path

import pytest

from adp.lineage import Lineage
from adp.llm import ScriptedLLM
from adp.semantic import SemanticModel
from adp.warehouse import DuckDBWarehouse

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "warehouse/larkspur.duckdb"
MANIFEST = ROOT / "warehouse/target/manifest.json"


@pytest.fixture(scope="session")
def wh():
    if not DB.exists():
        pytest.skip("warehouse not built; run `make build` first")
    return DuckDBWarehouse(str(DB))


@pytest.fixture(scope="session")
def sm():
    return SemanticModel.load(ROOT / "semantic/semantic_model.yml")


@pytest.fixture(scope="session")
def lineage():
    if not MANIFEST.exists():
        pytest.skip("dbt manifest missing; run `make build` first")
    return Lineage.load(MANIFEST)


def scripted(router: dict, **by_stage):
    """Build a ScriptedLLM. by_stage values are a reply or a list of replies (consumed in order)."""
    queues = {k: (v if isinstance(v, list) else [v]) for k, v in by_stage.items()}

    def pop(stage, default):
        q = queues.get(stage)
        if not q:
            return default
        return q.pop(0) if len(q) > 1 else q[0]

    def handler(system: str, user: str) -> str:
        if system.startswith("You route"):
            return json.dumps(router)
        if system.startswith("Translate the question"):
            return json.dumps(pop("plan", {"unsupported": "n/a"}))
        if system.startswith("Write one read-only"):
            return json.dumps(pop("sql", {"sql": "select 1"}))
        if system.startswith("You are a data reliability"):
            return json.dumps(pop("quality", {"answer": "quality summary"}))
        return json.dumps(pop("narrate", {"answer": "narrated"}))

    return ScriptedLLM(handler)
