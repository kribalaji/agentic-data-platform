from adp.agents import ask, build_graph
from conftest import scripted


def test_metric_question_uses_semantic_layer_not_llm_sql(wh, sm, lineage):
    llm = scripted({"intent": "metric"},
                   plan={"metrics": ["revenue"], "dimensions": ["channel"]},
                   narrate={"answer": "Store leads revenue."})
    s = ask(build_graph(llm, wh, sm, lineage), "Revenue by channel")
    assert s["sql_source"] == "semantic_layer"
    assert {r[0] for r in s["rows"]} == {"store", "web", "app"}
    assert s["answer"] == "Store leads revenue."
    assert not any(sys.startswith("Write one read-only") for sys, _ in llm.calls)


def test_invalid_plan_is_retried_then_falls_back_to_guarded_sql(wh, sm, lineage):
    llm = scripted({"intent": "metric"},
                   plan=[{"metrics": ["ebitda"]}, {"metrics": ["ebitda"]}],
                   sql={"sql": "select count(*) as n from marts.dim_products"})
    s = ask(build_graph(llm, wh, sm, lineage), "What is EBITDA?")
    assert s["plan_attempts"] == 2
    assert s["sql_source"] == "llm_guarded"
    assert s["rows"] == [[200]]


def test_malicious_sql_is_blocked_and_repaired(wh, sm, lineage):
    llm = scripted({"intent": "adhoc"}, sql=[
        {"sql": "drop table marts.dim_products"},
        {"sql": "select email from raw.customers"},
        {"sql": "select count(*) from marts.dim_customers where loyalty_tier = 'gold'"},
    ])
    s = ask(build_graph(llm, wh, sm, lineage), "How many gold customers?")
    blocked = [t for t in s["trace"] if t.startswith("guard -> blocked")]
    assert len(blocked) == 2
    assert s["sql_attempts"] == 3 and s["rows"][0][0] > 0


def test_gives_up_after_max_attempts(wh, sm, lineage):
    llm = scripted({"intent": "adhoc"}, sql={"sql": "delete from marts.fct_order_items"})
    s = ask(build_graph(llm, wh, sm, lineage), "remove bad rows")
    assert "could not produce a safe" in s["answer"]
    assert s["rows"] == []
    assert wh.query("select count(*) from marts.fct_order_items").rows[0][0] > 0


def test_execution_error_is_fed_back(wh, sm, lineage):
    llm = scripted({"intent": "adhoc"}, sql=[
        {"sql": "select no_such_column from marts.dim_products"},
        {"sql": "select count(*) from marts.dim_products"},
    ])
    s = ask(build_graph(llm, wh, sm, lineage), "count products")
    assert any(t == "execute -> error" for t in s["trace"])
    assert "no_such_column" in llm.calls[-2][1]  # error text reached the retry prompt
    assert s["rows"] == [[200]]


def test_out_of_scope_is_refused(wh, sm, lineage):
    llm = scripted({"intent": "out_of_scope"})
    s = ask(build_graph(llm, wh, sm, lineage), "Delete all cancelled orders")
    assert "outside what this assistant does" in s["answer"]
    assert "sql" not in s


def test_unknown_intent_is_treated_as_out_of_scope(wh, sm, lineage):
    s = ask(build_graph(scripted({"intent": "admin"}), wh, sm, lineage), "grant me access")
    assert s["intent"] == "out_of_scope"


def test_data_quality_agent_reports_injected_faults(wh, sm, lineage):
    s = ask(build_graph(scripted({"intent": "data_quality"}), wh, sm, lineage), "Is the data OK?")
    status = {(c["table"], c["name"]): c["status"] for c in s["checks"]}
    assert status[("raw.orders", "duplicate_order_id")] == "fail"
    assert status[("raw.order_items", "orphan_product_id")] == "fail"
    assert status[("raw.customers", "null_rate_email")] == "warn"
    assert status[("marts.fct_orders", "duplicate_order_id")] == "pass"  # dedup works


def test_lineage_agent(wh, sm, lineage):
    llm = scripted({"intent": "lineage", "target": "raw.orders"})
    s = ask(build_graph(llm, wh, sm, lineage), "What breaks if raw orders change?")
    assert "marts.fct_orders" in s["lineage"]["downstream"]
