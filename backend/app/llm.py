from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

from .config import get_settings
from .db import log_llm_call

log = logging.getLogger(__name__)

_last_eval_call_at = 0.0


class LLMUnavailable(Exception):
    pass


def _retry_after_seconds(exc: Exception) -> float | None:
    response = getattr(exc, "response", None)
    if response is not None:
        header = response.headers.get("retry-after") if hasattr(response, "headers") else None
        if header:
            try:
                return float(header)
            except ValueError:
                pass
        try:
            body = response.json()
            for detail in body.get("error", {}).get("details", []):
                delay = detail.get("retryDelay")
                if isinstance(delay, str) and delay.endswith("s"):
                    return float(delay[:-1])
        except Exception:
            pass
    match = re.search(r"retry in\s+([\d.]+)s", str(exc), re.I)
    if match:
        return float(match.group(1))
    return None


def _pace_eval_call() -> None:
    global _last_eval_call_at
    try:
        interval = float(os.getenv("EVAL_CALL_INTERVAL", "4.5"))
    except ValueError:
        interval = 4.5
    now = time.monotonic()
    if interval > 0 and _last_eval_call_at:
        wait = interval - (now - _last_eval_call_at)
        if wait > 0:
            time.sleep(wait)
    _last_eval_call_at = time.monotonic()


@dataclass
class LLMResult:
    content: str
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    latency_ms: int
    cached: bool = False


# Notional paid-tier prices in USD per 1M tokens. We pay $0 on free tiers;
# these numbers only prove that cost per question is tracked.
def provider_configs() -> list[dict[str, Any]]:
    s = get_settings()
    return [
        {
            "name": "gemini",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
            "api_key": s.gemini_api_key,
            "model": s.gemini_model,
            "input_price": 0.75,
            "output_price": 3.75,
        },
        {
            "name": "groq",
            "base_url": "https://api.groq.com/openai/v1",
            "api_key": s.groq_api_key,
            "model": s.groq_model,
            "input_price": 0.15,
            "output_price": 0.75,
        },
        {
            "name": "openrouter",
            "base_url": "https://openrouter.ai/api/v1",
            "api_key": s.openrouter_api_key,
            "model": s.openrouter_model,
            "input_price": 0.0,
            "output_price": 0.0,
        },
    ]


def _cache_file(provider: str, model: str, messages: list[dict[str, str]]) -> Path:
    s = get_settings()
    directory = Path(s.eval_cache_dir)
    if not directory.is_absolute():
        directory = Path(__file__).resolve().parents[1] / directory
    directory.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"provider": provider, "model": model, "messages": messages},
        sort_keys=True,
        ensure_ascii=False,
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return directory / f"{digest}.json"


def _read_cache(path: Path) -> LLMResult | None:
    try:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        data["cached"] = True
        return LLMResult(**data)
    except Exception:
        return None


def _write_cache(path: Path, result: LLMResult) -> None:
    try:
        data = asdict(result)
        data["cached"] = False
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:  # cache write must not break a live request
        log.debug("eval cache write failed: %s", exc)


def call_llm(messages: list[dict[str, str]], node: str, run_id: Any = None) -> LLMResult:
    settings = get_settings()
    configs = [cfg for cfg in provider_configs() if cfg["api_key"]]
    if not configs:
        raise LLMUnavailable(
            "No LLM API key is configured. Set GEMINI_API_KEY, GROQ_API_KEY or OPENROUTER_API_KEY."
        )

    last_error: Exception | None = None
    for cfg in configs:
        cache_path = None
        if settings.eval_cache_enabled:
            cache_path = _cache_file(cfg["name"], cfg["model"], messages)
            if not settings.eval_refresh:
                cached = _read_cache(cache_path)
                if cached is not None:
                    return cached

        client = OpenAI(
            api_key=cfg["api_key"],
            base_url=cfg["base_url"],
            timeout=20.0,
            max_retries=0,
        )
        attempts = 0
        rate_limit_retries = 0
        while attempts < 2:
            attempts += 1
            if settings.eval_cache_enabled:
                _pace_eval_call()
            started = time.perf_counter()
            try:
                response = client.chat.completions.create(
                    model=cfg["model"],
                    messages=messages,
                    temperature=0,
                    max_tokens=900,
                )
                latency_ms = int((time.perf_counter() - started) * 1000)
                content = ""
                if response.choices:
                    content = response.choices[0].message.content or ""
                if not isinstance(content, str) or not content.strip():
                    raise ValueError("empty response from provider")
                usage = response.usage
                prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
                cost = (
                    prompt_tokens / 1_000_000 * cfg["input_price"]
                    + completion_tokens / 1_000_000 * cfg["output_price"]
                )
                result = LLMResult(
                    content=content.strip(),
                    provider=cfg["name"],
                    model=cfg["model"],
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cost_usd=round(cost, 6),
                    latency_ms=latency_ms,
                )
                log_llm_call(
                    run_id,
                    node,
                    cfg["name"],
                    cfg["model"],
                    prompt_tokens,
                    completion_tokens,
                    latency_ms,
                    cost,
                    True,
                )
                if cache_path is not None:
                    _write_cache(cache_path, result)
                return result
            except Exception as exc:
                last_error = exc
                latency_ms = int((time.perf_counter() - started) * 1000)
                log.warning(
                    "LLM provider %s failed node=%s: %s", cfg["name"], node, type(exc).__name__
                )
                log_llm_call(run_id, node, cfg["name"], cfg["model"], 0, 0, latency_ms, 0.0, False, str(exc))
                status_code = getattr(exc, "status_code", None)
                if status_code == 429 and rate_limit_retries < 3:
                    rate_limit_retries += 1
                    wait = _retry_after_seconds(exc) or min(60.0, 15.0 * rate_limit_retries)
                    log.warning("LLM provider %s rate limited, waiting %.1fs", cfg["name"], wait)
                    time.sleep(wait)
                    attempts -= 1
                    continue
                transient = isinstance(exc, (APITimeoutError, APIConnectionError)) or (
                    isinstance(exc, APIStatusError) and exc.status_code >= 500
                )
                if transient and attempts < 2:
                    time.sleep(min(4.0, 0.5 * (2 ** (attempts - 1))) + random.random() * 0.25)
                    continue
                break
        # small jittered pause before the next provider
        time.sleep(0.05 + random.random() * 0.1)

    raise LLMUnavailable(f"All LLM providers failed. Last error: {type(last_error).__name__ if last_error else 'unknown'}")


def extract_sql_output(text: str) -> str:
    cleaned = text.strip()
    fence = re.search(r"```(?:sql)?\s*(.*?)```", cleaned, re.S | re.I)
    if fence:
        cleaned = fence.group(1).strip()
    if cleaned.lower().startswith("sql:"):
        cleaned = cleaned[4:].strip()
    return cleaned.strip()


def is_cannot_answer(text: str) -> tuple[bool, str]:
    match = re.search(r"--\s*CANNOT_ANSWER\s*:\s*(.*)", text, re.I)
    if match:
        return True, match.group(1).strip() or "The question cannot be answered from this schema."
    return False, ""
