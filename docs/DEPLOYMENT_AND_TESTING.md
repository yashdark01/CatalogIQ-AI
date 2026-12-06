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

# Run all 138 collected tests including offline AI evaluations (use localhost in .env for DATABASE_URL, REDIS_URL, S3_ENDPOINT when running on host)
cd api && uv run pytest -v

# Run frontend unit checks and build
cd web && npx tsc --noEmit && npm run lint && npx vitest run && npm run build

# Run 3-level AI evaluation (Node, Workflow, Application)
cd api && uv run python -m app.scripts.eval_ai --mode offline

# Run 5,000-row chunked import benchmark
cd api && uv run python -m app.scripts.benchmark_import
```

### Test Coverage Breakdown (138 Collected Pytest Cases + 11 Vitest Cases + Playwright E2E)
- `tests/test_review_hardening_p1_p2.py`: Worker `LeaseBusyError` deferral & max-defer PEL retention, stale `ENRICHING`/`PUBLISHING` recovery + `ProcessedEvent` deduplication, CGNAT/IPv6-mapped/userinfo/port SSRF & production fail-closed DNS + two-phase lock-free feed sync, model-aware atomic `TenantBudgetUsage` reservation & reconciliation, admin outbox list/replay & keyset pagination & atomic Lua `429` login rate limiting, parser bomb bounds, and prompt-injection resistance.
- `tests/test_remaining_features.py`: Remaining composite tenant FKs, mapping preview & rollback activation, offer lifecycle update, product family assignment, bulk row rerun, SSRF-safe scheduled feed sync, single-use password reset tokens, and OpenAPI schema determinism.
- `tests/test_phase5_platform_enhancements.py`: Admin user/membership management, tenant-scoped DLQ replay, catalog search & taxonomy endpoint, retention purge worker, and preferred/landed-cost offer selection.
- `tests/test_phase0_rbac_isolation.py`: Supplier-operator isolation across tenant-wide routes, RBAC matrix, custom `COOKIE_NAME`, JTI revocation, `/livez`/`/metrics` protection, and log redaction.
- `tests/test_phase1_outbox_pel_publish.py`: Transactional outbox durability across Redis outage/recovery, retry-before-`XACK` ordering, `XAUTOCLAIM` PEL recovery, deterministic offer selection, and `UNKNOWN_OUTCOME` publish reconciliation.
- `tests/test_phase2_ai_grounding_matching.py`: Evidence budget truncation alignment, scattered-token/category-leaf grounding rejection, prompt/schema cache invalidation, embedding vector space separation, and unit-normalized attribute/variant comparison.
- `tests/test_phase3_upload_db_scale.py`: Streaming `/catalog/inspect` upload cap, strict multi-supplier confirm validation, streaming JSON arrays, XLSX/binary safety, CSV formula neutralization, composite tenant FKs, delete audit + S3 cleanup, and constant-query-count pagination.
- `tests/test_api_crud_matrix.py`: 40 test cases covering endpoints, unauthenticated `401` checks, RBAC `403`, cross-tenant `404`, validation `422`, state-machine `409`, and cascade delete.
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
- `api-test`: `pgvector/pgvector:pg16` + Redis 7 services, MinIO container, `compileall`, `ruff`, `mypy`, fresh-DB `alembic upgrade head && alembic check`, full `uv run pytest -v` (including offline `test_ai_eval.py`), and `benchmark_import`.
- `web-check`: `npm ci` (when lockfile present), `npx tsc --noEmit`, `npm run lint`, `vitest run`, and `npm run build`.
- `security-scan`: `gitleaks` secret scan and `pip-audit` Python dependency audit.
- `docker-build`: `docker compose config -q`, `docker compose -f docker-compose.prod.yml config -q`, and `docker compose build`.

---

## 3. Production Readiness Checklist

Before deploying to a live production environment, complete the following hardening steps:

1. **HTTPS & Cookie Security:** Set `ENV=production`, `COOKIE_SECURE=true`, `INTERNAL_METRICS_TOKEN`, and `ALLOW_HASH_EMBEDDINGS=false` behind TLS termination (`docker-compose.prod.yml` + `infra/Caddyfile`, enforced at startup via `validate_production_settings()`).
2. **Secrets Rotation:** Replace all dev defaults (`JWT_SECRET` >= 32 bytes, `INTERNAL_METRICS_TOKEN`, Postgres, MinIO, seed passwords).
3. **Live Channel Adapters:** Replace `amazon_sandbox`, `shopify_sandbox`, and `flipkart_sandbox` in `api/app/services/channels.py` with authenticated production API clients.
4. **Database Migrations & Backups:** Enforce Alembic migrations via the dedicated `migrate` release job (`0001` through `0018`) and schedule regular `infra/backup_restore.sh backup` runs with periodic restore drills.
5. **Rate Limiting & Observability:** Atomic Lua Redis login rate limits (`TRUSTED_PROXY_CIDRS`), Prometheus scraping on `/metrics/prometheus` (including `catalogiq_outbox_oldest_pending_seconds`, `catalogiq_outbox_failed_count`, `catalogiq_feed_sync_runs_total`), worker dead-letter alerting (`dlq_depths` on `/metrics`), and centralized log/metric collection.

---

## 4. Operational Runbooks

- **Postgres Backup & Restore Drill:** Run `./infra/backup_restore.sh backup` on cron and periodically restore into a scratch Postgres volume using `./infra/backup_restore.sh restore <backup.sql.gz>` followed by `alembic current && alembic check`.
- **MinIO Source Retention & Orphan Cleanup:** The background retention loop purges expired `ImportJob` source objects older than `tenant.source_retention_days` (default `90` days) via `storage_delete` outbox events. Re-queue stalled deletions via `GET /api/v1/admin/outbox?status=FAILED` and `POST /api/v1/admin/outbox/{event_id}/replay`.
- **Redis Persistence & Stream Trimming:** Enable AOF (`appendonly yes` in `docker-compose.yml` / `docker-compose.prod.yml`) so Streams/PEL survive restarts; inspect consumer lag with `REDISCLI XINFO GROUPS catalog:imports` and trim processed history safely using `MAXLEN ~ 100000` during maintenance windows.
- **Dead-Letter Queue & Outbox Replay:** Inspect `/admin` (or `GET /api/v1/admin/dlq` & `/api/v1/admin/outbox`) when `dlq_depths` or `catalogiq_outbox_failed_count` increases; fix root causes (e.g. supplier credentials or MinIO connectivity), then trigger replay.
- **JWT & Secret Rotation:** Rotate `JWT_SECRET` during planned maintenance (forces re-login), rotate per-user sessions anytime via `PATCH /api/v1/admin/users/{id}` with `{"revoke_sessions": true}`, and update MinIO/provider keys in `.env` / secrets manager followed by `docker compose up -d api worker`.
- **Embedding Model Re-Indexing:** When changing `EMBEDDING_MODEL_NAME` (`BAAI/bge-small-en-v1.5` default), run a backfill job to recompute `CanonicalProduct.embedding` vectors and rebuild the `pgvector` HNSW index before enabling matching against the new vector space.
