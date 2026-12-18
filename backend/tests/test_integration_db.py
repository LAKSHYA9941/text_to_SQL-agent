"""Database integration checks. Run only when RUN_DB_TESTS=1 and the demo DB is seeded."""
from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("RUN_DB_TESTS") != "1", reason="set RUN_DB_TESTS=1 with a seeded Postgres"
)


def test_seeded_counts_and_read_only_role():
    import psycopg

    from app.config import get_settings
    from app.db import execute_sql
    from app.schema_ctx import build_demo_ctx

    settings = get_settings()
    ctx = build_demo_ctx(force=True)
    assert "TABLE orders" in ctx.schema_ctx
    assert "One of: placed, shipped, delivered, cancelled" in ctx.schema_ctx
    assert "SAMPLE_ROWS" in ctx.schema_ctx
    columns, rows, count = execute_sql("SELECT count(*) AS n FROM orders LIMIT 10", ctx)
    assert columns == ["n"]
    assert count == 1
    assert rows[0][0] == 10_000

    # The read-only role must fail on writes and DDL.
    with psycopg.connect(settings.read_database_url) as conn:
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM orders")
        conn.rollback()
        with pytest.raises(psycopg.Error):
            conn.execute("CREATE TABLE x (a int)")
        conn.rollback()


def test_sql_guard_and_execution_still_works():
    from app.context import TenantCtx
    from app.db import execute_sql
    from app.sql_guard import ALLOWED_TABLES, validate_sql

    ctx = TenantCtx(allowed_tables=set(ALLOWED_TABLES), tenant_id="it", max_rows=100)
    sql = validate_sql("SELECT status, count(*) AS n FROM orders GROUP BY status ORDER BY status", ctx)
    columns, rows, _ = execute_sql(sql, ctx)
    assert columns == ["status", "n"]
    assert {row[0] for row in rows} == {"placed", "shipped", "delivered", "cancelled"}


def test_byod_connected_mode_blocks_writer_and_runs_read_only():
    from app.config import get_settings
    from app.connect.errors import ConnectBlocked
    from app.connect.introspect import introspect_database
    from app.db import execute_sql
    from app.schema_ctx import build_byod_ctx
    from app.sql_guard import validate_sql

    settings = get_settings()
    settings.allow_private_hosts = True  # local test database only
    settings.byod_connect_sslmode = "prefer"

    writer_uri = "postgresql://postgres:postgres@127.0.0.1:5432/shop"
    reader_uri = "postgresql://agent_ro:agent_ro_password@127.0.0.1:5432/shop"

    with pytest.raises(ConnectBlocked) as exc:
        introspect_database(writer_uri)
    assert exc.value.category == "writable_account"

    tables, _ = introspect_database(reader_uri, schemas=["public"], include_samples=False)
    assert "public.orders" in tables
    assert "public.customers" in tables
    ctx = build_byod_ctx(tables, "postgres", "connected", sid="it", read_uri=reader_uri)
    assert ctx.max_rows == 200
    sql = validate_sql(
        "SELECT status, count(*) AS n FROM orders GROUP BY status ORDER BY status", ctx
    )
    columns, rows, count = execute_sql(sql, ctx)
    assert columns == ["status", "n"]
    assert count == 4
    assert {row[0] for row in rows} == {"placed", "shipped", "delivered", "cancelled"}

    # Sample rows are opt-in and PII is masked before they reach the prompt.
    _, samples_text = introspect_database(reader_uri, schemas=["public"], include_samples=True)
    assert "SAMPLE_ROWS" in samples_text
    assert "***@example.com" in samples_text
    assert "@example.com" in samples_text
    assert "@" not in samples_text.replace("***@example.com", "").replace("@example.com", "")
