# CatalogIQ AI — Catalogue Intelligence Platform

An end-to-end multi-tenant B2B catalogue ingestion, AI enrichment, entity matching, human-in-the-loop (HITL) review, and marketplace publishing platform.

---

## Key Capabilities

- **Single & Multi-Supplier Ingestion (`/catalog`, `/imports/new`):** Stream `.csv`, `.xlsx`, and `.json` files (up to 20 MB via `SpooledTemporaryFile`) through the **6-Step Horizontal Import & Mapping Wizard** (`Upload -> Preprocessing -> AutoMapping -> Cleanup -> Review -> Submit`), including multi-supplier detection with bulk `Create All` / `Skip All` and per-supplier `Create` / `Skip` decisions on `/catalog`.
- **Intelligent Schema Mapping Engine (`/suppliers/[id]/mappings`, `/api/v1/mappings/*`):** Bounded file profiling, header normalisation & collision detection, curated aliases (`product_name -> title`), semantic ranking, timeout-safe LLM fallback, schema drift detection, concurrency-safe versioned supplier profiles, and strict approval validation (blocks invalid/incompatible mappings).
- **Real-Time Worker & SSE Progress (`/imports/[id]`):** Isolated concurrent Redis Streams consumer loops (`catalog:imports`, `catalog:enrich`, `catalog:publish`) with Redis lease locking, retry backoff, dead-letter queues (`dlq`), live Server-Sent Events (SSE), cancel, retry, rename, cascade delete, and full failed-row CSV export.
- **Grounded Multi-Provider AI Enrichment:** 4-node LangGraph pipeline (`load_evidence -> extract_and_classify -> validate_output -> calculate_quality`) with `include_raw=True` token accounting, `asyncio.wait_for` timeouts + retries, category evidence validation, and failure-safe caching supporting **Groq** (`openai/gpt-oss-120b` default), **OpenAI**, **Anthropic**, and **Google Gemini**.
- **3-Stage Hybrid Entity Matching (`ALGORITHM_VERSION = "3.0"`):** Exact barcode (`gtin`/`ean`/`upc`) matching + PostgreSQL `pg_trgm` lexical + local ONNX `fastembed` (`BAAI/bge-small-en-v1.5`, 384-dim) `pgvector` HNSW semantic retrieval fused via **Reciprocal Rank Fusion (RRF)**, with unit-normalized attribute checks and variant-conflict protection routing ambiguous matches to HITL review.
- **Human-in-the-Loop (HITL) Review Queue (`/reviews`):** Visual side-by-side comparison and JSON inspector, `APPROVED` / `REJECTED` / `EDIT_APPROVE` / `MERGE` actions, optimistic concurrency (`expected_version`), and immutable `AuditEvent` history.
- **Approval & Marketplace Publishing (`/products`, `/listings`):** Approve canonical products, queue publishing to sandbox channels (`amazon_sandbox`, `shopify_sandbox`, `flipkart_sandbox`), and reconcile remote listing status.

---

## Documentation Index

| Document | Description |
| :--- | :--- |
| [Product Requirements Document (PRD)](docs/PRD.md) | Product vision, RBAC roles, functional & non-functional requirements, production roadmap |
| [Technical Architecture](docs/ARCHITECTURE.md) | 7-service dev / 8-service prod topology, repository layout, data flow, and engineering patterns |
| [Intelligent Schema Mapping Engine](docs/INTELLIGENT_SCHEMA_MAPPING_DESIGN.md) | Hybrid rules + semantic + LLM schema mapping & 6-step wizard specification |
| [System, User Flow, Sequence & Workflow Diagrams](docs/DIAGRAMS.md) | Mermaid diagrams with detailed theory & explanations |
| [API Reference](docs/API_REFERENCE.md) | Complete specification of endpoints, keyset pagination, admin outbox/DLQ, payloads, and error codes |
| [Setup, Testing & Production Readiness](docs/DEPLOYMENT_AND_TESTING.md) | Testing breakdown (138 pytest cases, 11 Vitest unit tests, Playwright E2E), operational runbooks, and production hardening checklist |

