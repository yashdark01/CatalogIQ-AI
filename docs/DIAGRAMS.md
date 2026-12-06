# System, User Flow, Sequence & Workflow Diagrams — CatalogIQ AI

## 1. System Architecture Diagram

```mermaid
flowchart LR
  User["User Browser (:3000)"] -->|"HTTP / SSR / API Proxy"| Web["web (Next.js 15 + RTK Query)"]
  Web -->|"REST + SSE (/api/v1/*)"| API["api (FastAPI :8000)"]
  API -->|"Async SQLAlchemy"| PG["postgres (:5432)"]
  API -->|"PutObject / GetObject"| MinIO["minio S3 (:9000)"]
  API -->|"XADD Streams / PubSub"| Redis["redis (:6379)"]
  Redis -->|"XREADGROUP + Lease Lock"| Worker["worker (Python Async)"]
  Worker -->|"Batch Persist + Status"| PG
  Worker -->|"Download Source File"| MinIO
  Worker -->|"Publish SSE Events"| Redis
  Worker -->|"LangGraph Pipeline"| LLM["AI Providers (Groq / OpenAI / Anthropic / Gemini)"]
  Worker -->|"Channel Adapters"| Channels["Marketplace Sandboxes (Amazon / Shopify / Flipkart)"]
```

### Theory & Explanation: Why This 6-Service Architecture?
- **Decoupled Ingestion & AI Execution:** Supplier files (CSV/XLSX/JSON up to 20 MB) and LLM calls take seconds to minutes. Instead of blocking FastAPI HTTP threads, `api` stores the raw file in **MinIO S3**, persists metadata in **PostgreSQL**, and pushes a lightweight job ID onto **Redis Streams**.
- **Independent Scaling & Resilience:** `worker` consumes Redis Streams using consumer groups (`XREADGROUP`) and Redis lease locks so long-running parsing, LangGraph enrichment, and channel publishing can scale or restart without dropping jobs.
- **Multi-Tenant Security:** Every database query is scoped by `tenant_id`, and the Next.js `web` tier proxies `/api/v1/*` with `httpOnly` JWT cookies (`catalogue_session`).

---

## 2. Detailed User Flow Diagram

```mermaid
flowchart TD
  Start(["Open http://localhost:3000"]) --> Login["Sign In (/login)"]
  Login -->|"Valid Credentials (JWT Cookie)"| Dash["Operations Dashboard (/dashboard)"]
  Login -->|"Invalid Credentials (401)"| Login

  Dash --> FlowChoice{"Choose Ingestion Path"}

  FlowChoice -->|"Single Supplier"| SupPage["Suppliers (/suppliers)"]
  SupPage --> CreateSup["Create Supplier"]
  CreateSup --> MapPage["Column Mappings (/suppliers/id/mappings)"]
  MapPage -->|"Map Headers or Use Defaults"| NewImp["New Import (/imports/new)"]
  NewImp -->|"Upload CSV / XLSX / JSON"| ImpDetail["Import Job Detail (/imports/id)"]

  FlowChoice -->|"Multi-Supplier File"| CatPage["Multi-Supplier Catalog (/catalog)"]
  CatPage -->|"Inspect File"| MissingCheck{"Unknown Suppliers Found?"}
  MissingCheck -->|"No"| ImpDetail
  MissingCheck -->|"Yes (AWAITING_APPROVAL)"| Decisions["Choose CREATE or SKIP per Supplier"]
  Decisions -->|"Confirm & Start Import"| ImpDetail

  ImpDetail -->|"Watch Live SSE Progress"| ImpDone{"Ingestion Finished?"}
  ImpDone -->|"FAILED / CANCELLED"| Retry["Click Retry"] --> ImpDetail
  ImpDone -->|"COMPLETED / PARTIALLY_COMPLETED"| EnrichBtn["Select AI Provider & Model -> Enrich & Match"]

  EnrichBtn -->|"AI + Matching Complete"| ReviewCheck{"Flagged for HITL Review?"}
  ReviewCheck -->|"Yes (NEEDS_REVIEW)"| RevPage["Human Review Queue (/reviews)"]
  RevPage -->|"Inspect Visual or JSON Tab"| RevAction{"Reviewer Decision"}
  RevAction -->|"Approve / Edit & Approve"| ProdPage["Canonical Products (/products)"]
  RevAction -->|"Merge into Existing"| ProdPage
  RevAction -->|"Reject"| RevDone(["Marked REJECTED + Audit Logged"])

  ReviewCheck -->|"No (READY_FOR_APPROVAL)"| ProdPage
  ProdPage -->|"Inspect Offers & Attributes"| ApproveBtn["Approve Product"]
  ApproveBtn -->|"Status = APPROVED"| PubBtn["Select Channel & Publish"]
  PubBtn --> ListPage["Marketplace Listings (/listings)"]
  ListPage -->|"Reconcile Remote Status"| End(["Published & Active"])
```

