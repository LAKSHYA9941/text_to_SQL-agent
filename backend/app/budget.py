from __future__ import annotations

import time
from typing import Any

from .config import get_settings


class RunBudgetExceeded(Exception):
    pass


def check_budget(state: Any) -> None:
    settings = get_settings()
    started = state.get("started_at")
    if started and time.monotonic() - started > settings.max_run_seconds:
        raise RunBudgetExceeded("The run took too long. Try a simpler question.")
    tokens = int(state.get("prompt_tokens") or 0) + int(state.get("completion_tokens") or 0)
    if tokens > settings.max_run_tokens:
        raise RunBudgetExceeded("The run used too many tokens. Try a simpler question.")
