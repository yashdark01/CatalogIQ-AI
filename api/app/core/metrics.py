"""Prometheus observability metrics for AI enrichment, grounding, and hybrid matching."""
from __future__ import annotations

try:
    from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
except ImportError:  # pragma: no cover - graceful fallback if prometheus-client not installed
    CONTENT_TYPE_LATEST = "text/plain; version=0.0.4; charset=utf-8"

    class _NoopMetric:
        def labels(self, *args, **kwargs):
            return self

        def inc(self, *args, **kwargs):
            pass

        def set(self, *args, **kwargs):
            pass

        def observe(self, *args, **kwargs):
            pass

    def Counter(*args, **kwargs):
        return _NoopMetric()

    def Gauge(*args, **kwargs):
        return _NoopMetric()

    def Histogram(*args, **kwargs):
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
MATCH_VECTOR_FALLBACK_TOTAL = Counter(
    "catalogiq_match_vector_fallback_total",
    "Total matching runs that degraded away from pgvector ANN",
    ["reason"],
)
QUEUE_PENDING_MESSAGES = Gauge(
    "catalogiq_queue_pending_messages",
    "Pending (unacknowledged) Redis Stream messages per stream",
    ["stream"],
)
QUEUE_OLDEST_PENDING_SECONDS = Gauge(
    "catalogiq_queue_oldest_pending_seconds",
    "Age in seconds of the oldest pending Redis Stream message",
    ["stream"],
)
QUEUE_DLQ_DEPTH = Gauge(
    "catalogiq_queue_dlq_depth",
    "Number of entries in each dead-letter stream",
    ["stream"],
)
OUTBOX_PENDING_COUNT = Gauge(
    "catalogiq_outbox_pending_count",
    "Number of unsent PostgreSQL outbox events",
)
OUTBOX_OLDEST_PENDING_SECONDS = Gauge(
    "catalogiq_outbox_oldest_pending_seconds",
    "Age in seconds of the oldest pending PostgreSQL outbox event",
)
OUTBOX_FAILED_COUNT = Gauge(
    "catalogiq_outbox_failed_count",
    "Number of failed PostgreSQL outbox events",
)
FEED_SYNC_RUNS_TOTAL = Counter(
    "catalogiq_feed_sync_runs_total",
    "Total scheduled supplier feed sync outcomes",
    ["status"],
)
FEED_SYNC_LAST_SUCCESS_TIMESTAMP = Gauge(
    "catalogiq_feed_sync_last_success_timestamp_seconds",
    "Unix timestamp of the last successful supplier feed sync",
)
WORKER_RETRIES_TOTAL = Counter(
    "catalogiq_worker_retries_total",
    "Total worker message retries by stream and error class",
    ["stream", "error_class"],
)
WORKER_HEARTBEAT_TIMESTAMP = Gauge(
    "catalogiq_worker_heartbeat_timestamp_seconds",
    "Unix timestamp of the worker loop heartbeat",
    ["worker"],
)
IMPORT_STAGE_DURATION_SECONDS = Histogram(
    "catalogiq_import_stage_duration_seconds",
    "Duration of import processing stages in seconds",
    ["stage"],
)
IMPORT_ROWS_PROCESSED_TOTAL = Counter(
    "catalogiq_import_rows_processed_total",
    "Total supplier product rows processed by status",
    ["status"],
)
LLM_ESTIMATED_COST_USD_TOTAL = Counter(
    "catalogiq_llm_estimated_cost_usd_total",
    "Estimated LLM spend in USD by tenant, provider, and model",
    ["tenant_id", "provider", "model"],
)
STORAGE_OPERATIONS_TOTAL = Counter(
    "catalogiq_storage_operations_total",
    "Total S3/MinIO storage operations by op and status",
    ["op", "status"],
)
STORAGE_LATENCY_SECONDS = Histogram(
    "catalogiq_storage_latency_seconds",
    "S3/MinIO operation latency in seconds",
    ["op"],
)
DB_POOL_SIZE = Gauge(
    "catalogiq_db_pool_size",
    "Configured/current SQLAlchemy connection pool size",
)
DB_POOL_CHECKED_OUT = Gauge(
    "catalogiq_db_pool_checked_out",
    "Checked-out SQLAlchemy connections",
)
DB_POOL_OVERFLOW = Gauge(
    "catalogiq_db_pool_overflow",
    "SQLAlchemy overflow connection count",
)
