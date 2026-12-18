from __future__ import annotations

import os

from cryptography.fernet import Fernet

# Deterministic test environment. Set before app modules import config.
os.environ["ALLOW_PRIVATE_HOSTS"] = "false"
os.environ["ENABLE_BYOD"] = "true"
os.environ["API_KEY"] = ""
os.environ["EVAL_CACHE_ENABLED"] = "false"
os.environ["GEMINI_API_KEY"] = ""
os.environ["GROQ_API_KEY"] = ""
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["UPSTASH_REDIS_REST_URL"] = ""
os.environ["UPSTASH_REDIS_REST_TOKEN"] = ""
os.environ["CONNECT_TOKEN_KEY"] = Fernet.generate_key().decode()
os.environ["PROMPT_VERSION"] = "v2"
os.environ["FRONTEND_ORIGINS"] = "http://localhost:5173"

import pytest


@pytest.fixture(autouse=True)
def clean_state():
    from app.cache import clear_memory_cache
    from app.config import reset_settings_cache

    reset_settings_cache()
    clear_memory_cache()
    yield
    reset_settings_cache()
    clear_memory_cache()
