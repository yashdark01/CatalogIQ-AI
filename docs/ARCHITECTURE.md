# Technical Architecture — CatalogIQ AI

## 1. System Topology
CatalogIQ AI runs as a 7-service Docker Compose stack (`postgres`, `redis`, `minio`, one-shot `migrate`, `api`, `worker`, `web`) in development and an 8-service stack (adding `caddy` TLS reverse proxy in `docker-compose.prod.yml`) in production. See [DIAGRAMS.md](DIAGRAMS.md) for the full visual diagrams:
- [System Architecture Diagram](DIAGRAMS.md#1-system-architecture-diagram)
- [Detailed User Flow Diagram](DIAGRAMS.md#2-detailed-user-flow-diagram)
- [End-to-End Sequence Diagram](DIAGRAMS.md#3-end-to-end-sequence-diagram-upload-live-sse-ai-enrichment-hitl--publish)
- [Import Job Lifecycle & State Workflow](DIAGRAMS.md#4-import-job-lifecycle--state-workflow)
- [AI Enrichment, Grounding & Matching Workflow](DIAGRAMS.md#5-ai-enrichment-grounding--matching-workflow)

```mermaid
flowchart LR
  User["Browser (Next.js UI :3000)"] --> Web["web (Next.js 15)"]
  Web -->|"Proxy /api/*"| API["api (FastAPI :8000)"]
  API -->|"Async SQLAlchemy"| PG["postgres (:5432)"]
  API -->|"S3 Put/Get"| MinIO["minio (:9000)"]
  API -->|"Streams & Pub/Sub"| Redis["redis (:6379)"]
  Redis -->|"Consume catalog:imports / enrich / publish"| Worker["worker (Python Async)"]
  Worker --> PG
  Worker --> MinIO
  Worker -->|"LangGraph"| LLM["Groq / OpenAI / Anthropic / Gemini"]
```

---

## 2. Repository Layout

| Path | Responsibility |
| :--- | :--- |
| `api/app/main.py` | FastAPI app factory, request ID & logging middleware (with production error redaction & buffering bypass), `/health`, `/metrics`, `/metrics/prometheus`, router mounts (`/api/v1/auth`, `/api/v1/catalog`, `/api/v1/ai`, `/api/v1`). |
| `api/app/core/metrics.py` | Prometheus counters & histograms (`catalogiq_llm_requests_total`, `catalogiq_llm_tokens_total`, `catalogiq_llm_latency_seconds`, `catalogiq_grounding_failures_total`, `catalogiq_match_decisions_total`). |
| `api/app/core/storage.py` | Streaming S3/MinIO upload/download helpers (`spool_upload_file`, `put_object_stream`, `download_to_temp_file`) backed by `SpooledTemporaryFile`. |
| `api/app/models/__init__.py` | SQLAlchemy 2.0 async models (`Tenant`, `User`, `Supplier`, `SupplierMembership`, `SupplierMappingProfile`, `ImportJob`, `SupplierProduct`, `CanonicalProduct` with 384-dim `embedding`, `SupplierOffer`, `ProductMatch`, `EnrichmentRun`, `ReviewTask`, `ChannelListing`, `AuditEvent`). |
| `api/app/api/deps.py` | Cookie JWT authentication (`get_current_user`), role checks (`IMPORT_ALLOWED_ROLES`), and supplier membership enforcement (`require_supplier_access`). |
| `api/app/api/routes/auth.py` | Login, logout, and `/me` endpoints. |
| `api/app/api/routes/ai.py` | Supported AI provider/model discovery (`GET /api/v1/ai/models`). |
| `api/app/api/routes/catalog.py` | Catalogue, supplier, mapping, import, inspect, product, review, audit, listing, and dashboard endpoints. |
| `api/app/api/routes/mappings.py` | Intelligent Schema Mapping Engine endpoints (`/mappings/suggest`, `/approve`, `/reject`, schema drift validation). |
| `api/app/services/mapping/` | 5-stage schema mapping engine (`canonical_schema`, `header_normalizer`, `alias_matcher`, `profiler`, `semantic_matcher`, `llm_mapper`, `validator`, `engine`). |
| `web/src/components/ui/import-stepper.tsx` | 6-step horizontal import & mapping wizard (`Upload -> Preprocessing -> AutoMapping -> Cleanup -> Review -> Submit`). |
| `api/app/worker.py` | Background worker running 3 isolated concurrent Redis Streams loops (`catalog:imports`, `catalog:enrich`, `catalog:publish`) with leases, retries, DLQs, and SSE progress events. |
| `api/app/services/parser.py` | Streaming/batch parser (`read_stream_batches`, `read_csv_stream`) for CSV (with BOM & duplicate header checks), XLSX (`read_only=True`), and JSON/NDJSON. |
| `api/app/services/validation.py` | Canonical field mapping (`KNOWN_CANONICAL_FIELDS`, `FALLBACK_ALIASES`), deterministic row validation (`VALID`, `REVIEW`, `FAILED`), and `attributes` preservation. |
| `api/app/ai/providers.py` | Multi-provider LLM factory (`groq` default `openai/gpt-oss-120b`, `openai`, `anthropic`, `google`). |
| `api/app/ai/embeddings.py` | Local ONNX product embeddings (`fastembed` `BAAI/bge-small-en-v1.5`, 384-dim) with deterministic offline hash fallback. |
| `api/app/ai/graph.py` | 4-node LangGraph enrichment & grounding pipeline (`load_evidence -> extract_and_classify -> validate_output -> calculate_quality`) with `include_raw=True` token tracking, category evidence validation, and retry/timeout guards. |
| `api/app/services/matching.py` | 3-stage Hybrid Product Matching (`ALGORITHM_VERSION = "3.0"`): Exact Barcode + `pg_trgm` Lexical + `pgvector` Semantic RRF + Unit Normalization & Variant Conflict Guard. |
| `api/app/services/enrichment_service.py` | Orchestrates concurrent enrichment (`asyncio.Semaphore(5)`), failure-safe caching, hybrid matching, idempotent `CanonicalProduct`/`SupplierOffer`/`ReviewTask` persistence. |
| `api/app/services/channels.py` | Channel adapter registry (`amazon_sandbox`, `shopify_sandbox`, `flipkart_sandbox`) for publish & remote status reconciliation. |
| `web/src/store/catalogApi.ts` | RTK Query API slice for all frontend-to-backend calls with cache tag invalidation. |
| `web/src/app/(app)/` | Authenticated Next.js App Router pages sharing `AppLayout` sidebar/topbar and `PageHeader`. |

---

## 3. End-to-End Data Flow

```mermaid
sequenceDiagram
  participant UI as Web UI
  participant API as FastAPI
  participant MinIO as MinIO S3
  participant Redis as Redis Streams
  participant Worker as Async Worker
  participant DB as PostgreSQL

  UI->>API: POST /api/v1/catalog/imports (or /inspect -> /confirm)
  API->>MinIO: Upload raw CSV/XLSX/JSON
  API->>DB: Insert ImportJob (QUEUED)
  API->>Redis: XADD catalog:imports
  API-->>UI: 202 Accepted {id}
  UI->>API: GET /api/v1/catalog/imports/{id}/events (SSE)
  Worker->>Redis: XREADGROUP + Acquire Lease
  Worker->>MinIO: Download source file
  Worker->>DB: Persist SupplierProduct batches (VALID / REVIEW / FAILED)
  Worker->>Redis: Publish SSE progress events
  UI->>API: POST /api/v1/catalog/imports/{id}/enrich
  Worker->>Worker: LangGraph extract + ground + match
  Worker->>DB: Create CanonicalProduct, SupplierOffer, EnrichmentRun, ReviewTask
```

---

## 4. Key Engineering Patterns
- **Standard Response Envelope:** JSON endpoints return `{"data": <payload>, "request_id": "<id>"}`. Error responses return `{"detail": "<message>"}` (HTTPException / Pydantic `422`) or `{"error": "<message>", "request_id": "<id>"}` (unhandled `500`, redacted to `"Internal server error"` when `ENV=production`).
- **Startup Guardrails & Concurrency:** FastAPI `lifespan` and `run_worker` enforce `validate_production_settings()`; `SupplierMappingProfile` version creation uses `SELECT ... FOR UPDATE` + partial unique index `uq_supplier_mapping_profiles_active`.
- **Optimistic Concurrency on Reviews:** `SupplierProduct.version` is incremented on every `decide` call; passing a stale `expected_version` returns `409 Conflict`.
- **Safe Cascade Delete on Imports:** `DELETE /api/v1/catalog/imports/{import_id}` deletes dependent `ReviewTask`, `EnrichmentRun`, `ProductMatch`, and `SupplierOffer` rows before removing `SupplierProduct` and `ImportJob`.
- **Frontend Consistency:** All `(app)` routes use `PageHeader` (`web/src/components/ui/page-header.tsx`), `Skeleton`, `EmptyState`, `rounded-lg border bg-card overflow-x-auto` table containers, RBAC-gated actions, and full RTK Query cache reset on logout.
