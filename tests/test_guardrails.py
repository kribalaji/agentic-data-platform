import pytest

from adp.guardrails import GuardrailViolation, check_sql

ALLOWED = {"marts.fct_order_items", "marts.dim_products"}


@pytest.mark.parametrize("sql", [
    "drop table marts.dim_products",
    "delete from marts.fct_order_items",
    "update marts.dim_products set list_price = 0",
    "insert into marts.dim_products values (1)",
    "create table marts.x as select 1",
    "select * from raw.customers",
    "select * from read_csv('/etc/passwd')",
    "select * from 'secrets.parquet'",
    "select 1; drop table marts.dim_products",
    "attach 'other.db' as o",
    "copy marts.dim_products to 'out.csv'",
    "pragma database_list",
    "select * from marts.dim_products union all select * from information_schema.tables",
    "with t as (select * from raw.orders) select * from t",
    "select * from marts.dim_products where product_id in (select customer_id from marts.dim_customers)",
    "this is not sql",
])
def test_blocks_unsafe_sql(sql):
    with pytest.raises(GuardrailViolation):
        check_sql(sql, ALLOWED)


def test_allows_cte_and_adds_limit():
    r = check_sql("with t as (select * from marts.dim_products) select category from t", ALLOWED)
    assert r.limit_applied and r.sql.endswith("LIMIT 1000")
    assert r.tables == ["marts.dim_products"]


def test_caps_large_limit_and_keeps_small_one():
    assert check_sql("select * from marts.dim_products limit 50000", ALLOWED, max_rows=100).sql.endswith("LIMIT 100")
    r = check_sql("select * from marts.dim_products limit 5", ALLOWED)
    assert not r.limit_applied and r.sql.endswith("LIMIT 5")
