from __future__ import annotations

import logging

from ..budget import check_budget
from ..db import execute_sql
from ..state import AgentState

log = logging.getLogger(__name__)


def execute_node(state: AgentState) -> dict:
    check_budget(state)
    ctx = state["ctx"]
    try:
        columns, rows, row_count = execute_sql(state["sql"], ctx)
        return {
            "columns": columns,
            "rows": rows,
            "row_count": row_count,
            "error": None,
            "executed": True,
        }
    except Exception as exc:
        log.info("SQL execution failed mode=%s error=%s", ctx.mode, type(exc).__name__)
        if ctx.mode == "connected":
            # Keep the raw message only for the internal fix prompt.
            detail = f"database error: {type(exc).__name__}"
        else:
            detail = f"execution error: {exc}"
        return {"columns": [], "rows": [], "row_count": 0, "executed": False, "error": detail}
