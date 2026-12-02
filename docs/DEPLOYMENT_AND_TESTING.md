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

# Run all 101 core tests (use localhost in .env for DATABASE_URL, REDIS_URL, S3_ENDPOINT when running on host)
cd api && uv run pytest -v --ignore=tests/test_ai_eval.py

# Run 3-level AI evaluation (Node, Workflow, Application)
cd api && uv run python -m app.scripts.eval_ai --mode offline

# Run 5,000-row chunked import benchmark
cd api && uv run python -m app.scripts.benchmark_import
```

### Test Coverage Breakdown (100+ Tests)
- `tests/test_api_crud_matrix.py`: 40 test cases covering all endpoints, unauthenticated `401` checks, RBAC `403`, cross-tenant `404`, validation `422`, state-machine `409`, and cascade delete.
- `tests/test_hardening_review_fixes.py`: Mapping approval invalid-field blocking, AI category evidence validation, mapping reject authorization, startup `validate_production_settings()`, ranked >100 candidate retrieval, concurrent mapping profile versioning, streaming `spool_upload_file`, and full failed-rows CSV export.
- `tests/test_ai_hardening_and_hybrid_matching.py`: `include_raw=True` token accounting, LLM failure cache isolation, strict `attributes` provenance, 384-dim embeddings & hybrid scorer, `/metrics/prometheus`, and production 500 error redaction.
- `tests/test_phase1_security_correctness.py`: Fuzzy matching thresholds, AI evidence value grounding, and `supplier_operator` membership scoping.
- `tests/test_worker_concurrency.py`: Concurrent `Idempotency-Key` race handling, renewable Redis leases, and stale `PROCESSING` recovery.
- `tests/test_intelligent_mapping.py`: Header normalisation/collisions, GTIN leading-zero profiling, ambiguity & type validation, LLM timeout fallback, schema drift, and mapping API lifecycle.
- `tests/test_ai_eval.py`: 3-level AI evaluation (Workflow Node Level, Workflow Level, and Application Level end-to-end dedup & HITL routing).
- `tests/test_phase5_production.py`: Production secret/cookie guards (`ENV=production`), `/metrics` & `X-Request-Id` observability, and marketplace listing validation.
- `tests/test_api.py`, `tests/test_worker.py`, `tests/test_multisupplier_catalog.py`, `tests/test_parser.py`, `tests/test_validation.py`, `tests/test_ai_providers.py`, `tests/test_graph.py`, `tests/test_enrich_flow.py`, `tests/test_matching.py`, `tests/test_hitl_review.py`, `tests/test_publishing.py`.

### CI/CD Pipeline
GitHub Actions ([.github/workflows/main.yml](../.github/workflows/main.yml)) runs on pushes and PRs to `main`:
- `api-test`: `pgvector/pgvector:pg16` + Redis 7 services, MinIO container, `compileall`, `uv run pytest -v --ignore=tests/test_ai_eval.py` (LLM evals are excluded from CI and run locally), and `benchmark_import`.
- `web-check`: `npm install`, `npx tsc --noEmit`, `npm run lint` (configured via `web/.eslintrc.json`), and `npm run build`.
- `docker-build`: `cp .env.example .env` + `docker compose build`.

---

## 3. Production Readiness Checklist

Before deploying to a live production environment, complete the following hardening steps:

1. **HTTPS & Cookie Security:** Set `ENV=production` and `COOKIE_SECURE=true` behind TLS termination (enforced automatically at startup via `validate_production_settings()` in `main.py` and `worker.py`).
2. **Secrets Rotation:** Replace all dev defaults (`JWT_SECRET` >= 32 bytes, Postgres, MinIO, seed passwords).
3. **Live Channel Adapters:** Replace `amazon_sandbox`, `shopify_sandbox`, and `flipkart_sandbox` in `api/app/services/channels.py` with authenticated production API clients.
4. **Database Migrations:** Enforce Alembic migrations (`make migrate`, up to `0010_hybrid_matching.py`) for all schema changes rather than `Base.metadata.create_all`.
5. **Rate Limiting & Observability:** Add rate limiting on login/upload endpoints, automated Postgres/MinIO backups, Prometheus scraping on `/metrics/prometheus`, worker dead-letter alerting (`dlq_depths` on `/metrics`), and centralized log/metric collection.
