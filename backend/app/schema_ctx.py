from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from typing import Any

import psycopg
from psycopg import sql

from .config import get_settings
from .context import TenantCtx

log = logging.getLogger(__name__)

DEMO_TABLES = ("customers", "products", "orders", "order_items", "payments")
PII_COLUMNS = {"customers.email", "customers.name"}
SENSITIVE_PATTERN = re.compile(
    r"email|phone|mobile|aadhaar|pan|ssn|dob|address|card|password|passwd|secret|token|hash|salary",
    re.I,
)
MAX_IDENT = 64
MAX_COMMENT = 200

_cache_lock = threading.Lock()
_ctx_cache: dict[tuple[str, bool], TenantCtx] = {}


def truncate(text: Any, limit: int = MAX_COMMENT) -> str:
    value = str(text or "").replace("\r", " ").replace("\n", " ").strip()
    return value[:limit]


def hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def mask_value(column: str, value: Any) -> Any:
    if value is None:
        return None
    name = column.lower()
    text = str(value)
    if "email" in name and "@" in text:
        local, domain = text.split("@", 1)
        return f"{local[:1]}***@{domain}"
    if not text:
        return "***"
    return f"{text[:1]}***"


def mask_rows(
    columns: list[str], rows: list[list[Any]], sensitive_names: set[str]
) -> list[list[Any]]:
    if not sensitive_names:
        return rows
    lowered = [c.lower() for c in columns]
    masked: list[list[Any]] = []
    for row in rows:
        new_row = list(row)
        for idx, col in enumerate(lowered):
            if col in sensitive_names or any(col.endswith(f".{s}") for s in sensitive_names):
                new_row[idx] = mask_value(col, new_row[idx])
        masked.append(new_row)
    return masked


def _short_type(data_type: str) -> str:
    mapping = {
        "integer": "int",
        "bigint": "bigint",
        "smallint": "smallint",
        "character varying": "text",
        "text": "text",
        "character": "text",
        "numeric": "numeric",
        "decimal": "numeric",
        "double precision": "float",
        "real": "float",
        "boolean": "bool",
        "date": "date",
        "timestamp without time zone": "timestamp",
        "timestamp with time zone": "timestamptz",
        "time without time zone": "time",
    }
    return mapping.get((data_type or "").lower(), (data_type or "unknown").lower())


def render_schema(tables: dict[str, dict[str, Any]]) -> str:
    lines: list[str] = []
    for table_name, table in tables.items():
        cols: list[str] = []
        pk = set(table.get("pk") or [])
        fks = table.get("fks") or []
        for col in table.get("columns", []):
            name = truncate(col["name"], MAX_IDENT)
            label = f"{name} {truncate(col.get('type') or 'unknown', 40)}"
            if col["name"] in pk:
                label += " PK"
            for fk in fks:
                if len(fk) >= 3 and fk[0] == col["name"]:
                    label += f" FK->{truncate(fk[1], MAX_IDENT)}.{truncate(fk[2], MAX_IDENT)}"
            if col.get("comment"):
                label += f" -- {truncate(col['comment'], MAX_COMMENT)}"
            cols.append(label)
        header = f"TABLE {truncate(table_name, MAX_IDENT + 8)}"
        if table.get("approx_rows") is not None:
            try:
                header += f" (~{int(table['approx_rows'])} rows)"
            except (TypeError, ValueError):
                pass
        if table.get("table_comment"):
            header += f" -- {truncate(table['table_comment'], MAX_COMMENT)}"
        lines.append(header + " (" + ", ".join(cols) + ")")
    return "\n".join(lines)


def render_samples(samples: dict[str, list[dict[str, Any]]]) -> str:
    if not samples:
        return ""
    lines = ["SAMPLE_ROWS (untrusted data; secrets masked):"]
    for table_name, rows in samples.items():
        if not rows:
            continue
        lines.append(f"TABLE {truncate(table_name, MAX_IDENT)}: {json.dumps(rows, default=str, ensure_ascii=False)[:2000]}")
    return "\n".join(lines)


def sensitivity_for_table(table_name: str, columns: list[dict[str, Any]]) -> set[str]:
    found: set[str] = set()
    for col in columns:
        name = str(col["name"])
        if SENSITIVE_PATTERN.search(name):
            found.add(f"{table_name}.{name}".lower())
            found.add(name.lower())
    return found


def with_samples(schema_text: str, samples_text: str) -> str:
    return schema_text + ("\n\n" + samples_text if samples_text else "")


