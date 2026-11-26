from fastapi.testclient import TestClient

import adp.api as api
from conftest import scripted


def test_endpoints(wh, sm, lineage, monkeypatch):
    monkeypatch.setattr(api, "_deps", lambda: (wh, sm, lineage))
    llm = scripted({"intent": "metric"}, plan={"metrics": ["order_count"]},
                   narrate={"answer": "About 30k orders."})
    from adp.agents import build_graph
    monkeypatch.setattr(api, "_graph", lambda: build_graph(llm, wh, sm, lineage))
    c = TestClient(api.app)

    assert c.get("/health").json() == {"status": "ok"}
    assert "revenue" in c.get("/semantic/catalog").json()["catalog"]
    checks = c.get("/quality").json()["checks"]
    assert any(ch["status"] == "fail" for ch in checks)
    assert "raw.orders" in c.get("/lineage/fct_orders").json()["upstream"]
    assert c.get("/lineage/nope").status_code == 404

    r = c.post("/ask", json={"question": "How many orders in total?"}).json()
    expected = wh.query("select count(distinct order_id) from marts.fct_order_items").rows[0][0]
    assert r["sql_source"] == "semantic_layer" and r["rows"][0][0] == expected
    assert c.post("/ask", json={"question": "x"}).status_code == 422
