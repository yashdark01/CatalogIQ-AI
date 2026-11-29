# Technical Architecture — CatalogIQ AI

## 1. System Topology
CatalogIQ AI runs as a 6-container Docker Compose stack. See [DIAGRAMS.md](DIAGRAMS.md) for the full visual diagrams:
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
| `api/app/main.py` | FastAPI app factory, structured request/response logging middleware, `/health`, router mounts (`/api/v1/auth`, `/api/v1/catalog`, `/api/v1/ai`). |
| `api/app/models/__init__.py` | SQLAlchemy 2.0 async models (`Tenant`, `User`, `Supplier`, `SupplierMembership`, `SupplierMappingProfile`, `ImportJob`, `SupplierProduct`, `CanonicalProduct`, `SupplierOffer`, `ProductMatch`, `EnrichmentRun`, `ReviewTask`, `ChannelListing`, `AuditEvent`). |
| `api/app/api/deps.py` | Cookie JWT authentication (`get_current_user`), role checks (`IMPORT_ALLOWED_ROLES`), and supplier membership enforcement (`require_supplier_access`). |
| `api/app/api/routes/auth.py` | Login, logout, and `/me` endpoints. |
| `api/app/api/routes/ai.py` | Supported AI provider/model discovery (`GET /api/v1/ai/models`). |
| `api/app/api/routes/catalog.py` | Catalogue, supplier, mapping, import, inspect, product, review, audit, listing, and dashboard endpoints. |
| `api/app/api/routes/mappings.py` | Intelligent Schema Mapping Engine endpoints (`/mappings/suggest`, `/approve`, `/reject`, schema drift validation). |
| `api/app/services/mapping/` | 5-stage schema mapping engine (`canonical_schema`, `header_normalizer`, `alias_matcher`, `profiler`, `semantic_matcher`, `llm_mapper`, `validator`, `engine`). |
| `web/src/components/ui/import-stepper.tsx` | 6-step horizontal import & mapping wizard (`Upload -> Preprocessing -> AutoMapping -> Cleanup -> Review -> Submit`). |
| `api/app/worker.py` | Background worker listening on Redis Streams for ingestion, enrichment, and channel publishing, emitting SSE progress events. |
| `api/app/services/parser.py` | Streaming/batch parser for CSV (with BOM & duplicate header checks), XLSX, and JSON/NDJSON. |
| `api/app/services/validation.py` | Canonical field mapping (`KNOWN_CANONICAL_FIELDS`, `FALLBACK_ALIASES`), deterministic row validation (`VALID`, `REVIEW`, `FAILED`), and `attributes` preservation. |
| `api/app/ai/providers.py` | Multi-provider LLM factory (`groq` default `openai/gpt-oss-120b`, `openai`, `anthropic`, `google`). |
| `api/app/ai/graph.py` | LangGraph enrichment & grounding pipeline (`extract_and_classify` + claim verification). |
| `api/app/services/enrichment_service.py` | Orchestrates enrichment runs, product matching, `CanonicalProduct` / `SupplierOffer` creation, and `ReviewTask` generation. |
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
- **Standard Response Envelope:** JSON endpoints return `{"data": <payload>, "request_id": "<id>"}`. Error responses return `{"detail": "<message>"}` (HTTPException / Pydantic `422`) or `{"error": "<message>", "request_id": "<id>"}` (unhandled `500`).
- **Optimistic Concurrency on Reviews:** `SupplierProduct.version` is incremented on every `decide` call; passing a stale `expected_version` returns `409 Conflict`.
- **Safe Cascade Delete on Imports:** `DELETE /api/v1/catalog/imports/{import_id}` deletes dependent `ReviewTask`, `EnrichmentRun`, `ProductMatch`, and `SupplierOffer` rows before removing `SupplierProduct` and `ImportJob`.
- **Frontend Consistency:** All `(app)` routes use `PageHeader` (`web/src/components/ui/page-header.tsx`), `Skeleton`, `EmptyState`, and `rounded-lg border bg-card overflow-x-auto` table containers.
