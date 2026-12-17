from __future__ import annotations

import logging
import re
from typing import Any

import psycopg
from psycopg import sql

from ..schema_ctx import (
    mask_value,
    render_samples,
    sensitivity_for_table,
    truncate,
)
from .errors import ConnectBlocked
from .ssrf import open_pinned_connection

log = logging.getLogger(__name__)

MAX_TABLES = 60
MAX_COLUMNS = 40
SAFE_SCHEMA_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def check_read_only_privileges(conn: psycopg.Connection) -> None:
    try:
        role = conn.execute(
            "SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        if role and any(bool(v) for v in role):
            raise ConnectBlocked("writable_account")
        writable = conn.execute(
            """
            SELECT n.nspname, c.relname
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind = 'r'
              AND n.nspname NOT IN ('pg_catalog', 'information_schema')
              AND (
                has_table_privilege(current_user, c.oid, 'INSERT')
                OR has_table_privilege(current_user, c.oid, 'UPDATE')
                OR has_table_privilege(current_user, c.oid, 'DELETE')
                OR has_table_privilege(current_user, c.oid, 'TRUNCATE')
              )
            LIMIT 1
            """
        ).fetchone()
        if writable:
            raise ConnectBlocked("writable_account")
    except ConnectBlocked:
        raise
    except Exception:
        raise ConnectBlocked("unreachable")


def _normalize_schemas(schemas: list[str] | None) -> list[str]:
    selected = [s.strip() for s in (schemas or []) if isinstance(s, str) and s.strip()]
    if not selected:
        return ["public"]
    if len(selected) > 5:
        raise ConnectBlocked("bad_uri")
    for name in selected:
        if not SAFE_SCHEMA_RE.match(name):
            raise ConnectBlocked("bad_uri")
    return list(dict.fromkeys(selected))


def introspect_database(
    uri: str,
    schemas: list[str] | None = None,
    include_samples: bool = False,
    fetch: psycopg.Connection | None = None,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Connect safely, verify read-only privileges, and read schema metadata."""
    selected = _normalize_schemas(schemas)
    conn = fetch if fetch is not None else open_pinned_connection(uri, read_only=True)
    owned = fetch is None
    try:
        check_read_only_privileges(conn)
        rows = conn.execute(
            """
            SELECT table_schema, table_name, column_name, data_type, is_nullable
            FROM information_schema.columns
            WHERE table_schema = ANY(%s)
              AND table_name NOT IN ('spatial_ref_sys')
            ORDER BY table_schema, table_name, ordinal_position
            """,
            (selected,),
        ).fetchall()
        if not rows:
            raise ConnectBlocked("empty_schema")
        table_order: list[str] = []
        tables: dict[str, dict[str, Any]] = {}
        for table_schema, table_name, column_name, data_type, is_nullable in rows:
            key = f"{table_schema}.{table_name}"
            if key not in tables:
                if len(tables) >= MAX_TABLES:
                    raise ConnectBlocked("too_many_tables")
                tables[key] = {
                    "columns": [],
                    "pk": set(),
                    "fks": [],
                    "table_comment": "",
                    "approx_rows": None,
                }
                table_order.append(key)
            if len(tables[key]["columns"]) >= MAX_COLUMNS:
                continue
            tables[key]["columns"].append(
                {
                    "name": column_name,
                    "type": data_type,
                    "nullable": is_nullable == "YES",
                    "comment": "",
                }
            )

        comments = conn.execute(
            """
            SELECT n.nspname, c.relname, a.attname, d.description
            FROM pg_description d
            JOIN pg_class c ON c.oid = d.objoid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = d.objsubid
            WHERE n.nspname = ANY(%s) AND d.objsubid > 0
            """,
            (selected,),
        ).fetchall()
        col_map = {
            (key, col["name"]): col
            for key, data in tables.items()
            for col in data["columns"]
        }
        for schema_name, table_name, column_name, description in comments:
            col = col_map.get((f"{schema_name}.{table_name}", column_name))
            if col is not None:
                col["comment"] = description or ""
        table_comments = conn.execute(
            """
            SELECT n.nspname, c.relname, d.description
            FROM pg_description d
            JOIN pg_class c ON c.oid = d.objoid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = ANY(%s) AND d.objsubid = 0
            """,
            (selected,),
        ).fetchall()
        for schema_name, table_name, description in table_comments:
            key = f"{schema_name}.{table_name}"
            if key in tables:
                tables[key]["table_comment"] = description or ""

        constraints = conn.execute(
            """
            SELECT tc.table_schema, tc.table_name, kcu.column_name, tc.constraint_type,
                   ccu.table_schema, ccu.table_name, ccu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON kcu.constraint_name = tc.constraint_name
             AND kcu.table_schema = tc.table_schema
             AND kcu.table_name = tc.table_name
            LEFT JOIN information_schema.constraint_column_usage ccu
              ON ccu.constraint_name = tc.constraint_name
             AND ccu.table_schema = tc.table_schema
            WHERE tc.table_schema = ANY(%s)
              AND tc.constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY')
            """,
            (selected,),
        ).fetchall()
        for table_schema, table_name, column_name, ctype, ref_schema, ref_table, ref_column in constraints:
            key = f"{table_schema}.{table_name}"
            if key not in tables:
                continue
            if ctype == "PRIMARY KEY":
                tables[key]["pk"].add(column_name)
            elif ctype == "FOREIGN KEY" and ref_table and ref_column:
                ref_name = ref_table if ref_schema == table_schema else f"{ref_schema}.{ref_table}"
                tables[key]["fks"].append((column_name, ref_name, ref_column))

        counts = conn.execute(
            """
            SELECT n.nspname, c.relname, c.reltuples
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind = 'r' AND n.nspname = ANY(%s)
            """,
            (selected,),
        ).fetchall()
        for schema_name, table_name, reltuples in counts:
            key = f"{schema_name}.{table_name}"
            if key in tables and reltuples is not None and reltuples >= 0:
                tables[key]["approx_rows"] = int(reltuples)

        samples_text = ""
        if include_samples:
            samples: dict[str, list[dict[str, Any]]] = {}
            for key in table_order[:MAX_TABLES]:
                schema_name, table_name = key.split(".", 1)
                cols = tables[key]["columns"]
                if not cols:
                    continue
                query = sql.SQL("SELECT * FROM {}.{} LIMIT 3").format(
                    sql.Identifier(schema_name), sql.Identifier(table_name)
                )
                try:
                    fetched = conn.execute(query).fetchall()
                except Exception:
                    continue
                sensitive = sensitivity_for_table(key, cols)
                col_names = [c["name"] for c in cols]
                items: list[dict[str, Any]] = []
                for row in fetched:
                    item: dict[str, Any] = {}
                    for idx, name in enumerate(col_names):
                        value = row[idx]
                        if f"{key}.{name}".lower() in sensitive or name.lower() in sensitive:
                            value = mask_value(name, value)
                        if isinstance(value, str):
                            value = truncate(value, 80)
                        item[name] = value
                    items.append(item)
                if items:
                    samples[key] = items
            samples_text = render_samples(samples)
        return {key: tables[key] for key in table_order}, samples_text
    except ConnectBlocked:
        raise
    except Exception:
        raise ConnectBlocked("unreachable")
    finally:
        if owned:
            try:
                conn.close()
            except Exception:
                pass
