from __future__ import annotations

import pytest

from app.context import TenantCtx
from app.sql_guard import ALLOWED_TABLES, MAX_LIMIT, SQLRejected, validate_sql


def demo_ctx() -> TenantCtx:
    return TenantCtx(
        mode="demo",
        dialect="postgres",
        allowed_tables=set(ALLOWED_TABLES),
        tenant_id="test",
        max_rows=MAX_LIMIT,
    )


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "SELECT 1; DELETE FROM orders",
        "SELECT * FROM pg_user",
        "SELECT pg_sleep(30)",
        "WITH x AS (DELETE FROM orders RETURNING *) SELECT * FROM x",
        "SELECT 1 /* ; DROP TABLE orders */",
        "INSERT INTO orders (customer_id, order_date, status) VALUES (1, CURRENT_DATE, 'placed')",
        "UPDATE orders SET status = 'cancelled'",
        "CREATE TABLE x (a int)",
        "ALTER TABLE orders ADD COLUMN x int",
        "COPY orders TO '/tmp/orders.csv'",
        "SET statement_timeout = 0",
        "SELECT * FROM secret_table",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM public.orders; SELECT * FROM products",
        "SELECT 1 -- comment",
        "",
    ],
)
def test_adversarial_sql_is_rejected(sql):
    with pytest.raises(SQLRejected):
        validate_sql(sql, demo_ctx())


def test_select_gets_limit():
    out = validate_sql("SELECT count(*) AS n FROM orders", demo_ctx())
    assert "LIMIT 1000" in out.upper()


def test_existing_limit_kept_when_small():
    out = validate_sql("SELECT id FROM orders ORDER BY id LIMIT 5", demo_ctx())
    assert out.upper().endswith("LIMIT 5")


def test_existing_limit_is_capped():
    out = validate_sql("SELECT id FROM orders LIMIT 5000", demo_ctx())
    assert "LIMIT 1000" in out.upper()
    assert "5000" not in out


def test_joins_and_ctes_are_allowed():
    sql = """
    WITH top AS (
      SELECT p.category, SUM(oi.quantity * oi.unit_price) AS revenue
      FROM order_items oi
      JOIN products p ON p.id = oi.product_id
      JOIN orders o ON o.id = oi.order_id
      WHERE o.status <> 'cancelled'
      GROUP BY p.category
    )
    SELECT category, revenue FROM top ORDER BY revenue DESC
    """
    out = validate_sql(sql, demo_ctx())
    assert "LIMIT 1000" in out.upper()


def test_union_is_allowed():
    out = validate_sql("SELECT city FROM customers UNION SELECT category FROM products", demo_ctx())
    assert "UNION" in out.upper()
    assert "LIMIT 1000" in out.upper()


def test_schema_qualified_demo_table_is_allowed():
    out = validate_sql("SELECT count(*) FROM public.orders", demo_ctx())
    assert "LIMIT 1000" in out.upper()


def test_byod_blocks_star_and_sensitive_columns():
    ctx = TenantCtx(
        mode="schema_only",
        dialect="postgres",
        allowed_tables={"patients"},
        tenant_id="byod-test",
        max_rows=200,
    )
    assert "LIMIT 200" in validate_sql("SELECT id, name FROM patients", ctx).upper()
    with pytest.raises(SQLRejected):
        validate_sql("SELECT * FROM patients", ctx)
    with pytest.raises(SQLRejected):
        validate_sql("SELECT id, password_hash FROM patients", ctx)
    with pytest.raises(SQLRejected):
        validate_sql("SELECT id FROM other_table", ctx)


def test_byod_mysql_dialect():
    ctx = TenantCtx(
        mode="schema_only",
        dialect="mysql",
        allowed_tables={"notes"},
        tenant_id="mysql-test",
        max_rows=50,
    )
    out = validate_sql("SELECT `id`, `body` FROM `notes`", ctx)
    assert "LIMIT 50" in out.upper()
