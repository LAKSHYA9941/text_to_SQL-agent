from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from .budget import RunBudgetExceeded
from .cache import cache_get_json, cache_set_json
from .config import get_settings
from .context import TenantCtx
from .graph import run_agent, stream_agent
from .llm import LLMUnavailable

log = logging.getLogger(__name__)

LLM_UNAVAILABLE_MESSAGE = (
    "The LLM service is not available right now. Check the API keys or try again later."
)
GENERIC_ERROR_MESSAGE = "Something went wrong while answering. Please try again."
BUDGET_MESSAGE = "The run took too long or used too many tokens. Try a simpler question."


def friendly_error(exc: Exception) -> tuple[int, str]:
    if isinstance(exc, LLMUnavailable):
        return 503, LLM_UNAVAILABLE_MESSAGE
    if isinstance(exc, RunBudgetExceeded):
        return 504, BUDGET_MESSAGE
    if isinstance(exc, RuntimeError) and "Demo tables not found" in str(exc):
        return 503, "The demo database is not ready. Run the seed script first."
    if isinstance(exc, Exception) and type(exc).__name__ == "OperationalError":
        return 503, "The database is not reachable right now. Try again later."
    return 500, GENERIC_ERROR_MESSAGE


def edition_version(prompt_version: str | None = None) -> str:
    return prompt_version or get_settings().prompt_version


def cache_key(question: str, ctx: TenantCtx, prompt_version: str) -> str:
    normalized = " ".join(question.lower().split())
    payload = json.dumps(
        {
            "q": normalized,
            "tenant": ctx.tenant_id,
            "mode": ctx.mode,
            "prompt_version": prompt_version,
        },
        sort_keys=True,
    )
    return "t2s:answer:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_response(state: dict, prompt_version: str | None = None) -> dict[str, Any]:
    ctx: TenantCtx = state["ctx"]
    rows = state.get("rows") or []
    return {
        "question": state.get("question") or "",
        "sql": state.get("sql") or "",
        "columns": state.get("columns") or [],
        "rows": rows,
        "explanation": state.get("explanation") or "",
        "attempts": int(state.get("attempts") or 0),
        "model_used": state.get("model_used") or "none",
        "cost_usd_notional": round(float(state.get("cost_usd_notional") or 0), 6),
        "latency_ms": int(state.get("latency_ms") or 0),
        "executed": bool(state.get("executed")),
        "mode": ctx.mode,
        "blocked": bool(state.get("blocked")),
        "abstained": bool(state.get("abstained")),
        "row_count": int(state.get("row_count") or len(rows)),
        "cached": False,
    }


def ask(question: str, ctx: TenantCtx, prompt_version: str | None = None) -> dict[str, Any]:
    version = edition_version(prompt_version)
    key = None
    if ctx.mode == "demo":
        key = cache_key(question, ctx, version)
        cached = cache_get_json(key)
        if cached is not None:
            cached["cached"] = True
            return cached
    state = run_agent(question, ctx, prompt_version=version)
    response = build_response(state, version)
    if key is not None and not response["blocked"]:
        cache_set_json(key, response, 3600)
    return response


def ask_stream(question: str, ctx: TenantCtx, prompt_version: str | None = None):
    version = edition_version(prompt_version)
    key = None
    if ctx.mode == "demo":
        key = cache_key(question, ctx, version)
        cached = cache_get_json(key)
        if cached is not None:
            cached["cached"] = True
            yield {"type": "status", "node": "cache", "message": "Loaded from cache"}
            yield {"type": "result", "data": cached}
            return
    try:
        for event in stream_agent(question, ctx, prompt_version=version):
            if event["type"] == "final":
                response = build_response(event["state"], version)
                if key is not None and not response["blocked"]:
                    cache_set_json(key, response, 3600)
                yield {"type": "result", "data": response}
            else:
                yield event
    except Exception as exc:
        if isinstance(exc, (LLMUnavailable, RunBudgetExceeded)):
            message = LLM_UNAVAILABLE_MESSAGE if isinstance(exc, LLMUnavailable) else BUDGET_MESSAGE
        else:
            log.warning("Stream failed: %s", type(exc).__name__)
            message = GENERIC_ERROR_MESSAGE
        yield {"type": "error", "message": message}
