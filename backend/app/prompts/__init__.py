from __future__ import annotations

from functools import lru_cache
from pathlib import Path

_PROMPT_DIR = Path(__file__).resolve().parent
VERSIONS = ("v1", "v2")


@lru_cache(maxsize=32)
def load_prompt(version: str, name: str) -> str:
    version = version if version in VERSIONS else "v2"
    path = _PROMPT_DIR / version / f"{name}.txt"
    if not path.exists():
        path = _PROMPT_DIR / "v2" / f"{name}.txt"
    return path.read_text(encoding="utf-8")
