"""Unit tests for the multi-model AI provider registry (Groq default)."""
from __future__ import annotations

import pytest

from app.ai.providers import (
    AIConfigError,
    get_chat_model,
    list_available_models,
    resolve_provider_and_model,
)
from app.core.config import settings


def test_default_provider_is_groq():
    prov, mod = resolve_provider_and_model()
    assert prov == "groq"
    assert mod == "openai/gpt-oss-120b"


def test_list_models_marks_groq_default():
    models = list_available_models()
    defaults = [m for m in models if m["is_default"]]
    assert len(defaults) == 1
    assert defaults[0]["provider"] == "groq"
    assert defaults[0]["model"] == "openai/gpt-oss-120b"
    assert {"groq", "openai", "anthropic", "google"} == {m["provider"] for m in models}


def test_missing_api_key_raises_clean_error(monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", "")
    with pytest.raises(AIConfigError, match="GROQ_API_KEY"):
        get_chat_model("groq")


def test_unsupported_provider_raises():
    with pytest.raises(AIConfigError, match="Unsupported"):
        resolve_provider_and_model("unknown_provider")
