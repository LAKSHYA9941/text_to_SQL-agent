from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

from .context import TenantCtx

ALLOWED_TABLES = {"customers", "products", "orders", "order_items", "payments"}
BLOCKED_FUNCS = {
    "pg_sleep",
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_stat_file",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "set_config",
    "lo_import",
    "lo_export",
    "dblink",
    "dblink_exec",
    "copy_to",
    "copy_from",
    "query_to_xml",
    "current_setting",
}
MAX_LIMIT = 1000
COMMENT_RE = re.compile(r"/\*|--")
# Columns that are always blocked in BYOD mode.
HARD_BLOCK_COLUMN_RE = re.compile(
    r"(^|_)(password|passwd|pwd|secret|token|api_key|apikey|private_key|hash|salt)($|_)"
)

_BLOCKED_NODE_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Drop",
    "Create",
    "Alter",
    "Command",
    "Merge",
    "Set",
    "Copy",
    "Transaction",
    "Commit",
    "Rollback",
    "Grant",
    "Revoke",
    "TruncateTable",
    "Into",
    "LoadData",
    "Execute",
    "Call",
    "Use",
)


class SQLRejected(Exception):
    pass


def _default_ctx() -> TenantCtx:
    return TenantCtx(
        mode="demo",
        dialect="postgres",
        allowed_tables=set(ALLOWED_TABLES),
        tenant_id="demo",
        max_rows=MAX_LIMIT,
    )


def validate_sql(sql: str, ctx: TenantCtx | None = None) -> str:
    ctx = ctx or _default_ctx()
    if not sql or not sql.strip():
        raise SQLRejected("empty SQL")
    if len(sql) > 20_000:
        raise SQLRejected("SQL too long")
    if COMMENT_RE.search(sql):
        raise SQLRejected("SQL comments are not allowed")
    dialect = ctx.dialect or "postgres"
    try:
        parsed = sqlglot.parse(sql, read=dialect)
    except sqlglot.errors.ParseError as exc:
        raise SQLRejected(f"parse error: {exc}") from exc
    except Exception as exc:
        raise SQLRejected(f"parse error: {exc}") from exc

    stmts = [stmt for stmt in parsed if stmt is not None]
    if len(stmts) != 1:
        raise SQLRejected("exactly one statement allowed")
    tree = stmts[0]

    if not isinstance(tree, (exp.Select, exp.Union)) and not tree.find(exp.Select):
        raise SQLRejected("only SELECT allowed")

    for node_name in _BLOCKED_NODE_NAMES:
        node_cls = getattr(exp, node_name, None)
        if node_cls is not None and tree.find(node_cls):
            raise SQLRejected(f"{node_name} not allowed")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        name = (table.name or "").lower()
        if not name:
            continue
        if name in cte_names and not table.db:
            continue
        if not ctx.allowed_table_match(table.db, name):
            raise SQLRejected(f"table not allowed: {name}")
        if table.catalog:
            raise SQLRejected("cross-database references are not allowed")

    for func in tree.find_all(exp.Func):
        fname = (func.name or "").lower()
        if not fname:
            try:
                fname = (func.sql_name() or "").lower()
            except Exception:
                fname = ""
        if fname in BLOCKED_FUNCS:
            raise SQLRejected(f"function not allowed: {fname}")

    if ctx.is_byod:
        for column in tree.find_all(exp.Column):
            if HARD_BLOCK_COLUMN_RE.search((column.name or "").lower()):
                raise SQLRejected(f"sensitive column not allowed: {column.name}")
        for star in tree.find_all(exp.Star):
            if isinstance(star.parent, exp.Select):
                raise SQLRejected("SELECT * is not allowed; list columns explicitly")

    if not tree.args.get("limit"):
        tree = tree.limit(ctx.max_rows or MAX_LIMIT)
    else:
        limit_node = tree.args.get("limit")
        expression = limit_node.expression if limit_node is not None else None
        if isinstance(expression, exp.Literal) and expression.is_int:
            try:
                if int(expression.this) > (ctx.max_rows or MAX_LIMIT):
                    tree.set("limit", exp.Limit(expression=exp.Literal.number(ctx.max_rows or MAX_LIMIT)))
            except ValueError:
                pass

    return tree.sql(dialect=dialect)
