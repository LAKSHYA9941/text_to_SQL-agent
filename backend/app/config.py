from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

try:
    from dotenv import load_dotenv

    _ROOT = Path(__file__).resolve().parents[2]
    load_dotenv(_ROOT / ".env")
except Exception:  # pragma: no cover - dotenv is optional
    pass


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass
class Settings:
    database_url: str
    read_database_url: str
    meta_database_url: str
    prompt_version: str
    api_key: str
    enable_byod: bool
    gemini_api_key: str
    groq_api_key: str
    openrouter_api_key: str
    gemini_model: str
    groq_model: str
    openrouter_model: str
    upstash_redis_rest_url: str
    upstash_redis_rest_token: str
    connect_token_key: str
    allowed_connect_ports: set[int]
    allow_private_hosts: bool
    byod_connect_sslmode: str
    frontend_origins: list[str]
    rate_limit_demo_per_hour: int
    rate_limit_connect_per_hour: int
    rate_limit_byod_session_questions: int
    rate_limit_byod_ip_per_day: int
    max_run_seconds: int
    max_run_tokens: int
    eval_cache_dir: str
    eval_cache_enabled: bool
    eval_refresh: bool
    is_lambda: bool

    @property
    def meta_url(self) -> str:
        return self.meta_database_url or self.database_url

    @property
    def configured_providers(self) -> list[str]:
        names = []
        if self.gemini_api_key:
            names.append("gemini")
        if self.groq_api_key:
            names.append("groq")
        if self.openrouter_api_key:
            names.append("openrouter")
        return names


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    ports = set()
    for part in os.getenv("ALLOWED_CONNECT_PORTS", "5432,6543").split(","):
        part = part.strip()
        if part.isdigit():
            ports.add(int(part))
    return Settings(
        database_url=os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/shop").strip(),
        read_database_url=os.getenv(
            "READ_AGENT_RO_URL", "postgresql://agent_ro:agent_ro_password@localhost:5432/shop"
        ).strip(),
        meta_database_url=os.getenv("META_DATABASE_URL", "").strip(),
        prompt_version=os.getenv("PROMPT_VERSION", "v2").strip() or "v2",
        api_key=os.getenv("API_KEY", ""),
        enable_byod=_bool("ENABLE_BYOD", True),
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        groq_api_key=os.getenv("GROQ_API_KEY", ""),
        openrouter_api_key=os.getenv("OPENROUTER_API_KEY", ""),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
        groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        openrouter_model=os.getenv("OPENROUTER_MODEL", "meta/muse-ember-1.1:free"),
        upstash_redis_rest_url=os.getenv("UPSTASH_REDIS_REST_URL", ""),
        upstash_redis_rest_token=os.getenv("UPSTASH_REDIS_REST_TOKEN", ""),
        connect_token_key=os.getenv("CONNECT_TOKEN_KEY", ""),
        allowed_connect_ports=ports or {5432, 6543},
        allow_private_hosts=_bool("ALLOW_PRIVATE_HOSTS", False),
        byod_connect_sslmode=os.getenv("BYOD_CONNECT_SSLMODE", "require").strip() or "require",
        frontend_origins=[
            o.strip()
            for o in os.getenv(
                "FRONTEND_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
            ).split(",")
            if o.strip()
        ],
        rate_limit_demo_per_hour=_int("RATE_LIMIT_DEMO_PER_HOUR", 20),
        rate_limit_connect_per_hour=_int("RATE_LIMIT_CONNECT_PER_HOUR", 5),
        rate_limit_byod_session_questions=_int("RATE_LIMIT_BYOD_SESSION_QUESTIONS", 15),
        rate_limit_byod_ip_per_day=_int("RATE_LIMIT_BYOD_IP_PER_DAY", 50),
        max_run_seconds=_int("MAX_RUN_SECONDS", 45),
        max_run_tokens=_int("MAX_RUN_TOKENS", 30000),
        eval_cache_dir=os.getenv("EVAL_CACHE_DIR", "evals/cache"),
        eval_cache_enabled=_bool("EVAL_CACHE_ENABLED", False),
        eval_refresh=_bool("EVAL_REFRESH", False),
        is_lambda=bool(os.getenv("AWS_LAMBDA_FUNCTION_NAME")),
    )


def reset_settings_cache() -> None:
    get_settings.cache_clear()
