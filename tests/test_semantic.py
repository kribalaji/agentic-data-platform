import pytest
from pydantic import ValidationError

from adp.guardrails import check_sql
from adp.semantic import MetricQuery, SemanticError


def test_unknown_metric_rejected(sm):
    with pytest.raises(SemanticError, match="Unknown metric"):
        sm.validate(MetricQuery(metrics=["profit_after_tax"]))


def test_unknown_dimension_in_filter_rejected(sm):
    q = MetricQuery(metrics=["revenue"], filters=[{"dimension": "email", "values": ["x"]}])
    with pytest.raises(SemanticError, match="Unknown dimension"):
        sm.validate(q)


def test_reversed_dates_rejected(sm):
    with pytest.raises(SemanticError):
        sm.validate(MetricQuery(metrics=["revenue"], start_date="2025-02-01", end_date="2025-01-01"))


def test_limit_bounds_enforced_by_schema():
    with pytest.raises(ValidationError):
        MetricQuery(metrics=["revenue"], limit=10_000)


def test_filter_values_are_escaped_not_injected(sm, wh):
    q = MetricQuery(metrics=["revenue"], filters=[
        {"dimension": "category", "values": ["x' or '1'='1"]}])
    sql = sm.compile(q)
    assert "'x'' or ''1''=''1'" in sql
    check_sql(sql, sm.allowed_tables)  # still a single safe SELECT
    assert wh.query(sql).rows[0][0] in (None, 0)  # matches nothing


def test_only_needed_joins_are_added(sm):
    sql = sm.compile(MetricQuery(metrics=["revenue"], dimensions=["channel"]))
    assert "join" not in sql
    sql = sm.compile(MetricQuery(metrics=["revenue"], dimensions=["category"]))
    assert sql.count("join") == 1 and "dim_products" in sql


def test_compiled_sql_is_bigquery_compatible(sm):
    sql = sm.compile(MetricQuery(metrics=["revenue"], grain="month"), dialect="bigquery")
    assert "date_trunc(f.order_date, MONTH)" in sql
    check_sql(sql, sm.allowed_tables, dialect="bigquery")
