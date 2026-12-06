"""Multi-model AI provider registry and factory (Groq default)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel

from app.core.config import settings


class AIConfigError(Exception):
    """Raised when a requested AI provider or model is unsupported or unconfigured."""


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    model: str
    label: str
    input_cost_per_1m: float = 0.50
    output_cost_per_1m: float = 1.50
    pricing_version: str = "2026-12"


MODEL_CATALOG: list[ModelSpec] = [
    ModelSpec("groq", "openai/gpt-oss-120b", "Groq · GPT-OSS 120B", 0.15, 0.75),
    ModelSpec("groq", "openai/gpt-oss-20b", "Groq · GPT-OSS 20B", 0.10, 0.50),
    ModelSpec("groq", "qwen/qwen3.8-27b", "Groq · Qwen 3.8 27B", 0.20, 0.60),
    ModelSpec("openai", "gpt-4o-mini", "OpenAI · GPT-4o Mini", 0.15, 0.60),
    ModelSpec("openai", "gpt-4o", "OpenAI · GPT-4o", 2.50, 10.00),
    ModelSpec("anthropic", "claude-3-5-sonnet-latest", "Anthropic · Claude 3.5 Sonnet", 3.00, 15.00),
    ModelSpec("anthropic", "claude-3-5-haiku-latest", "Anthropic · Claude 3.5 Haiku", 0.80, 4.00),
    ModelSpec("google", "gemini-2.5-flash", "Google · Gemini 2.5 Flash", 0.15, 0.60),
    ModelSpec("google", "gemini-2.5-pro", "Google · Gemini 2.5 Pro", 1.25, 10.00),
]

_DEFAULT_PRICING = (0.50, 1.50)


def get_model_pricing(provider: str, model: str) -> tuple[float, float]:
    """Return (input_cost_per_1m_usd, output_cost_per_1m_usd) for a provider/model pair."""
    p = provider.strip().lower()
    m = model.strip()
    for spec in MODEL_CATALOG:
        if spec.provider == p and spec.model == m:
            return spec.input_cost_per_1m, spec.output_cost_per_1m
    return _DEFAULT_PRICING


def estimate_call_cost_usd(
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int = 0,
) -> float:
    """Compute estimated USD cost from input, cached input (50% rate), and output tokens."""
    in_rate, out_rate = get_model_pricing(provider, model)
    billable_cached = min(max(0, cached_tokens), max(0, prompt_tokens))
    uncached_prompt = max(0, prompt_tokens - billable_cached)
    cost = (
        (uncached_prompt / 1_000_000) * in_rate
        + (billable_cached / 1_000_000) * (in_rate * 0.5)
        + (max(0, completion_tokens) / 1_000_000) * out_rate
    )
    return round(cost, 6)

PROVIDER_KEY_ATTR = {
    "groq": "GROQ_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GOOGLE_API_KEY",
}


def resolve_provider_and_model(
    provider: str | None = None,
    model: str | None = None,
) -> tuple[str, str]:
    """Resolve provider and model, falling back to configured defaults (Groq)."""
    prov = (provider or settings.AI_DEFAULT_PROVIDER).strip().lower()
    if prov not in PROVIDER_KEY_ATTR:
        raise AIConfigError(
            f"Unsupported AI provider '{prov}'. Choose from: {', '.join(sorted(PROVIDER_KEY_ATTR))}."
        )

    if model and model.strip():
        mod = model.strip()
    elif prov == settings.AI_DEFAULT_PROVIDER:
        mod = settings.AI_DEFAULT_MODEL
    else:
        # First model for that provider in catalog
        mod = next(m.model for m in MODEL_CATALOG if m.provider == prov)

    return prov, mod


def is_provider_configured(provider: str) -> bool:
    attr = PROVIDER_KEY_ATTR.get(provider)
    if not attr:
        return False
    return bool(getattr(settings, attr, "").strip())


def list_available_models() -> list[dict[str, Any]]:
    """Return all catalog models with configuration status and default flag."""
    return [
        {
            "provider": m.provider,
            "model": m.model,
            "label": m.label,
            "configured": is_provider_configured(m.provider),
            "is_default": (
                m.provider == settings.AI_DEFAULT_PROVIDER
                and m.model == settings.AI_DEFAULT_MODEL
            ),
        }
        for m in MODEL_CATALOG
    ]


def get_chat_model(
    provider: str | None = None,
    model: str | None = None,
    temperature: float = 0.0,
) -> BaseChatModel:
    """Instantiate a LangChain BaseChatModel for the requested provider and model."""
    prov, mod = resolve_provider_and_model(provider, model)
    key_attr = PROVIDER_KEY_ATTR[prov]
    api_key = getattr(settings, key_attr, "").strip()
    if not api_key:
        raise AIConfigError(
            f"API key {key_attr} is not configured for provider '{prov}'."
        )

    timeout = settings.AI_TIMEOUT_SECONDS

    if prov == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(model=mod, api_key=api_key, temperature=temperature, timeout=timeout)

    if prov == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=mod, api_key=api_key, temperature=temperature, timeout=timeout)

    if prov == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(model=mod, api_key=api_key, temperature=temperature, timeout=timeout)

    if prov == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=mod, google_api_key=api_key, temperature=temperature, timeout=timeout
        )

    raise AIConfigError(f"Unsupported AI provider '{prov}'.")
