from __future__ import annotations

import logging
import time
from uuid import uuid4

from langgraph.graph import END, START, StateGraph

from .config import get_settings
from .context import TenantCtx
from .db import save_run
from .nodes.execute import execute_node
from .nodes.fix import fix_node
from .nodes.generate import generate_node
from .nodes.guard import guard_node
from .nodes.summarize import summarize_node
from .nodes.validate import validate_node
from .state import AgentState

log = logging.getLogger(__name__)

MAX_FIX_ATTEMPTS = 2

NODE_STATUS = {
    "guard": "Checking question",
    "generate": "Writing SQL",
    "validate": "Validating SQL",
    "execute": "Running query",
    "fix": "Fixing SQL",
    "summarize": "Explaining answer",
}


def route_after_guard(state: AgentState) -> str:
    return END if state.get("blocked") else "generate"


def route_after_validate(state: AgentState) -> str:
    if state.get("abstained"):
        return END
    if state.get("error"):
        if int(state.get("attempts") or 0) < MAX_FIX_ATTEMPTS:
            return "fix"
        return END
    if state["ctx"].mode == "schema_only":
        return "summarize"
    return "execute"


def route_after_execute(state: AgentState) -> str:
    if state.get("error"):
        if int(state.get("attempts") or 0) < MAX_FIX_ATTEMPTS:
            return "fix"
        return END
    return "summarize"


def build_graph():
    builder = StateGraph(AgentState)
    builder.add_node("guard", guard_node)
    builder.add_node("generate", generate_node)
    builder.add_node("validate", validate_node)
    builder.add_node("execute", execute_node)
    builder.add_node("fix", fix_node)
    builder.add_node("summarize", summarize_node)

    builder.add_edge(START, "guard")
    builder.add_conditional_edges("guard", route_after_guard, {"generate": "generate", END: END})
    builder.add_edge("generate", "validate")
    builder.add_conditional_edges(
        "validate",
        route_after_validate,
        {"execute": "execute", "fix": "fix", "summarize": "summarize", END: END},
    )
    builder.add_conditional_edges(
        "execute",
        route_after_execute,
        {"summarize": "summarize", "fix": "fix", END: END},
    )
    builder.add_edge("fix", "validate")
    builder.add_edge("summarize", END)
    return builder.compile()


app_graph = build_graph()


def initial_state(
    question: str,
    ctx: TenantCtx,
    run_id: str | None = None,
    prompt_version: str | None = None,
) -> AgentState:
    return {
        "question": question,
        "ctx": ctx,
        "sql": "",
        "error": None,
        "columns": [],
        "rows": [],
        "row_count": 0,
        "explanation": "",
        "attempts": 0,
        "blocked": False,
        "abstained": False,
        "executed": False,
        "run_id": run_id or str(uuid4()),
        "model_used": "",
        "provider_used": "",
        "cost_usd_notional": 0.0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "prompt_version": prompt_version or get_settings().prompt_version,
        "started_at": time.monotonic(),
    }


def finalize_state(raw_state: dict) -> dict:
    state = dict(raw_state)
    ctx: TenantCtx = state["ctx"]
    attempts = int(state.get("attempts") or 0)
    started = state.get("started_at")
    latency_ms = int((time.monotonic() - started) * 1000) if started else 0
    state["latency_ms"] = latency_ms
    state["cost_usd_notional"] = round(float(state.get("cost_usd_notional") or 0), 6)

    if not state.get("explanation"):
        if state.get("error"):
            if ctx.mode == "connected":
                state["explanation"] = (
                    "I could not run a valid read-only query for this question. "
                    "Try rephrasing it or check the schema."
                )
            else:
                state["explanation"] = (
                    f"I could not answer this question after {attempts} fix attempt(s). "
                    f"{state['error']}"
                )[:600]
        elif state.get("abstained"):
            state["explanation"] = "The question cannot be answered from the available schema."
        else:
            state["explanation"] = ""

    success = (not state.get("blocked")) and (not state.get("error") or bool(state.get("abstained")))
    state["success"] = bool(success)
    save_run(
        state.get("run_id"),
        state.get("question") or "",
        state.get("sql") or "",
        attempts,
        state["cost_usd_notional"],
        latency_ms,
        state["success"],
        ctx.mode,
        state.get("prompt_version") or get_settings().prompt_version,
    )
    return state


def run_agent(
    question: str,
    ctx: TenantCtx,
    run_id: str | None = None,
    prompt_version: str | None = None,
) -> dict:
    state = initial_state(question, ctx, run_id, prompt_version)
    result = app_graph.invoke(state)
    return finalize_state(result)


def stream_agent(
    question: str,
    ctx: TenantCtx,
    run_id: str | None = None,
    prompt_version: str | None = None,
):
    state = dict(initial_state(question, ctx, run_id, prompt_version))
    for chunk in app_graph.stream(state, stream_mode="updates"):
        for node, update in chunk.items():
            if isinstance(update, dict):
                state.update(update)
            yield {
                "type": "status",
                "node": node,
                "message": NODE_STATUS.get(node, node),
            }
    final = finalize_state(state)
    yield {"type": "final", "state": final}