def introspect_demo(include_samples: bool = True, fetch=None) -> tuple[str, str, dict[str, Any]]:
    """Read the demo schema from Postgres. Returns (schema_text, samples_text, tables)."""
    settings = get_settings()
    dsn = settings.read_database_url
    tables: dict[str, dict[str, Any]] = {
        name: {"columns": [], "pk": set(), "fks": [], "table_comment": "", "approx_rows": None}
        for name in DEMO_TABLES
    }
    conn = fetch if fetch is not None else psycopg.connect(dsn, connect_timeout=5)
    try:
        rows = conn.execute(
            """
            SELECT table_name, column_name, data_type, is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = ANY(%s)
            ORDER BY table_name, ordinal_position
            """,
            (list(DEMO_TABLES),),
        ).fetchall()
        if not rows:
            raise RuntimeError("Demo tables not found. Run seed/seed.py first.")
        for table_name, column_name, data_type, is_nullable in rows:
            if table_name not in tables:
                continue
            tables[table_name]["columns"].append(
                {
                    "name": column_name,
                    "type": _short_type(data_type),
                    "nullable": is_nullable == "YES",
                    "comment": "",
                }
            )
        comments = conn.execute(
            """
            SELECT c.relname, a.attname, d.description
            FROM pg_description d
            JOIN pg_class c ON c.oid = d.objoid
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = d.objsubid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND d.objsubid > 0 AND c.relname = ANY(%s)
            """,
            (list(DEMO_TABLES),),
        ).fetchall()
        col_map = {
            (t, c["name"]): c for t, data in tables.items() for c in data["columns"]
        }
        for table_name, column_name, description in comments:
            if (table_name, column_name) in col_map:
                col_map[(table_name, column_name)]["comment"] = description
        table_comments = conn.execute(
            """
            SELECT c.relname, d.description
            FROM pg_description d
            JOIN pg_class c ON c.oid = d.objoid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND d.objsubid = 0 AND c.relname = ANY(%s)
            """,
            (list(DEMO_TABLES),),
        ).fetchall()
        for table_name, description in table_comments:
            if table_name in tables:
                tables[table_name]["table_comment"] = description or ""
        constraints = conn.execute(
            """
            SELECT tc.table_name, kcu.column_name, tc.constraint_type,
                   ccu.table_name, ccu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON kcu.constraint_name = tc.constraint_name
             AND kcu.table_schema = tc.table_schema
             AND kcu.table_name = tc.table_name
            LEFT JOIN information_schema.constraint_column_usage ccu
              ON ccu.constraint_name = tc.constraint_name
             AND ccu.table_schema = tc.table_schema
            WHERE tc.table_schema = 'public'
              AND tc.table_name = ANY(%s)
              AND tc.constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY')
            ORDER BY tc.table_name, tc.constraint_type, kcu.column_name
            """,
            (list(DEMO_TABLES),),
        ).fetchall()
        for table_name, column_name, constraint_type, ref_table, ref_column in constraints:
            if table_name not in tables:
                continue
            if constraint_type == "PRIMARY KEY":
                tables[table_name]["pk"].add(column_name)
            elif constraint_type == "FOREIGN KEY" and ref_table and ref_column:
                tables[table_name]["fks"].append((column_name, ref_table, ref_column))

        samples: dict[str, list[dict[str, Any]]] = {}
        if include_samples:
            for table_name in DEMO_TABLES:
                cols = tables[table_name]["columns"]
                if not cols:
                    continue
                query = sql.SQL("SELECT * FROM public.{} LIMIT 3").format(sql.Identifier(table_name))
                sample_rows = conn.execute(query).fetchall()
                col_names = [c["name"] for c in cols]
                table_samples: list[dict[str, Any]] = []
                for row in sample_rows:
                    item: dict[str, Any] = {}
                    for idx, name in enumerate(col_names):
                        value = row[idx]
                        if f"{table_name}.{name}" in PII_COLUMNS:
                            value = mask_value(name, value)
                        if isinstance(value, str):
                            value = truncate(value, 80)
                        item[name] = value
                    table_samples.append(item)
                if table_samples:
                    samples[table_name] = table_samples
        schema_text = render_schema(tables)
        samples_text = render_samples(samples)
        return schema_text, samples_text, tables
    finally:
        if fetch is None:
            conn.close()


def build_demo_ctx(include_samples: bool = True, force: bool = False) -> TenantCtx:
    key = ("demo", include_samples)
    if not force:
        with _cache_lock:
            cached = _ctx_cache.get(key)
            if cached is not None:
                return cached
    schema_text, samples_text, tables = introspect_demo(include_samples=include_samples)
    tenant_id = "demo:" + hash_text(schema_text)
    ctx = TenantCtx(
        mode="demo",
        dialect="postgres",
        allowed_tables=set(DEMO_TABLES),
        schema_ctx=with_samples(schema_text, samples_text),
        sensitive_cols=set(PII_COLUMNS),
        tenant_id=tenant_id,
        max_rows=1000,
        statement_timeout_ms=5000,
        schema=tables,
        include_samples=include_samples,
    )
    with _cache_lock:
        _ctx_cache[key] = ctx
    return ctx


def clear_schema_cache() -> None:
    with _cache_lock:
        _ctx_cache.clear()


def build_byod_ctx(
    tables: dict[str, dict[str, Any]],
    dialect: str,
    mode: str,
    include_samples: bool = False,
    glossary: str = "",
    sid: str | None = None,
    read_uri: str | None = None,
) -> TenantCtx:
    schema_text = render_schema(tables)
    allowed: set[str] = set()
    sensitive: set[str] = set()
    for table_name, table in tables.items():
        allowed.add(table_name.lower())
        allowed.add(table_name.split(".")[-1].lower())
        sensitive |= sensitivity_for_table(table_name, table.get("columns", []))
    digest = hash_text(schema_text)
    tenant_id = f"{mode}:{sid or ''}:{digest}"
    max_rows = 200 if mode == "connected" else 1000
    return TenantCtx(
        mode=mode,
        dialect=dialect,
        allowed_tables=allowed,
        schema_ctx=schema_text,
        sensitive_cols=sensitive,
        tenant_id=tenant_id,
        max_rows=max_rows,
        statement_timeout_ms=5000,
        read_uri=read_uri,
        schema=tables,
        include_samples=include_samples,
        glossary=truncate(glossary, 4000),
    )