### Theory & Explanation: User Journey & Accuracy Design
- **Two Ingestion Paths:** Single-supplier uploads (`/imports/new`) let operators configure supplier-specific **Column Mappings** first so messy headers (`Product Code`, `Item Name`, `EAN`) normalize cleanly before validation. Multi-supplier files (`/catalog`) automatically inspect `supplier_code` and pause in `AWAITING_APPROVAL` so managers can `CREATE` or `SKIP` unknown suppliers in one step.
- **Why Mapping Helps AI Accuracy:** Deterministic mapping guarantees that `supplier_sku`, `title`, `price`, `currency`, `brand`, and `barcode` are validated and matched without LLM guesswork, while any unmapped extra columns are preserved in `attributes` JSONB so the AI model still sees all rich product specs.
- **Human-in-the-Loop Gate:** Products never go straight from raw CSV to a live marketplace. They pass through deterministic validation, AI enrichment, and either automatic readiness (`READY_FOR_APPROVAL`) or human review (`/reviews`), and finally require explicit approval (`APPROVED`) before publishing.

---

## 3. End-to-End Sequence Diagram (Upload, Live SSE, AI Enrichment, HITL & Publish)

```mermaid
sequenceDiagram
  actor Operator as Operator / Manager
  participant UI as Next.js Web UI
  participant API as FastAPI API
  participant S3 as MinIO S3
  participant Redis as Redis Streams & PubSub
  participant Worker as Async Worker
  participant DB as PostgreSQL
  participant LLM as LangGraph + LLM

  Operator->>UI: Upload CSV/XLSX/JSON
  UI->>API: POST /api/v1/catalog/imports (Idempotency-Key)
  API->>S3: PutObject raw file
  API->>DB: Insert ImportJob (QUEUED)
  API->>Redis: XADD catalog:imports
  API-->>UI: 202 Accepted (import_id)

  UI->>API: GET /api/v1/catalog/imports/{id}/events (SSE)
  Worker->>Redis: XREADGROUP + Acquire Lease
  Worker->>S3: Download source file
  Worker->>Worker: Parse batches & apply mapping/aliases
  Worker->>DB: Persist SupplierProduct (VALID / REVIEW / FAILED)
  Worker->>Redis: Publish progress events -> SSE stream
  Worker->>DB: Update ImportJob (COMPLETED / PARTIALLY_COMPLETED)

  Operator->>UI: Click Enrich & Match (Groq default)
  UI->>API: POST /api/v1/catalog/imports/{id}/enrich
  API->>Redis: XADD catalog:enrich
  API-->>UI: 202 Accepted
  Worker->>LLM: Run extract_and_classify + grounding check
  LLM-->>Worker: Structured attributes, brand, model, quality score
  Worker->>DB: Match barcode / fuzzy check -> CanonicalProduct, SupplierOffer, ReviewTask

  Operator->>UI: Open /reviews & submit EDIT_APPROVE (expected_version)
  UI->>API: POST /api/v1/catalog/reviews/{id}/decide
  API->>DB: Verify version (409 if stale), update product, write AuditEvent
  API-->>UI: 200 OK

  Operator->>UI: Approve & Publish to amazon_sandbox
  UI->>API: POST /api/v1/catalog/products/{id}/approve
  UI->>API: POST /api/v1/catalog/products/{id}/publish
  API->>Redis: XADD catalog:publish
  Worker->>DB: Execute sandbox adapter -> ChannelListing (PUBLISHED)
  Operator->>UI: Click Reconcile
  UI->>API: POST /api/v1/catalog/listings/{id}/reconcile
  API-->>UI: 200 OK (remote_status: ACTIVE)
```

### Theory & Explanation: Reliability & Concurrency Mechanisms
- **Idempotent Uploads (`Idempotency-Key` + SHA-256):** Network retries never create duplicate import jobs. Re-sending the same key with the same file checksum replays the existing job (`202`); reusing the key with a different file returns `409 Conflict`.
- **Live SSE Telemetry (`EventSource`):** Rather than polling the database every second, the worker publishes step transitions (`ACQUIRING_LEASE`, `DOWNLOADING_FILE`, `PARSING_BATCH`, `PERSISTING_BATCH`) to Redis Pub/Sub, which FastAPI streams to the browser in real time.
- **Optimistic Concurrency (`expected_version`):** If two reviewers open the same review task simultaneously, the second submission fails cleanly with `409 Conflict` instead of silently overwriting the first reviewer's edits.

---

## 4. Import Job Lifecycle & State Workflow

