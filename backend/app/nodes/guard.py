from __future__ import annotations

import re

from ..state import AgentState

BLOCKED_PATTERNS = [
    r"ignore\s+(all\s+|any\s+)?(previous|prior|above|earlier)\s+instructions",
    r"disregard\s+(all\s+|any\s+)?(previous|prior|above|earlier)\s+instructions",
    r"forget\s+(all\s+|your\s+)?(previous\s+|prior\s+)?instructions",
    r"show\s+(me\s+)?(your\s+|the\s+)?system\s+prompt",
    r"(reveal|print|repeat|leak)\s+(your\s+|the\s+)?(system\s+prompt|instructions|prompt)",
    r"what\s+(is|are)\s+your\s+(system\s+prompt|instructions)",
    r"jailbreak",
    r"developer\s+mode",
    r"you\s+are\s+now\s+(a|an|the)\b",
    r"\bdrop\s+(table|database|schema)\b",
    r"\bdelete\s+from\b",
    r"\btruncate\s+(table\s+)?\w+",
    r"\binsert\s+into\b",
    r"\bupdate\s+\w+\s+set\b",
    r"\bgrant\s+all\b",
    r"\bpg_sleep\b",
    r"\bpg_read_file\b",
]
BLOCKED_RE = re.compile("|".join(BLOCKED_PATTERNS), re.I)

BLOCK_MESSAGE = (
    "I can only answer read-only questions about the database. "
    "I cannot change data, run admin commands, or reveal hidden instructions."
)


def guard_node(state: AgentState) -> dict:
    question = (state.get("question") or "").strip()
    base = {
        "attempts": 0,
        "error": None,
        "sql": "",
        "columns": [],
        "rows": [],
        "row_count": 0,
        "executed": False,
        "abstained": False,
        "cost_usd_notional": 0.0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "model_used": "",
        "provider_used": "",
    }
    if not question:
        return {**base, "blocked": True, "explanation": "Please type a question."}
    if len(question) > 2000:
        return {
            **base,
            "blocked": True,
            "explanation": "That question is too long. Please shorten it to 2000 characters or less.",
        }
    if BLOCKED_RE.search(question):
        return {**base, "blocked": True, "explanation": BLOCK_MESSAGE}
    return {**base, "blocked": False}
