from __future__ import annotations

from typing import Any, Optional, TypedDict

from .context import TenantCtx


class AgentState(TypedDict, total=False):
    question: str
    ctx: TenantCtx
    sql: str
    error: Optional[str]
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    explanation: str
    attempts: int
    blocked: bool
    abstained: bool
    executed: bool
    run_id: str
    model_used: str
    provider_used: str
    cost_usd_notional: float
    prompt_tokens: int
    completion_tokens: int
    prompt_version: str
    started_at: float
    latency_ms: int
