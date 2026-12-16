from __future__ import annotations

from ..sql_guard import SQLRejected, validate_sql
from ..state import AgentState


def validate_node(state: AgentState) -> dict:
    if state.get("abstained"):
        return {"error": None}
    ctx = state["ctx"]
    try:
        validated = validate_sql(state.get("sql") or "", ctx)
        return {"sql": validated, "error": None}
    except SQLRejected as exc:
        return {"error": f"SQL validation failed: {exc}"}