---

## Architecture & Services

| Service | Stack / Image | Host Port | Purpose |
| :--- | :--- | :--- | :--- |
| `migrate` | Same `api` image (one-shot init) | — | Runs `alembic upgrade head` before `api` and `worker` start |
| `web` | Next.js 15, TypeScript, Tailwind CSS, shadcn/ui, RTK Query | `3000` | Web UI & `/api/*` proxy to `api` |
| `api` | FastAPI (Python 3.12, `uv`, SQLAlchemy 2 async) | `8000` | REST API, SSE streams, `/health`, `/metrics`, `/metrics/prometheus` |
| `worker` | Python async worker (`app.worker`) | — | Isolated Redis Streams consumers (ingestion, AI, publish + DLQs) |
| `postgres` | `pgvector/pgvector:pg16` | `5432` | Primary DB (`catalogue`, `pg_trgm` + `pgvector` 384-dim HNSW) & test DB (`catalogue_test`) |
| `redis` | `redis:7-alpine` | `6379` | Streams, lease locks, cancel flags, SSE pub/sub |
| `minio` | `pgsty/minio:latest` | `9000` / `9001` | S3-compatible storage for uploaded files (console on `9001`) |

---

## Prerequisites

- **Docker >= 24** and **Docker Compose v2**
- **For local dev / running host tests:**
  - **Python >= 3.12** and **[uv](https://github.com/astral-sh/uv)**
  - **Node.js >= 20** and **npm** (only needed if running `web/` outside Docker)

---

## Comprehensive Project Setup & Run (Docker — Recommended)

### 1. Configure Environment Variables

Copy `.env.example` to `.env` in the repository root:

```bash
cp .env.example .env
```

Review and update `.env` as needed:

| Variable | Default (`.env.example`) | Notes |
| :--- | :--- | :--- |
| `POSTGRES_PASSWORD` | `catalogue` | Postgres password for user `catalogue` |
| `DATABASE_URL` | `postgresql+asyncpg://catalogue:catalogue@postgres:5432/catalogue` | Use `@postgres:5432` in Docker Compose, or `@localhost:5432` on host |
| `REDIS_URL` | `redis://redis:6379/0` | Use `redis://redis:6379/0` in Docker Compose, or `redis://localhost:6379/0` on host |
| `JWT_SECRET` | `change_me_before_production` | Generate a 32+ byte secret: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `S3_ACCESS_KEY` / `S3_SECRET_KEY` | `minioadmin` / `minioadmin` | MinIO S3 credentials |
| `S3_ENDPOINT` / `S3_BUCKET` | `http://minio:9000` / `catalogue` | Use `http://minio:9000` in Docker Compose, or `http://localhost:9000` on host |
| `API_INTERNAL_URL` | `http://api:8000` | Internal API URL used by Next.js server-side proxy |
| `SEED_ADMIN_EMAIL` | `admin@example.com` | Initial admin login email created by `make seed` |
| `SEED_ADMIN_PASSWORD` | `changeme123` | Initial admin login password created by `make seed` |
| `MAX_UPLOAD_BYTES` | `20000000` | Max upload file size (20 MB) |
| `AI_DEFAULT_PROVIDER` | `groq` | Default AI provider (`groq`, `openai`, `anthropic`, `google`) |
| `AI_DEFAULT_MODEL` | `openai/gpt-oss-120b` | Default AI model |
| `AI_TIMEOUT_SECONDS` | `300` | Timeout in seconds for AI/LLM requests |
| `GROQ_API_KEY` | *(empty)* | Required for Groq AI enrichment |
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GOOGLE_API_KEY` | *(empty)* | Optional keys if switching AI providers in the UI |

### 2. Build & Start All Stack Services (7 Dev / 8 Prod with Caddy)

```bash
make up-d
# or: docker compose up --build -d
```

Verify that all containers are running and healthy:

```bash
make ps
curl http://localhost:8000/health
# Expected: {"data":{"postgres":"ok","redis":"ok","minio":"ok"},"request_id":""}
```

### 3. Seed the Demo Tenant & Admin User

```bash
make seed
```

This creates the initial tenant, admin user (`SEED_ADMIN_EMAIL` / `SEED_ADMIN_PASSWORD`), and a starter supplier.

### 4. Open the Application

- **Web UI:** `http://localhost:3000`
- **API Health:** `http://localhost:8000/health`
- **MinIO Console:** `http://localhost:9001`

Sign in at `http://localhost:3000/login` using `SEED_ADMIN_EMAIL` and `SEED_ADMIN_PASSWORD`.

---

## Local Development Mode (Running Services Outside Docker)

If you want hot-reload on the API, Worker, or Frontend while keeping Postgres, Redis, and MinIO in Docker, update `DATABASE_URL` (`@localhost:5432`), `REDIS_URL` (`redis://localhost:6379/0`), and `S3_ENDPOINT` (`http://localhost:9000`) in `.env`, then run:

```bash
# 1. Start infrastructure containers only
docker compose up -d postgres redis minio

# 2. Terminal 1 — FastAPI (from api/)
cd api
uv sync
uv run uvicorn app.main:app --reload --port 8000

# 3. Terminal 2 — Background Worker (from api/)
cd api
uv run python -m app.worker

# 4. Terminal 3 — Next.js Frontend (from web/)
cd web
npm install
npm run dev
```

---

## Quick End-to-End Demo Walkthrough

1. **Sign In:** Open `http://localhost:3000/login` and log in with your seeded admin account.
2. **Ingest Data:**
   - **Multi-Supplier:** Go to `/catalog`, drop a multi-supplier CSV/XLSX/JSON, choose `Create All` / `Skip All` or per-supplier `Create` / `Skip` in Step 2, and complete AutoMapping, Cleanup, Review, and Submit.
   - **Single-Supplier:** Go to `/suppliers`, create a supplier, optionally configure `/suppliers/[id]/mappings`, and upload via `/imports/new`.
3. **Monitor & Enrich:** Watch live ingestion progress on `/imports/[id]`, then select an AI model (default `groq` / `openai/gpt-oss-120b`) and click **Enrich & Match**.
4. **Human Review (HITL):** Open `/reviews` to inspect Visual vs. JSON diffs, edit attributes, merge variants, or approve/reject items.
5. **Approve & Publish:** Open `/products` to approve `CanonicalProduct` records and publish them to `amazon_sandbox`, `shopify_sandbox`, or `flipkart_sandbox`, then reconcile status on `/listings`.

---

## Running Tests

Ensure `postgres`, `redis`, and `minio` are running (`make up-d`) and `.env` points `DATABASE_URL`, `REDIS_URL`, and `S3_ENDPOINT` at `localhost` when running on the host, then run the `pytest` suite (138 collected cases including offline AI evaluations):

```bash
make test
# or: cd api && uv run pytest -v
```

---

## Make Targets

| Target | Command / Description |
| :--- | :--- |
| `make up` | `docker compose up --build` (foreground) |
| `make up-d` | `docker compose up --build -d` (detached) |
| `make down` | `docker compose down` |
| `make restart` | `docker compose up -d` |
| `make ps` | `docker compose ps` |
| `make seed` | Seed demo tenant, admin user, and supplier |
| `make test` | Run `cd api && uv run pytest -v` (138 collected tests including `test_ai_eval.py`) |
| `make logs` | Tail all container logs |
| `make logs-worker` | Tail worker logs |
| `make shell-api` / `shell-worker` / `shell-web` | Open an interactive shell in the container |
| `make migrate` | Apply Alembic migrations inside `api` |

---

## Troubleshooting

- **AI Enrichment fails with API key error:** Set `GROQ_API_KEY` (or `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GOOGLE_API_KEY`) in `.env` and restart `api` and `worker` (`docker compose up -d api worker`).
- **Tests fail with `PermissionError` or connection refused:** Make sure `postgres`, `redis`, and `minio` are running (`make up-d`) so `catalogue_test` on `localhost:5432` is reachable.
- **Full clean reset (wipes local DB & MinIO volumes):**
  ```bash
  docker compose down -v
  make up-d
  make seed
  ```
