from __future__ import annotations

import logging
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

import psycopg

from .config import get_settings
from .context import TenantCtx

log = logging.getLogger(__name__)

META_SCHEMA = "app_meta"

META_DDL = [
    f"CREATE SCHEMA IF NOT EXISTS {META_SCHEMA}",
    f"""
    CREATE TABLE IF NOT EXISTS {META_SCHEMA}.llm_calls (
      id BIGSERIAL PRIMARY KEY,
      ts TIMESTAMPTZ DEFAULT now(),
      run_id UUID,
      node TEXT,
      provider TEXT,
      model TEXT,
      prompt_tokens INT,
      completion_tokens INT,
      latency_ms INT,
      notional_cost_usd NUMERIC(10,6),
      ok BOOLEAN,
      error TEXT
    )
    """,
    f"""
    CREATE TABLE IF NOT EXISTS {META_SCHEMA}.runs (
      run_id UUID PRIMARY KEY,
      ts TIMESTAMPTZ DEFAULT now(),
      question TEXT,
      final_sql TEXT,
      attempts INT,
      total_cost_usd NUMERIC(10,6),
      total_latency_ms INT,
      success BOOLEAN,
      mode TEXT,
      prompt_version TEXT
    )
    """,
    f"""
    CREATE TABLE IF NOT EXISTS {META_SCHEMA}.feedback (
      id BIGSERIAL PRIMARY KEY,
      ts TIMESTAMPTZ DEFAULT now(),
      question TEXT,
      sql TEXT,
      rating INT,
      comment TEXT,
      mode TEXT
    )
    """,
]


def _uuid(value: Any) -> UUID | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        return None


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime, time)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (list, dict)):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return str(bytes(value))
    return str(value)


def ensure_meta_tables() -> None:
    settings = get_settings()
    with psycopg.connect(settings.meta_url, connect_timeout=5) as conn:
        for statement in META_DDL:
            conn.execute(statement)
    conn.close()


def execute_sql(
    sql: str,
    ctx: TenantCtx,
    max_rows: int | None = None,
    timeout_ms: int | None = None,
) -> tuple[list[str], list[list[Any]], int]:
    """Run one already-validated SQL statement in a read-only transaction."""
    settings = get_settings()
    limit = max_rows or ctx.max_rows
    timeout = timeout_ms or ctx.statement_timeout_ms

    if ctx.mode == "connected":
        if not ctx.read_uri:
            raise RuntimeError("connected session has no database URI")
        from .connect.ssrf import connect_readonly

        conn = connect_readonly(ctx.read_uri)
    else:
        conn = psycopg.connect(settings.read_database_url, connect_timeout=5)

    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute(f"SET LOCAL statement_timeout = {int(timeout)}")
                cur.execute("SET LOCAL lock_timeout = '2000ms'")
                cur.execute(sql)
                if cur.description is None:
                    return [], [], 0
                columns = [desc.name for desc in cur.description]
                fetched = cur.fetchmany(limit)
                rows = [[_json_value(value) for value in row] for row in fetched]
                return columns, rows, len(rows)
    finally:
        try:
            conn.rollback()
        finally:
            conn.close()


def log_llm_call(
    run_id: Any,
    node: str,
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    latency_ms: int,
    notional_cost_usd: float,
    ok: bool,
    error: str | None = None,
) -> None:
    settings = get_settings()
    try:
        with psycopg.connect(settings.meta_url, connect_timeout=3) as conn:
            conn.execute(
                f"""
                INSERT INTO {META_SCHEMA}.llm_calls
                  (run_id, node, provider, model, prompt_tokens, completion_tokens,
                   latency_ms, notional_cost_usd, ok, error)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    _uuid(run_id),
                    node,
                    provider,
                    model,
                    prompt_tokens,
                    completion_tokens,
                    latency_ms,
                    round(float(notional_cost_usd), 6),
                    ok,
                    (error or "")[:500] or None,
                ),
            )
        conn.close()
    except Exception as exc:  # logging must never break the answer
        log.debug("llm_calls log failed: %s", exc)


def save_run(
    run_id: Any,
    question: str,
    final_sql: str,
    attempts: int,
    total_cost_usd: float,
    total_latency_ms: int,
    success: bool,
    mode: str,
    prompt_version: str,
) -> None:
    settings = get_settings()
    try:
        with psycopg.connect(settings.meta_url, connect_timeout=3) as conn:
            conn.execute(
                f"""
                INSERT INTO {META_SCHEMA}.runs
                  (run_id, question, final_sql, attempts, total_cost_usd,
                   total_latency_ms, success, mode, prompt_version)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (run_id) DO UPDATE SET
                  question = EXCLUDED.question,
                  final_sql = EXCLUDED.final_sql,
                  attempts = EXCLUDED.attempts,
                  total_cost_usd = EXCLUDED.total_cost_usd,
                  total_latency_ms = EXCLUDED.total_latency_ms,
                  success = EXCLUDED.success
                """,
                (
                    _uuid(run_id),
                    question[:4000],
                    final_sql[:10000],
                    int(attempts),
                    round(float(total_cost_usd), 6),
                    int(total_latency_ms),
                    bool(success),
                    mode,
                    prompt_version,
                ),
            )
        conn.close()
    except Exception as exc:
        log.debug("runs log failed: %s", exc)


def save_feedback(question: str, sql: str, rating: int, comment: str | None, mode: str) -> None:
    settings = get_settings()
    with psycopg.connect(settings.meta_url, connect_timeout=5) as conn:
        conn.execute(
            f"""
            INSERT INTO {META_SCHEMA}.feedback (question, sql, rating, comment, mode)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (question[:4000], sql[:10000], int(rating), (comment or "")[:2000] or None, mode),
        )
    conn.close()
