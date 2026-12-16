from __future__ import annotations

import json
import logging

from ..budget import check_budget
from ..config import get_settings
from ..db import execute_sql  # noqa: F401  (kept for clarity of dependencies)
from ..llm import LLMUnavailable, call_llm
from ..prompts import load_prompt
from ..schema_ctx import mask_rows
from ..state import AgentState

log = logging.getLogger(__name__)


def _fallback_explanation(state: AgentState) -> str:
    ctx = state["ctx"]
    if ctx.mode == "schema_only" or not state.get("executed"):
        return "This SQL query answers the question. It was not run because this is SQL-only mode."
    row_count = int(state.get("row_count") or len(state.get("rows") or []))
    if row_count == 0:
        return "The query returned no rows."
    return f"The query returned {row_count} row(s). See the table for the values."


def summarize_node(state: AgentState) -> dict:
    check_budget(state)
    if state.get("abstained"):
        return {}
    ctx = state["ctx"]
    version = state.get("prompt_version") or get_settings().prompt_version
    system = load_prompt(version, "summarize")
    columns = state.get("columns") or []
    rows = state.get("rows") or []
    row_count = int(state.get("row_count") or len(rows))
    masked = mask_rows(columns, rows[:20], ctx.sensitive_names())
    data = {
        "mode": ctx.mode,
        "executed": bool(state.get("executed")),
        "row_count": row_count,
        "columns": columns,
        "rows": masked,
        "note": "rows are masked and capped at 20",
    }
    data_text = json.dumps(data, default=str, ensure_ascii=False)[:8000]
    user = (
        "Question: "
        + state["question"].strip()
        + "\n\n<generated_sql>\n"
        + (state.get("sql") or "")[:6000]
        + "\n</generated_sql>\n\n<data>\n"
        + data_text
        + "\n</data>\n\nExplain the answer in 2-3 plain-English sentences using only these values."
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    try:
        result = call_llm(messages, "summarize", state.get("run_id"))
        return {
            "explanation": result.content.strip(),
            "cost_usd_notional": float(state.get("cost_usd_notional") or 0) + result.cost_usd,
            "prompt_tokens": int(state.get("prompt_tokens") or 0) + result.prompt_tokens,
            "completion_tokens": int(state.get("completion_tokens") or 0) + result.completion_tokens,
            "model_used": state.get("model_used") or result.model,
            "provider_used": state.get("provider_used") or result.provider,
        }
    except (LLMUnavailable, Exception) as exc:  # summary failure must not lose the SQL result
        log.warning("summarize fallback used: %s", type(exc).__name__)
        updates: dict = {"explanation": _fallback_explanation(state)}
        if not state.get("model_used"):
            updates["model_used"] = "fallback"
        return updates
