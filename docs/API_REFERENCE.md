# API Reference — CatalogIQ AI

All endpoints (except `GET /health`, `POST /api/v1/auth/login`, and `POST /api/v1/auth/logout`) require a valid `catalogue_session` httpOnly JWT cookie.

> See [DIAGRAMS.md](DIAGRAMS.md#3-end-to-end-sequence-diagram-upload-live-sse-ai-enrichment-hitl--publish) for the end-to-end API sequence diagram and [Import Job Lifecycle](DIAGRAMS.md#4-import-job-lifecycle--state-workflow) for state transitions.

- **Success Envelope:** `{"data": ..., "request_id": "..."}`
- **Common Error Codes:**
  - `401 Unauthorized`: `"Not authenticated"` or `"Invalid token"`
  - `403 Forbidden`: `"Not permitted"`, `"Role not permitted"`, or `"No access to this supplier"`
  - `404 Not Found`: Tenant-scoped resource missing (e.g., `"Import job not found"`, `"Supplier not found"`)
  - `409 Conflict`: State machine violation, idempotency conflict, or stale `expected_version`
  - `422 Unprocessable Entity`: Pydantic schema validation or file/provider/channel/decision validation failure

---

## 1. Health & Authentication

| Method | Path | Auth | Success | Description & Key Failure Cases |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | `200` | Checks Postgres, Redis, and MinIO connectivity. |
| `POST` | `/api/v1/auth/login` | Public | `200` | Body: `{email, password}`. Sets `catalogue_session` cookie. `401 "Invalid credentials"`. |
| `POST` | `/api/v1/auth/logout` | Public | `200` | Clears `catalogue_session` cookie. |
| `GET` | `/api/v1/auth/me` | Any | `200` | Returns `{id, tenant_id, email, role}`. |

---

## 2. AI Configuration

| Method | Path | Auth | Success | Description |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/ai/models` | Any | `200` | Returns `default_provider`, `default_model`, and available models across Groq, OpenAI, Anthropic, and Google. |

---

## 3. Suppliers & Column Mappings

| Method | Path | Roles | Success | Description & Key Failure Cases |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/catalog/suppliers` | Any | `200` | Lists tenant suppliers. |
| `POST` | `/api/v1/catalog/suppliers` | `tenant_admin`, `catalogue_manager` | `201` | Body: `{name}`. `403 "Not permitted"`, `422` if missing `name`. |
| `GET` | `/api/v1/catalog/suppliers/{supplier_id}/mappings` | Supplier access | `200` | Lists mapping profile versions (`version` desc). |
| `POST` | `/api/v1/catalog/suppliers/{supplier_id}/mappings` | `tenant_admin`, `catalogue_manager` | `201` | Body: `{fields: {canonical_key: source_col}}`. Deactivates previous versions. `403`, `404 "Supplier not found"`. |

---

## 4. Imports & Lifecycle CRUD

| Method | Path | Roles | Success | Description & Key Failure Cases |
| :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/catalog/imports` | `IMPORT_ALLOWED_ROLES` | `202` | Multipart `supplier_id`, `file`, optional `Idempotency-Key` header. `403`, `404`, `409` idempotency checksum mismatch, `413` >20 MB, `422` empty or invalid extension. |
| `GET` | `/api/v1/catalog/imports` | Any (scoped) | `200` | Lists import jobs in tenant. |
| `GET` | `/api/v1/catalog/imports/{import_id}` | Supplier access | `200` | Returns single import job. `404 "Import job not found"`. |
| `PATCH` | `/api/v1/catalog/imports/{import_id}` | `IMPORT_ALLOWED_ROLES` | `200` | Body: `{filename}`. `422 "Filename cannot be empty"`, `404`. |
| `DELETE` | `/api/v1/catalog/imports/{import_id}` | `IMPORT_ALLOWED_ROLES` | `200` | Cascade-deletes `ReviewTask`, `EnrichmentRun`, `ProductMatch`, `SupplierOffer`, `SupplierProduct`, and `ImportJob`. `409 "Cancel the running job before deleting it"` if `PROCESSING`. |
| `POST` | `/api/v1/catalog/imports/{import_id}/retry` | `IMPORT_ALLOWED_ROLES` | `202` | Re-queues `FAILED`, `PARTIALLY_COMPLETED`, or `CANCELLED` job. `409` otherwise. |
| `POST` | `/api/v1/catalog/imports/{import_id}/cancel` | `IMPORT_ALLOWED_ROLES` | `200` | Cancels `QUEUED`, `PROCESSING`, or `AWAITING_APPROVAL` job. `409` otherwise. |
| `GET` | `/api/v1/catalog/imports/{import_id}/rows` | Supplier access | `200` | Query: `status`, `limit` (1–200), `offset` (>=0). `404`, `422`. |
| `GET` | `/api/v1/catalog/imports/{import_id}/rows/export` | Supplier access | `200` | Query: `status` (`FAILED` default). Streams all matching rows as `text/csv`. `404`. |
| `GET` | `/api/v1/catalog/imports/{import_id}/events` | Supplier access | `200` | SSE (`text/event-stream`) live ingestion/enrichment events. `404`. |
| `POST` | `/api/v1/catalog/imports/{import_id}/enrich` | `IMPORT_ALLOWED_ROLES` | `202` | Body: `{provider?, model?}`. Requires `COMPLETED`/`PARTIALLY_COMPLETED` (`409`). `422` if unsupported provider or missing API key. |

---

## 5. Multi-Supplier Catalog Inspect & Explorer

| Method | Path | Roles | Success | Description & Key Failure Cases |
| :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/catalog/inspect` | `tenant_admin`, `catalogue_manager` | `200` | Multipart `file`. Detects existing vs. missing suppliers. `422` empty/invalid file. |
| `POST` | `/api/v1/catalog/imports/{import_id}/confirm` | `tenant_admin`, `catalogue_manager` | `202` | Body: `{decisions: [{code, name, action: "CREATE"\|"SKIP"}]}`. Requires `AWAITING_APPROVAL` (`409`). |
| `GET` | `/api/v1/catalog/catalog-items` | Any | `200` | Query: `supplier_id`, `status`, `q`. Returns unified supplier catalog items. |

---

## 6. Canonical Products, Reviews, Audit, Listings & Dashboard

| Method | Path | Roles | Success | Description & Key Failure Cases |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/catalog/products` | Any | `200` | Query: `limit`, `offset`, `cursor`. Lists canonical products with offers, attributes, and `meta: {next_cursor, has_more}` keyset pagination. |
| `POST` | `/api/v1/catalog/products/{product_id}/approve` | `tenant_admin`, `catalogue_manager`, `reviewer` | `200` | Marks product `APPROVED` and logs `AuditEvent`. `403`, `404`. |
| `POST` | `/api/v1/catalog/products/{product_id}/publish` | `tenant_admin`, `catalogue_manager` | `202` | Body: `{channel}`. Requires `APPROVED` (`409`). `422` invalid channel. |
| `GET` | `/api/v1/catalog/reviews` | Any | `200` | Query: `status` (`PENDING` default), `cursor`, `limit`, `offset`. Lists review tasks with `meta: {next_cursor, has_more}` keyset pagination. |
| `POST` | `/api/v1/catalog/reviews/{review_id}/assign` | `tenant_admin`, `catalogue_manager`, `reviewer` | `200` | Assigns review task to current user and logs `AuditEvent`. `403`, `404`. |
| `POST` | `/api/v1/catalog/reviews/{review_id}/decide` | `tenant_admin`, `catalogue_manager`, `reviewer` | `200` | Body: `{decision, note?, expected_version?, field_overrides?, target_canonical_id?}`. `422` bad decision, `409` stale version. |
| `GET` | `/api/v1/catalog/audit` | Any | `200` | Query: `entity_id`, `cursor`, `limit`, `offset`. Lists tenant `AuditEvent` log entries with `meta: {next_cursor, has_more}` keyset pagination. |
| `GET` | `/api/v1/catalog/listings` | Any | `200` | Lists `ChannelListing` records. |
| `POST` | `/api/v1/catalog/listings/{listing_id}/reconcile` | Any | `200` | Queries remote adapter status. `404`, `409 "Listing has no external_listing_id to reconcile"`. |
| `GET` | `/api/v1/catalog/dashboard` | Any | `200` | Returns pipeline KPI counts (`suppliers`, `imports`, `pending_reviews`, `canonical_products`, `approved_products`, `published_listings`). |
| `GET` | `/metrics` | Public | `200` | Operational metrics JSON snapshot (`imports_by_status`, `pending_reviews`, `published_listings`, `dlq_depths`). |
| `GET` | `/metrics/prometheus` | Public | `200` | Prometheus text-format metrics (`catalogiq_llm_requests_total`, `catalogiq_llm_tokens_total`, `catalogiq_llm_latency_seconds`, `catalogiq_grounding_failures_total`, `catalogiq_match_decisions_total`). |

---

## 7. Intelligent Schema Mapping & Drift Validation

| Method | Path | Roles | Success | Description & Key Failure Cases |
| :--- | :--- | :--- | :--- | :--- |
| `POST` | `/api/v1/mappings/suggest` | `IMPORT_ALLOWED_ROLES` | `200` | Multipart `file` (or `import_id`) + `supplier_id`, `use_saved_profile`, `use_llm`. Profiles columns, applies alias/semantic/LLM suggestions, validates types/ambiguity, and detects schema drift. |
| `GET` | `/api/v1/mappings/{mapping_run_id}` | Supplier access | `200` | Retrieves a mapping run with profiled columns, suggestions, and warnings. `404 "Mapping run not found"`. |
| `PATCH` | `/api/v1/mappings/{mapping_run_id}` | `IMPORT_ALLOWED_ROLES` | `200` | Body: `{mappings}`. Re-validates edited/ignored column mappings. |
| `POST` | `/api/v1/mappings/{mapping_run_id}/approve` | `IMPORT_ALLOWED_ROLES` | `200` | Body: `{save_profile, profile_name}`. Approves mapping run, optionally saves a versioned `SupplierMappingProfile` (serialized with `FOR UPDATE`), and writes `AuditEvent`. `422` if `blocked` or any invalid mapped field; `409` on version conflict. |
| `POST` | `/api/v1/mappings/{mapping_run_id}/reject` | `IMPORT_ALLOWED_ROLES` + Supplier access | `200` | Marks mapping run `rejected` (enforces `require_supplier_access`). `403`, `404`. |
| `POST` | `/api/v1/suppliers/{supplier_id}/mapping-profiles/{profile_id}/validate` | Supplier access | `200` | Multipart `file`. Checks incoming file against a saved profile for schema drift (`added`, `removed`, `type_changed`). |

---

## 8. Administration, Budgets, Outbox & DLQ

| Method | Path | Roles | Success | Description & Key Failure Cases |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/admin/users` | `tenant_admin` | `200` | Lists tenant users and supplier memberships. |
| `POST` | `/api/v1/admin/users` | `tenant_admin` | `201` | Creates a tenant user with optional supplier memberships. |
| `PATCH` | `/api/v1/admin/users/{user_id}` | `tenant_admin` | `200` | Updates role, active flag, or bumps `token_version` to revoke active sessions. |
| `GET` / `PATCH` | `/api/v1/admin/tenant/settings` | `tenant_admin` | `200` | Reads/updates tenant `ai_monthly_budget_usd` and `source_retention_days`. |
| `GET` | `/api/v1/admin/dlq` | `tenant_admin` | `200` | Lists tenant-scoped Redis Streams dead-letter queue entries. |
| `POST` | `/api/v1/admin/dlq/replay` | `tenant_admin` | `200` | Replays a DLQ stream entry back onto the active queue and deletes it from DLQ. |
| `GET` | `/api/v1/admin/outbox` | `tenant_admin` | `200` | Query: `status`, `limit`. Lists `OutboxEvent` counts (`PENDING`/`PUBLISHED`/`FAILED`), `oldest_pending_seconds`, and recent events. |
| `POST` | `/api/v1/admin/outbox/{event_id}/replay` | `tenant_admin` | `200` | Resets a `FAILED`/`PENDING` outbox event (`status="PENDING"`, `attempts=0`) and triggers immediate dispatch. `404`, `409`. |
