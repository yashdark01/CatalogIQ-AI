"""Prometheus observability metrics for AI enrichment, grounding, and hybrid matching."""
from __future__ import annotations

try:
    from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
except ImportError:  # pragma: no cover - graceful fallback if prometheus-client not installed
    CONTENT_TYPE_LATEST = "text/plain; version=0.0.4; charset=utf-8"

    class _NoopMetric:
        def labels(self, *args, **kwargs):
            return self

        def inc(self, *args, **kwargs):
            pass

        def observe(self, *args, **kwargs):
            pass

    def Counter(*args, **kwargs):  # type: ignore[misc]
        return _NoopMetric()

    def Histogram(*args, **kwargs):  # type: ignore[misc]
        return _NoopMetric()

    def generate_latest() -> bytes:
        return b"# prometheus_client not installed\n"


LLM_REQUESTS_TOTAL = Counter(
    "catalogiq_llm_requests_total",
    "Total LLM enrichment invocations",
    ["provider", "model", "status"],
)
LLM_TOKENS_TOTAL = Counter(
    "catalogiq_llm_tokens_total",
    "Total LLM tokens consumed",
    ["provider", "model", "token_type"],
)
LLM_LATENCY_SECONDS = Histogram(
    "catalogiq_llm_latency_seconds",
    "End-to-end LangGraph enrichment latency in seconds",
    ["provider", "model"],
)
GROUNDING_FAILURES_TOTAL = Counter(
    "catalogiq_grounding_failures_total",
    "Total enrichment runs with unsupported/stripped AI claims",
)
MATCH_DECISIONS_TOTAL = Counter(
    "catalogiq_match_decisions_total",
    "Total hybrid product matching decisions",
    ["decision"],
)
