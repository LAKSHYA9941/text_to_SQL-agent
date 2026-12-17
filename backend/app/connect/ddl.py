from __future__ import annotations

from typing import Any

import sqlglot
from sqlglot import exp

MAX_DDL_BYTES = 100_000
MAX_TABLES = 60
MAX_COLUMNS = 40
ALLOWED_DIALECTS = {"postgres", "mysql", "sqlite"}


def normalize_dialect(dialect: str | None) -> str:
    value = (dialect or "postgres").strip().lower()
    if value in ("postgresql", "postgres"):
        return "postgres"
    if value in ALLOWED_DIALECTS:
        return value
    raise ValueError("unsupported dialect")


def _reference_target(ref: exp.Expression | None) -> tuple[str, list[str]]:
    if not isinstance(ref, exp.Reference):
        return "", []
    target = ref.this
    if isinstance(target, exp.Schema):
        table_node = target.this
        if isinstance(table_node, exp.Table):
            table_name = table_node.name.lower()
            cols = [item.name.lower() for item in target.expressions if getattr(item, "name", None)]
            return table_name, cols
        cols = [item.name.lower() for item in target.expressions if getattr(item, "name", None)]
        return "", cols
    if isinstance(target, exp.Table):
        return target.name.lower(), []
    return "", []


def _add_table_constraint(node: exp.Expression, pk: set[str], fks: list[tuple[str, str, str]]) -> None:
    if isinstance(node, exp.PrimaryKey):
        pk.update(item.name.lower() for item in node.expressions if getattr(item, "name", None))
        return
    if isinstance(node, exp.ForeignKey):
        cols = [item.name.lower() for item in node.expressions if getattr(item, "name", None)]
        ref = node.args.get("reference") or node.args.get("references")
        ref_table, ref_cols = _reference_target(ref)
        for idx, col in enumerate(cols):
            ref_col = ref_cols[idx] if idx < len(ref_cols) else (ref_cols[0] if len(ref_cols) == 1 else "")
            fks.append((col, ref_table, ref_col))
        return
    if isinstance(node, exp.Constraint):
        for inner in node.expressions:
            _add_table_constraint(inner, pk, fks)
        return
    # Some engines emit a primary key as a column constraint node.
    if type(node).__name__ in ("PrimaryKeyColumnConstraint", "PrimaryKey"):
        for item in getattr(node, "expressions", []) or []:
            name = getattr(item, "name", None)
            if name:
                pk.add(name.lower())
    if type(node).__name__ == "UniqueColumnConstraint":
        return


def parse_pasted_schema(ddl: str, dialect: str = "postgres") -> dict[str, dict[str, Any]]:
    dialect = normalize_dialect(dialect)
    if not isinstance(ddl, str) or not ddl.strip():
        raise ValueError("no CREATE TABLE statements found")
    if len(ddl.encode("utf-8")) > MAX_DDL_BYTES:
        raise ValueError("schema too large")
    try:
        statements = sqlglot.parse(ddl, read=dialect)
    except Exception:
        raise ValueError("could not parse schema SQL")
    tables: dict[str, dict[str, Any]] = {}
    for stmt in statements:
        if stmt is None or not isinstance(stmt, exp.Create):
            continue
        if (stmt.args.get("kind") or "").upper() != "TABLE":
            continue
        schema_node = stmt.this
        if not isinstance(schema_node, exp.Schema) or not isinstance(schema_node.this, exp.Table):
            continue
        table_node = schema_node.this
        raw_name = (table_node.name or "").lower()
        if not raw_name:
            continue
        table_name = raw_name[:64]
        db_name = (table_node.db or "").lower()[:64]
        key = f"{db_name}.{table_name}" if db_name else table_name
        columns: list[dict[str, Any]] = []
        pk: set[str] = set()
        fks: list[tuple[str, str, str]] = []
        for node in schema_node.expressions:
            if isinstance(node, exp.ColumnDef):
                col_name = (node.name or "").lower()[:64]
                if not col_name:
                    continue
                kind_node = node.args.get("kind")
                col_type = kind_node.sql(dialect=dialect) if kind_node else "unknown"
                nullable = True
                comment = ""
                for constraint in node.args.get("constraints") or []:
                    ckind = constraint.kind if isinstance(constraint, exp.ColumnConstraint) else constraint
                    if ckind is None:
                        continue
                    if isinstance(ckind, exp.PrimaryKeyColumnConstraint):
                        pk.add(col_name)
                    elif isinstance(ckind, exp.NotNullColumnConstraint):
                        if not ckind.args.get("allow_null"):
                            nullable = False
                    elif isinstance(ckind, exp.Reference):
                        ref_table, ref_cols = _reference_target(ckind)
                        ref_col = ref_cols[0] if ref_cols else col_name
                        fks.append((col_name, ref_table, ref_col))
                    else:
                        comment_cls = getattr(exp, "CommentColumnConstraint", None)
                        if comment_cls is not None and isinstance(ckind, comment_cls):
                            comment = str(getattr(ckind, "this", "") or "")[:200]
                columns.append(
                    {
                        "name": col_name,
                        "type": col_type[:64],
                        "nullable": nullable,
                        "comment": comment,
                    }
                )
            else:
                _add_table_constraint(node, pk, fks)
        if len(columns) > MAX_COLUMNS:
            raise ValueError(f"too many columns in table {table_name}")
        tables[key] = {
            "columns": columns,
            "pk": pk,
            "fks": fks,
            "table_comment": "",
            "approx_rows": None,
        }
    if not tables:
        raise ValueError("no CREATE TABLE statements found")
    if len(tables) > MAX_TABLES:
        raise ValueError("too many tables; paste a smaller schema")
    return tables
