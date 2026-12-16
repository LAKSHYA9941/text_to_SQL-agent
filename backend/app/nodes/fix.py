from __future__ import annotations

from ..budget import check_budget
from ..config import get_settings
from ..llm import call_llm, extract_sql_output, is_cannot_answer
from ..prompts import load_prompt
from ..state import AgentState
from .generate import schema_message


def fix_node(state: AgentState) -> dict:
    check_budget(state)
    version = state.get("prompt_version") or get_settings().prompt_version
    system = load_prompt(version, "fix")
    attempts = int(state.get("attempts") or 0) + 1
    user = (
        schema_message(state)
        + "\n\nQuestion: "
        + state["question"].strip()
        + "\n\n<failed_sql>\n"
        + (state.get("sql") or "")[:6000]
        + "\n</failed_sql>\n\n<error>\n"
        + (state.get("error") or "unknown error")[:2000]
        + "\n</error>\n\nReturn one corrected SELECT statement only, or -- CANNOT_ANSWER: <reason>."
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    result = call_llm(messages, "fix", state.get("run_id"))
    raw = extract_sql_output(result.content)
    cannot, reason = is_cannot_answer(raw)
    base = {
        "attempts": attempts,
        "cost_usd_notional": float(state.get("cost_usd_notional") or 0) + result.cost_usd,
        "prompt_tokens": int(state.get("prompt_tokens") or 0) + result.prompt_tokens,
        "completion_tokens": int(state.get("completion_tokens") or 0) + result.completion_tokens,
        "model_used": result.model,
        "provider_used": result.provider,
    }
    if cannot:
        return {**base, "abstained": True, "sql": "", "explanation": reason, "error": None}
    return {**base, "abstained": False, "sql": raw, "error": None}
