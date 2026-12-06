# Product Requirements Document (PRD) — CatalogIQ AI

## 1. Product Vision
**CatalogIQ AI** is a multi-tenant B2B Catalogue Intelligence Platform that transforms messy, inconsistent supplier product feeds (CSV, XLSX, JSON) into clean, enriched, deduplicated **Canonical Products** ready for marketplace publishing — with deterministic validation, grounded AI enrichment, human-in-the-loop (HITL) governance, and full auditability.

> For visual flows, see the [Detailed User Flow Diagram](DIAGRAMS.md#2-detailed-user-flow-diagram) and [AI Enrichment, Grounding & Matching Workflow](DIAGRAMS.md#5-ai-enrichment-grounding--matching-workflow) in [DIAGRAMS.md](DIAGRAMS.md).

---

## 2. Target Users & RBAC Roles
The platform enforces tenant isolation (`tenant_id`) and role-based access control via the `user_role` enum:

| Role | Scope & Permissions |
| :--- | :--- |
| `tenant_admin` | Full tenant access: create/manage suppliers, column mappings, imports, AI enrichment, HITL review decisions, product approval, and marketplace publishing. |
| `catalogue_manager` | Same operational permissions as `tenant_admin` across suppliers, imports, enrichment, HITL review, approval, and publishing. |
| `supplier_operator` | Scoped to assigned suppliers via `SupplierMembership`: can view assigned suppliers, upload/manage/enrich imports for assigned suppliers. Cannot create suppliers or publish products. |
| `reviewer` | Can view queues, assign HITL `ReviewTask` items, submit review decisions (`APPROVED`, `REJECTED`, `EDIT_APPROVE`, `MERGE`), and approve `CanonicalProduct` records. |
| `analyst` | Read-only access across dashboards, suppliers, imports, products, reviews, listings, and audit events. Blocked (`403`) from all mutations. |
| `integration_service` | Service role reserved for automated system integrations. |

---

## 3. Core Functional Requirements

### 3.1 Multi-Tenant Authentication & Session Management
- Email + password login (`POST /api/v1/auth/login`) using Argon2 password hashing and JWT stored in an `httpOnly` cookie (`catalogue_session`).
- Session inspection (`GET /api/v1/auth/me`) and logout (`POST /api/v1/auth/logout`).

### 3.2 Supplier Onboarding & Versioned Column Mapping
- Create and list tenant suppliers (`/suppliers`).
- Versioned column mapping profiles (`/suppliers/{id}/mappings`) allowing operators to map supplier-specific CSV/XLSX/JSON headers to canonical fields:
  - **Required:** `supplier_sku`, `title` (auto-aliases: `product_title`, `item_name`, `name`)
  - **Optional:** `price`, `currency` (defaults to `USD`), `brand`, `barcode` (auto-aliases: `gtin`, `ean`, `upc`), `description` (auto-aliases: `product_description`, `desc`)
- Unmapped extra columns are automatically preserved in `attributes` JSONB for AI enrichment.
- Saving a new mapping version deactivates prior versions (`is_active=false`) while keeping full version history.

### 3.3 Single-Supplier & Multi-Supplier File Ingestion
- **Direct Supplier Upload** (`/imports/new`, `POST /api/v1/catalog/imports`):
  - Supports `.csv`, `.xlsx`, `.json` up to `MAX_UPLOAD_BYTES` (default 20 MB).
  - Supports `Idempotency-Key` header: same key + same SHA-256 checksum replays the existing job; same key + different checksum returns `409 Conflict`.
- **Multi-Supplier Catalog Inspection** (`/catalog`, `POST /api/v1/catalog/inspect` -> `POST /api/v1/catalog/imports/{id}/confirm`):
  - Detects `supplier_code` / `supplier_name` across mixed-supplier files, pauses in `AWAITING_APPROVAL` if unknown suppliers are found, and lets managers choose `CREATE` or `SKIP` per missing supplier before enqueuing ingestion.
- **Job Lifecycle & Live Telemetry** (`/imports/[id]`):
  - Real-time SSE progress stream (`GET /api/v1/catalog/imports/{id}/events`) showing step transitions (`QUEUED` -> `ACQUIRING_LEASE` -> `DOWNLOADING_FILE` -> `PARSING_BATCH` -> `PERSISTING_BATCH` -> `COMPLETED` / `PARTIALLY_COMPLETED`).
  - Rename (`PATCH`), Cancel (`POST /cancel`), Retry (`POST /retry`), and Cascade Delete (`DELETE` cleaning dependent `ReviewTask`, `EnrichmentRun`, `ProductMatch`, `SupplierOffer`, `SupplierProduct`, and `ImportJob`).

### 3.4 Multi-Provider AI Enrichment & Grounding
- Configurable AI provider & model selection (`GET /api/v1/ai/models`), defaulting to **Groq** (`openai/gpt-oss-120b`), with support for OpenAI, Anthropic, and Google Gemini via `.env` API keys.
- LangGraph enrichment pipeline (`POST /api/v1/catalog/imports/{id}/enrich`) extracts structured attributes, category path, model number, brand, and SEO copy, while stripping unsupported/ungrounded AI claims and computing a quality score.

### 3.5 Deterministic & Fuzzy Product Matching
- **Exact Barcode Match:** Automatically links `SupplierProduct` offers sharing the same GTIN/EAN/UPC to an existing `CanonicalProduct`.
- **Fuzzy / Variant Conflict Detection:** Prevents unsafe auto-merges when variant attributes conflict, routing ambiguous matches to the HITL Review Queue (`decision="REVIEW"`).

### 3.6 Human-in-the-Loop (HITL) Review Queue & Audit Trail
- Reviewers compare source data vs. AI-proposed values in **Visual** or **JSON** tabs (`/reviews`).
- Supports `assign` and `decide` (`APPROVED`, `REJECTED`, `EDIT_APPROVE` with field overrides, `MERGE` into `target_canonical_id`).
- Enforces **optimistic concurrency** via `expected_version` (`409 Conflict` if stale).
- Every review, approval, and merge writes an immutable `AuditEvent` (`GET /api/v1/catalog/audit`).

### 3.7 Canonical Product Approval & Marketplace Publishing
- Browse canonical products, inspect linked multi-supplier offers and extracted attributes (`/products`).
- Approve products (`POST /api/v1/catalog/products/{id}/approve`) before publishing (`409` if not `APPROVED`).
- Queue publishing (`POST /api/v1/catalog/products/{id}/publish`) to sandbox marketplace adapters (`amazon_sandbox`, `shopify_sandbox`, `flipkart_sandbox`) and reconcile remote listing status (`/listings`, `POST /api/v1/catalog/listings/{id}/reconcile`).

---

## 4. Non-Functional Requirements
- **Multi-Tenancy:** Every query and mutation filters by `tenant_id`. Cross-tenant resource lookups return `404`.
- **Idempotency & Concurrency:** Worker uses Redis lease locks (`acquire_lease`) and idempotent batch persistence; review decisions use optimistic version checks.
- **UI/UX Consistency:** Shared `PageHeader`, `Skeleton` loaders, `EmptyState` placeholders, responsive `overflow-x-auto` tables, and persistent light/dark theme.
- **Testability:** Full automated `pytest` coverage (138 backend tests) against Postgres, Redis, and MinIO, plus Vitest frontend unit tests (11 cases) and Playwright E2E workflows.

---

## 5. Current Status vs. Production Roadmap
- **Platform Implemented & Hardened:** REST API endpoints, worker pipelines with monotonic fencing & outbox/event deduplication, atomic model-aware AI budgets, SSRF DNS-pinned scheduled feeds, and 9 frontend routes are implemented and verified.
- **Production Hardening Roadmap:**
  1. Set `secure=True` on session cookies behind HTTPS and enforce a 32+ byte `JWT_SECRET`.
  2. Replace sandbox channel adapters with live Amazon SP-API / Shopify / Flipkart OAuth integrations.
  3. Add rate limiting on login/upload endpoints, Alembic migration discipline, automated backups, and centralized observability.
