"""Column-free model lineage from the dbt manifest (upstream sources, downstream impact)."""

from __future__ import annotations

import json
from pathlib import Path


class Lineage:
    def __init__(self, manifest: dict):
        self.parents: dict[str, list[str]] = manifest["parent_map"]
        self.children: dict[str, list[str]] = manifest["child_map"]
        self.nodes = {**manifest["nodes"], **manifest["sources"]}

    @classmethod
    def load(cls, path: str | Path = "warehouse/target/manifest.json") -> Lineage:
        return cls(json.loads(Path(path).read_text()))

    def resolve(self, name: str) -> str:
        """Accept 'fct_orders', 'marts.fct_orders' or 'raw.orders' and return the dbt unique_id."""
        short = name.split(".")[-1].lower()
        schema = name.split(".")[0].lower() if "." in name else None
        matches = []
        for uid, n in self.nodes.items():
            if n.get("resource_type") not in ("model", "source"):
                continue
            if n["name"].lower() == short and (schema is None or n.get("schema", "").lower() == schema):
                matches.append(uid)
        if not matches:
            raise KeyError(f"Unknown model or source: {name}")
        matches.sort(key=lambda u: not u.startswith("model."))  # prefer models on ties
        return matches[0]

    def _walk(self, start: str, graph: dict[str, list[str]]) -> list[str]:
        seen, stack = [], list(graph.get(start, []))
        while stack:
            uid = stack.pop()
            if uid in seen or uid.startswith("test."):
                continue
            seen.append(uid)
            stack.extend(graph.get(uid, []))
        return seen

    def _label(self, uid: str) -> str:
        n = self.nodes[uid]
        return f"{n.get('schema')}.{n['name']}"

    def upstream(self, name: str) -> list[str]:
        return sorted(self._label(u) for u in self._walk(self.resolve(name), self.parents))

    def downstream(self, name: str) -> list[str]:
        return sorted(self._label(u) for u in self._walk(self.resolve(name), self.children))

    def tests_on(self, name: str) -> list[str]:
        uid = self.resolve(name)
        return sorted(self.nodes_test_name(t) for t in self.children.get(uid, []) if t.startswith("test."))

    @staticmethod
    def nodes_test_name(uid: str) -> str:
        return uid.split(".")[2]
