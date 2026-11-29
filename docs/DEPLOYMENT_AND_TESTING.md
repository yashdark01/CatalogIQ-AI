# Setup, Testing & Production Readiness — CatalogIQ AI

> See [DIAGRAMS.md](DIAGRAMS.md) for the [System Architecture](DIAGRAMS.md#1-system-architecture-diagram), [User Flow](DIAGRAMS.md#2-detailed-user-flow-diagram), [Sequence Diagram](DIAGRAMS.md#3-end-to-end-sequence-diagram-upload-live-sse-ai-enrichment-hitl--publish), and [Workflow Diagrams](DIAGRAMS.md#4-import-job-lifecycle--state-workflow).

## 1. Local Setup

### Prerequisites
- Docker >= 24 & Docker Compose v2
- Python 3.12+ & `uv` (for running host tests)
- Node.js 20+ (if developing `web/` outside Docker)

### Environment Variables (`.env`)
Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Key variables:
- `POSTGRES_PASSWORD`: Password for Postgres (`catalogue` user).
- `JWT_SECRET`: Signing secret for session JWTs (use >= 32 bytes in production: `python -c "import secrets; print(secrets.token_hex(32))"`).
- `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_ENDPOINT`, `S3_BUCKET`: MinIO/S3 object storage configuration.
- `SEED_ADMIN_EMAIL`, `SEED_ADMIN_PASSWORD`: Initial tenant admin credentials created by `make seed`.
- `AI_DEFAULT_PROVIDER`, `AI_DEFAULT_MODEL`: Defaults to `groq` and `openai/gpt-oss-120b`.
- `GROQ_API_KEY` (and optional `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`): Provider API keys for AI enrichment.

### Start & Seed

```bash
make up-d
make seed
```

Services:
- **Web UI:** `http://localhost:3000`
- **API Docs / Health:** `http://localhost:8000/health`
- **MinIO Console:** `http://localhost:9001`

---

## 2. Automated Testing

The API test suite runs against `catalogue_test` in Postgres alongside Redis and MinIO:

```bash
# Ensure containers are up
make up-d

# Run all 73 tests
cd "/Users/yash/CatalogIQ AI/api" && uv run pytest -v
```

### Test Coverage Breakdown
- `tests/test_api_crud_matrix.py`: 40 test cases covering all 32 endpoints, unauthenticated `401` checks, RBAC `403`, cross-tenant `404`, validation `422`, state-machine `409`, and cascade delete.
- `tests/test_api.py`: Auth, tenant isolation, operator supplier membership, upload idempotency, and MinIO storage.
- `tests/test_worker.py`: Worker CSV ingestion, retries, and job CRUD.
- `tests/test_multisupplier_catalog.py`: Multi-supplier `/inspect`, `/confirm`, `SKIPPED` rows, and `/catalog-items`.
- `tests/test_parser.py` & `tests/test_validation.py`: CSV/XLSX/JSON parsing, mapping aliases, and deterministic validation.
- `tests/test_ai_providers.py`, `tests/test_graph.py`, `tests/test_enrich_flow.py`: Provider selection, LangGraph grounding, and enrichment flow.
- `tests/test_matching.py`, `tests/test_hitl_review.py`, `tests/test_publishing.py`: Exact barcode matching, variant conflict detection, HITL optimistic concurrency, and channel publishing.

---

## 3. Production Readiness Checklist

Before deploying to a live production environment, complete the following hardening steps:

1. **HTTPS & Cookie Security:** Set `secure=True` on `catalogue_session` in `api/app/api/routes/auth.py` behind TLS termination.
2. **Secrets Rotation:** Replace all dev defaults (`JWT_SECRET` >= 32 bytes, Postgres, MinIO, seed passwords).
3. **Live Channel Adapters:** Replace `amazon_sandbox`, `shopify_sandbox`, and `flipkart_sandbox` in `api/app/services/channels.py` with authenticated production API clients.
4. **Database Migrations:** Enforce Alembic migrations (`make migrate`) for all schema changes rather than `Base.metadata.create_all`.
5. **Rate Limiting & Observability:** Add rate limiting on login/upload endpoints, automated Postgres/MinIO backups, worker dead-letter alerting, and centralized log/metric collection.