```mermaid
stateDiagram-v2
  [*] --> AWAITING_APPROVAL: Multi-supplier inspect finds unknown codes
  [*] --> QUEUED: Direct upload or all suppliers matched
  AWAITING_APPROVAL --> QUEUED: POST /confirm (CREATE / SKIP)
  AWAITING_APPROVAL --> CANCELLED: POST /cancel
  QUEUED --> PROCESSING: Worker acquires Redis lease
  QUEUED --> CANCELLED: POST /cancel
  PROCESSING --> COMPLETED: All rows valid or review
  PROCESSING --> PARTIALLY_COMPLETED: Mix of valid and failed rows
  PROCESSING --> FAILED: Unrecoverable parse or storage error
  PROCESSING --> CANCELLED: Cancel flag detected
  PARTIALLY_COMPLETED --> QUEUED: POST /retry
  FAILED --> QUEUED: POST /retry
  CANCELLED --> QUEUED: POST /retry
```

### Theory & Explanation: Explicit State Machine Guards
- **Preventing Duplicate Work:** Only terminal/recoverable states (`FAILED`, `PARTIALLY_COMPLETED`, `CANCELLED`) can be retried (`POST /retry`), and only active/pending states (`QUEUED`, `PROCESSING`, `AWAITING_APPROVAL`) can be cancelled (`POST /cancel`). Invalid transitions return `409 Conflict`.
- **Safe Deletion:** An import in `PROCESSING` cannot be deleted (`409`) while a worker holds its lease. Once stopped or completed, `DELETE` performs a safe cascade cleanup across `ReviewTask`, `EnrichmentRun`, `ProductMatch`, `SupplierOffer`, `SupplierProduct`, and `ImportJob`.

---

## 5. AI Enrichment, Grounding & Matching Workflow

```mermaid
flowchart TD
  Input["SupplierProduct Row (normalized_data + raw_data attributes)"] --> Load["Node 1: load_evidence (strict provenance map, 6000-char bound)"]
  Load --> Extract["Node 2: extract_and_classify (include_raw=True tokens, timeout + 3x backoff)"]
  Extract --> Ground["Node 3: validate_output (ground brand, model, category_path & attributes)"]
  Ground --> Score["Node 4: calculate_quality (completeness 0-100 & policy routing)"]
  Score --> SaveRun["Persist EnrichmentRun (COMPLETED or FAILED; never cache failures)"]

  SaveRun --> StageA{"Stage A: Exact Barcode?"}
  StageA -->|"Hit & No Variant Conflict"| LinkExisting["Link SupplierOffer to Existing CanonicalProduct"]
  StageA -->|"Hit + Variant Conflict"| FlagReview["Create/Update ReviewTask (decision = REVIEW)"]
  StageA -->|"Miss"| StageB["Stage B: Hybrid Retrieval (pg_trgm Lexical + fastembed/pgvector Semantic -> RRF)"]
  StageB --> StageC["Stage C: Multi-Signal Scorer + Variant Guard"]
  StageC -->|"Score >= 0.90 & No Conflict"| LinkExisting
  StageC -->|"Score 0.60..0.89 or Variant Conflict"| FlagReview
  StageC -->|"Score < 0.60"| CreateNew["Create CanonicalProduct (with 384-dim embedding) + SupplierOffer"]

  CreateNew --> ConfGate{"Score >= 70 & No Warnings/Claims?"}
  ConfGate -->|"Yes"| Ready["CanonicalProduct = READY_FOR_APPROVAL"]
  ConfGate -->|"No"| NeedsRev["CanonicalProduct = NEEDS_REVIEW + ReviewTask"]
  FlagReview --> NeedsRev
```

### Theory & Explanation: Grounded AI & 3-Stage Hybrid Entity Resolution
- **Grounded Extraction (Anti-Hallucination):** The 4-node LangGraph pipeline (`load_evidence -> extract_and_classify -> validate_output -> calculate_quality`) captures real token usage (`include_raw=True`), retries transient LLM errors without poisoning the `enrichment_runs` cache, and strips any brand, model, category, or attribute claim not supported by its cited source field.
- **3-Stage Hybrid Matching (`ALGORITHM_VERSION = "3.0"`):**
  - **Stage A:** Exact `barcode` (GTIN/EAN/UPC) lookup merges identical products across suppliers.
  - **Stage B (Lexical + Semantic RRF):** Retrieves top candidates from both PostgreSQL `pg_trgm`/ranked `ilike` and `fastembed` (`BAAI/bge-small-en-v1.5`, 384-dim) `pgvector` cosine similarity, fused via **Reciprocal Rank Fusion (RRF)**.
  - **Stage C (Scorer & Variant Guard):** Combines `brand`, `model`, `title`, `vector`, and `attributes` signals while blocking auto-merges whenever `size`, `colour`/`color`, `capacity`, `voltage`, or `pack_quantity` conflict.

