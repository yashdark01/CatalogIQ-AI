# Babaclick AI Product Catalogue Intelligence Platform

## Product Requirements, Architecture and Core Business Logic

**Version:** 1.1\
**Date:** 29 November 2026\
**Status:** Proposed technical case study\
**Stack:** Next.js, TypeScript, FastAPI, PostgreSQL, Redis, S3,
LangGraph

> **Scope and accuracy:** This is a proposed engineering design based on
> Babaclick's publicly described global-commerce business model. It is
> not a claim about Babaclick's private systems, actual technology
> stack, internal requirements, or confirmed operational problems. All
> targets and thresholds below are initial design assumptions to
> validate.

> **Revision 1.1:** Aligns the upload API, import statuses, response
> envelope, storage keys, worker retry behaviour, review routing, and
> logical schema with the requirements in this document. HTTP paths use
> `catalog`; prose uses catalogue.

------------------------------------------------------------------------

# 1. Executive Summary

The proposed platform converts heterogeneous supplier product data into
accurate, reusable, marketplace-ready catalogue records. It accepts CSV,
XLSX, JSON, and supplier API data; validates and normalises it; detects
duplicate candidates; enriches missing attributes with evidence-grounded
AI; classifies products; routes uncertain decisions to human reviewers;
and publishes approved catalogue data through channel-specific adapters.

The central principle is **deterministic data processing + AI
assistance + human control**. AI suggests and explains; application
rules validate; authorised people approve decisions that carry business
risk.

## 1.1 Product vision

Build a multi-tenant catalogue operations platform that reduces
repetitive product-data preparation while improving data quality,
traceability, and operational scalability.

## 1.2 Business outcomes

-   Reduce manual data cleaning and catalogue preparation.
-   Improve completeness and consistency of product records.
-   Detect exact and probable duplicates.
-   Preserve supplier-specific commercial offers separately from product
    identity.
-   Make AI decisions explainable and reviewable.
-   Process large imports asynchronously.
-   Maintain traceability from source file to published listing.
-   Support multiple suppliers, users, tenants, and marketplace
    channels.

------------------------------------------------------------------------

# 2. Product Requirements Document

## 2.1 Problem statement

Suppliers provide product information in different formats, field names,
units, currencies, and levels of completeness. The same product may
appear with different titles and supplier SKUs. Marketplaces require
different category structures, attributes, title formats, and listing
rules.

A manual workflow becomes difficult to scale as product volume, supplier
count, and channel coverage grow. Incorrect matching, missing
attributes, or unsupported AI-generated claims can create catalogue and
commercial risk.

The platform must ingest source data, preserve it, standardise it,
assist with matching and enrichment, and create approved catalogue
records with provenance.

## 2.2 Goals

1.  Support CSV, XLSX, JSON, and API-based ingestion.
2.  Enforce tenant- and supplier-scoped access.
3.  Validate file type, structure, schema, and row-level data.
4.  Preserve original files and checksums.
5.  Process imports asynchronously.
6.  Normalise names, units, currencies, identifiers, and attributes.
7.  Detect exact and probable product duplicates.
8.  Enrich missing attributes using source evidence.
9.  Classify products against configurable taxonomies.
10. Score quality and route uncertain results to review.
11. Maintain canonical products and separate supplier offers.
12. Support marketplace-specific listing transformation and publishing.
13. Provide import status, error reports, metrics, and audit history.

## 2.3 Non-goals for the first release

-   Autonomous supplier negotiation or purchasing.
-   Publishing unverified product claims.
-   Replacing ERP, WMS, or accounting systems.
-   Guaranteeing marketplace listing approval.
-   Scraping websites or bypassing marketplace terms.
-   Making financial decisions without approved deterministic rules.
-   Building a general-purpose autonomous multi-agent system.
-   Automatically merging ambiguous product matches.

## 2.4 Users and roles

  -----------------------------------------------------------------------
  Role                    Responsibilities        Permissions
  ----------------------- ----------------------- -----------------------
  Tenant administrator    Configure tenant,       Tenant administration
                          users, suppliers,       
                          policies                

  Catalogue manager       Manage imports,         Catalogue write/review
                          products, taxonomy,     
                          reviews                 

  Supplier operator       Upload and inspect own  Own supplier scope
                          supplier data           

  Reviewer                Resolve uncertain       Assigned review actions
                          records                 

  Analyst                 Inspect operational     Read-only analytics
                          metrics                 

  Integration service     Publish approved        Scoped API permissions
                          records                 
  -----------------------------------------------------------------------

Every tenant-owned resource must be authorised within the authenticated
tenant context. A client-supplied tenant ID is not proof of access.

## 2.5 Core user journeys

### A. Supplier import

1.  User signs in and selects an authorised supplier.
2.  User uploads a CSV/XLSX file or chooses a configured supplier API.
3.  UI performs basic file checks and displays a preview.
4.  API authenticates the user and checks permissions.
5.  Original file is stored in object storage.
6.  Import job and metadata are persisted.
7.  API returns an import ID with HTTP 202.
8.  Worker parses and validates rows in batches.
9.  Valid rows are normalised and persisted.
10. Matching, enrichment, classification, and quality checks run.
11. Uncertain records enter the review queue.
12. User sees processed, failed, and pending-review counts.

### B. Human review

1.  Reviewer opens a filtered review queue.
2.  UI shows raw source values, normalised values, AI suggestions,
    evidence, and match candidates.
3.  Reviewer approves, edits, rejects, or merges.
4.  System records actor, time, reason, and before/after values.
5.  Approved records become eligible for catalogue activation or channel
    publishing.

### C. Marketplace publishing

1.  Manager selects approved products and target channel.
2.  Channel adapter maps canonical fields to channel schema.
3.  Validation checks required attributes and policies.
4.  Publishing job is queued.
5.  Worker calls channel API using authorised credentials.
6.  External listing ID, response, and errors are recorded.
7.  Transient failures are retried; permanent failures become actionable
    exceptions.

## 2.6 Functional requirements

  -----------------------------------------------------------------------
  ID                      Requirement             Priority
  ----------------------- ----------------------- -----------------------
  FR-01                   Authenticate users and  Must
                          enforce tenant-level    
                          access                  

  FR-02                   Upload CSV and XLSX     Must

  FR-03                   Accept JSON and         Should
                          supplier API ingestion  

  FR-04                   Validate extension,     Must
                          MIME, content, size,    
                          and structure           

  FR-05                   Store original file and Must
                          checksum                

  FR-06                   Create asynchronous     Must
                          import jobs             

  FR-07                   Track job and row-level Must
                          status                  

  FR-08                   Map supplier columns to Must
                          canonical fields        

  FR-09                   Validate and normalise  Must
                          attributes              

  FR-10                   Detect exact duplicates Must
                          using identifiers       

  FR-11                   Detect probable         Should
                          duplicates using        
                          similarity              

  FR-12                   Generate                Should
                          evidence-grounded AI    
                          suggestions             

  FR-13                   Classify against        Should
                          configurable taxonomy   

  FR-14                   Route uncertain records Must
                          to human review         

  FR-15                   Separate canonical      Must
                          products from supplier  
                          offers                  

  FR-16                   Maintain audit history  Must

  FR-17                   Generate                Should
                          channel-specific        
                          listing payloads        

  FR-18                   Publish approved        Should
                          listings through        
                          adapters                

  FR-19                   Expose progress and     Must
                          row-level error reports 

  FR-20                   Provide operational     Should
                          metrics and alerts      
  -----------------------------------------------------------------------

## 2.7 Non-functional requirements

These are proposed starting targets and must be load-tested and agreed
with stakeholders.

  -----------------------------------------------------------------------
  Area                                Proposed requirement
  ----------------------------------- -----------------------------------
  Availability                        Initial target 99.5% monthly

  API latency                         p95 under 500 ms for normal
                                      metadata endpoints

  Import scale                        Design initially for 50,000 rows
                                      per import

  Throughput                          Horizontally scale workers within
                                      DB/provider limits

  Durability                          Preserve source files and committed
                                      records; backups required

  Security                            TLS, encryption at rest, least
                                      privilege, tenant isolation

  Observability                       Structured logs, metrics, traces,
                                      correlation IDs

  Recovery                            Bounded retries and
                                      failed/dead-letter state

  Data quality                        Provenance and validation status
                                      for important values

  Maintainability                     Modular code, typed contracts,
                                      migrations, automated tests
  -----------------------------------------------------------------------

## 2.8 Success metrics

Measure the baseline before claiming improvement:

-   Import completion time and rows per minute.
-   Deterministic validation pass rate.
-   Duplicate detection precision and recall.
-   Attribute extraction and category classification accuracy.
-   Human review rate and handling time.
-   Percentage of records approved without edits.
-   Publishing success rate.
-   Retry and failure rate.
-   Cost per processed and accepted product.
-   Percentage of values with complete provenance.

------------------------------------------------------------------------

# 3. Domain Model and Business Concepts

A crucial modelling decision is to separate **canonical product
identity** from **supplier offers**.

A canonical product represents what the item is. A supplier offer
represents a particular supplier's SKU, price, availability, minimum
order quantity, and lead time.

Example:

``` text
Canonical Product: Samsung 55-inch UHD TV
  ├── Supplier Offer A: SKU TV-101, GBP 420
  ├── Supplier Offer B: SKU SAM55, GBP 450
  └── Supplier Offer C: SKU X100, GBP 430
```

Three supplier records can refer to one canonical product without losing
their independent commercial details.

## 3.1 Main entities

  Entity             Meaning
  ------------------ ---------------------------------------
  Tenant             Organisation using the platform
  User               Person with a tenant-scoped role
  Supplier           Source of product data and offers
  SourceFile         Original file and storage metadata
  ImportJob          One ingestion request
  SupplierProduct    Raw/mapped supplier product record
  CanonicalProduct   Normalised product identity
  SupplierOffer      Supplier-specific commercial offer
  ProductMatch       Candidate link to a canonical product
  EnrichmentRun      AI/rules execution and metadata
  ReviewTask         Human decision required
  TaxonomyNode       Product category hierarchy
  Channel            Marketplace or commerce channel
  ChannelListing     Product representation on a channel
  AuditEvent         Record of important actions

## 3.2 Supplier-product lifecycle

``` text
RECEIVED → VALIDATED → NORMALISED → MATCHED
         → ENRICHED → CLASSIFIED → QUALITY_CHECKED
```

Possible outcomes:

-   `READY_FOR_APPROVAL`
-   `NEEDS_REVIEW`
-   `APPROVED`
-   `REJECTED`
-   `FAILED`

## 3.3 Import-job lifecycle

``` text
CREATED → UPLOADING → QUEUED → PROCESSING
                              ├── COMPLETED
                              ├── PARTIALLY_COMPLETED
                              ├── FAILED
                              └── CANCEL_REQUESTED → CANCELLED
```

Job-level status and row-level status are separate. One malformed row
should not automatically fail an entire import.

------------------------------------------------------------------------

# 4. High-Level Architecture

## 4.1 Logical architecture

``` text
 Next.js Web Application
 Upload / Preview / Review / Admin
             |
           HTTPS
             |
 FastAPI API Layer
 Authentication / RBAC / Validation
       |              |
       v              v
 PostgreSQL        S3 Object Storage
 Jobs and Data     Original Supplier Files
       |
 Transactional Outbox
       |
 Redis / Job Queue
       |
 Import and Catalogue Workers
       |
 Parse → Validate → Normalise
       |
 Match → Enrich → Classify
       |
 Quality Policy Engine
       |
 Human Review Queue
       |
 Canonical Catalogue
       |
 Channel Adapters
       |
 Marketplace APIs
```

## 4.2 Recommended architecture style

Start with a **modular monolith plus independently scalable workers**.

Reasons: - Easier early development and deployment. - Strong database
transactions across related catalogue data. - Fewer network
boundaries. - Workers scale separately from API instances. - Modules can
be extracted when actual scale, team ownership, or deployment needs
justify it.

Avoid beginning with many microservices or autonomous agents without
measurable need.

## 4.3 Main modules

Identity/access, suppliers, imports, storage, parsing, mapping,
validation, normalisation, matching, enrichment, taxonomy, quality
policy, human review, catalogue, channel integration, notifications,
audit, and observability.

------------------------------------------------------------------------

# 5. Layer-by-Layer Technical Design

## Layer 1 --- Frontend Application

**Technology:** Next.js, React, TypeScript.

### Responsibilities

-   Login and session handling.
-   Supplier and tenant selection.
-   File upload and preview.
-   Column mapping.
-   Import progress.
-   Row-level error display.
-   Review queue and comparison UI.
-   Product details and audit history.
-   Channel publishing status.

### Upload flow

1.  User selects supplier and file.
2.  Browser checks basic extension and size.
3.  UI requests upload session or posts multipart data.
4.  API returns import ID.
5.  UI polls status or subscribes to server-sent events.
6.  UI displays total, processed, valid, needs-review, and failed
    counts.

Version 1 progress uses polling of the import-status endpoint. Server-sent
events are optional and are not required for the first release.

Direct multipart upload is the Phase 1 path. The production path requests
an upload session, uploads to object storage, then calls the completion
endpoint. Multipart creation and completion return HTTP 202. Session
creation returns HTTP 201 with status `UPLOADING`. A multipart job is
created as `QUEUED`. A presigned job stays `UPLOADING` until completion
verification succeeds, and only then becomes `QUEUED`.

### Example TypeScript client

This example is the direct multipart path. `Idempotency-Key` must be
stable across retries of the same user action. The browser sets the
multipart boundary; do not set `Content-Type` manually.

``` typescript
type ImportStatus =
  | "UPLOADING"
  | "QUEUED"
  | "PROCESSING"
  | "COMPLETED"
  | "PARTIALLY_COMPLETED"
  | "FAILED"
  | "CANCEL_REQUESTED"
  | "CANCELLED";

type ImportJob = {
  import_id: string;
  status: ImportStatus;
};

type ApiSuccess<T> = {
  data: T;
  request_id: string;
};

export async function uploadSupplierFile(
  file: File,
  supplierId: string,
  token: string,
  idempotencyKey: string
): Promise<ImportJob> {
  const body = new FormData();
  body.append("file", file);
  body.append("supplier_id", supplierId);

  const response = await fetch("/api/v1/catalog/imports", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      "Idempotency-Key": idempotencyKey,
    },
    body,
  });

  if (!response.ok) {
    throw new Error(`Upload failed: ${response.status}`);
  }

  const payload = (await response.json()) as ApiSuccess<ImportJob>;
  return payload.data;
}
```

### UX rules

-   Show upload and processing states separately.
-   Prevent duplicate submissions with idempotency keys.
-   Allow users to leave while background processing continues.
-   Provide downloadable row-level error reports.
-   Show AI suggestions beside source values, not as verified facts.
-   Require confirmation for destructive merges.

------------------------------------------------------------------------

## Layer 2 --- API, Authentication and Authorisation

**Technology:** FastAPI, Pydantic, PostgreSQL, JWT or secure session
cookies.

### Responsibilities

-   Authenticate identity.
-   Resolve tenant context.
-   Enforce role and resource permissions.
-   Validate request contracts.
-   Apply rate and upload limits.
-   Persist jobs and metadata.
-   Return stable responses.
-   Expose status, catalogue, and review endpoints.

Authentication answers **who are you?** Authorisation answers **are you
allowed to do this?**

### Example route

``` python
from fastapi import APIRouter, Depends, File, Form, Header, UploadFile

router = APIRouter(prefix="/api/v1/catalog")

@router.post("/imports", status_code=202)
async def create_import(
    supplier_id: str = Form(...),
    file: UploadFile = File(...),
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    current_user=Depends(get_current_user),
    db=Depends(get_db),
):
    await require_supplier_permission(
        db=db,
        user=current_user,
        supplier_id=supplier_id,
        permission="catalogue:import",
    )

    validate_upload_metadata(file)

    job = await import_service.create_job(
        db=db,
        tenant_id=current_user.tenant_id,
        supplier_id=supplier_id,
        uploaded_by=current_user.id,
        idempotency_key=idempotency_key,
        file=file,
    )

    return {"import_id": str(job.id), "status": job.status}
```

`supplier_id` is a form field, not a query parameter. In FastAPI a bare
`str` argument would be read from the query string and would not match
the client form body.

`get_current_user`, `get_db`, `require_supplier_permission`,
`validate_upload_metadata`, and `import_service` are application
functions to implement. The handler returns the resource body. Response
middleware wraps it as `{ "data", "request_id" }`.

The same idempotency key and the same request fingerprint return the
original job. The same key with a different file or supplier is a
conflict.

### API contract

  Method   Endpoint                                         Purpose
  -------- ------------------------------------------------ ---------------------------
  POST     `/api/v1/catalog/imports`                        Create multipart import
  POST     `/api/v1/catalog/imports/sessions`               Create presigned upload
  POST     `/api/v1/catalog/imports/{id}/complete`          Verify object and queue
  GET      `/api/v1/catalog/imports/{id}`                   Import status and counts
  GET      `/api/v1/catalog/imports/{id}/records`           Import rows
  GET      `/api/v1/catalog/imports/{id}/errors`            Row-level error report
  GET      `/api/v1/catalog/reviews`                        Review queue
  GET      `/api/v1/catalog/reviews/{id}`                   Review details
  POST     `/api/v1/catalog/reviews/{id}/decision`          Review decision
  GET      `/api/v1/catalog/products/{id}`                  Product details
  PATCH    `/api/v1/catalog/products/{id}`                  Update product
  POST     `/api/v1/catalog/products/{id}/publish`          Start publishing
  GET      `/api/v1/catalog/listings/{id}`                  Listing status

Send `Idempotency-Key` on import creation. Review decisions use
`expected_version` so a retried or stale decision cannot overwrite a
newer one. Use pagination, request IDs, consistent error bodies, and
documented status codes. Catalogue resources share the `/api/v1/catalog`
prefix. Session creation returns HTTP 201. Multipart creation and
completion return HTTP 202.

------------------------------------------------------------------------

## Layer 3 --- File Ingestion and Object Storage

**Technology:** AWS S3 or compatible object storage; PostgreSQL for
metadata.

### Responsibilities

-   Accept source files.
-   Validate extension, MIME type, actual content, and size.
-   Calculate checksum.
-   Store immutable original source.
-   Record tenant, supplier, uploader, storage key, size, and timestamp.
-   Create import job.
-   Apply retention and deletion policies.

### Production upload flow

1.  Client requests an upload session.
2.  API authorises supplier and creates an `UPLOADING` import.
3.  API returns a short-lived presigned S3 URL.
4.  Browser uploads directly to S3.
5.  Client calls `POST /api/v1/catalog/imports/{id}/complete`.
6.  Backend verifies object existence, size, metadata, and checksum.
7.  Backend marks job `QUEUED` and writes an outbox event in the same
    transaction.
8.  Worker processes the import.

Direct multipart `POST /api/v1/catalog/imports` remains available for
local development and smaller files. That path stores the object in the
API process, creates the job as `QUEUED`, and returns HTTP 202. It is
not the production path for large imports.

This reduces API server bandwidth and memory pressure.

### Storage key

``` text
tenants/{tenant_id}/suppliers/{supplier_id}/imports/{import_id}/source
```

Generate storage keys on the server. Do not use untrusted user paths.

### File validation

Check: - Extension and MIME type. - File signature/parser-recognised
format. - Maximum size, rows, and columns. - Encoding and delimiter. -
Duplicate or malformed headers. - XLSX formulas and external references
according to policy. - Archive expansion limits. - Malware scanning
where required.

An extension check alone does not prove a file is safe.

------------------------------------------------------------------------

## Layer 4 --- Import Jobs, Queue and Workers

**Technology:** Redis with Celery/RQ or another job framework;
PostgreSQL is the source of truth.

### Why asynchronous processing?

Large imports can take minutes and may require database lookups and
external AI calls. They should not hold an HTTP request open.

### Worker flow

1.  Receive import ID.
2.  Load job and tenant context.
3.  Acquire processing lease/lock.
4.  Check whether job is eligible.
5.  Read source object.
6.  Parse in bounded batches.
7.  Persist row-level results.
8.  Run or enqueue processing stages.
9.  Update progress.
10. Record final state and release lease.

### Illustrative worker pseudocode

``` python
async def process_import(import_id: str):
    job = await repository.get_import(import_id)

    if job is None or job.status in {"COMPLETED", "CANCELLED", "FAILED"}:
        return

    async with repository.processing_lease(import_id):
        await repository.mark_processing(import_id)

        try:
            async for batch in parser.read_batches(
                job.source_key,
                batch_size=500,
            ):
                # Row failures are recorded inside process_batch.
                # One malformed row must not fail the import.
                await process_batch(
                    tenant_id=job.tenant_id,
                    supplier_id=job.supplier_id,
                    import_id=import_id,
                    rows=batch,
                )
                await repository.update_progress(import_id)

            await repository.finish_import(import_id)

        except RetryableError:
            # Leave the job retryable. Do not mark it FAILED.
            raise
        except Exception as exc:
            await repository.fail_import(import_id, safe_error=str(exc))
            return
```

`finish_import` sets `COMPLETED` when every row is valid, and
`PARTIALLY_COMPLETED` when any row failed or needs review. A manual
retry sets `FAILED` back to `QUEUED` before enqueueing again.
Re-raising a permanent failure would retry it until the dead-letter
limit and would ignore the failed state. `process_batch` upserts on
`(import_job_id, source_record_key)`.

### Reliability patterns

-   **Idempotency:** Reprocessing a message must not create duplicate
    records or repeat unsafe side effects.
-   **At-least-once delivery:** Assume a queue can deliver a task more
    than once.
-   **Retries:** Exponential backoff with jitter for transient errors.
-   **Dead-letter handling:** Exhausted tasks become visible failures
    for investigation.
-   **Transactional outbox:** Commit job state and outbox event in one
    DB transaction; a dispatcher publishes the event.
-   **Backpressure:** Bound batch size and concurrency according to DB
    and model-provider capacity.

------------------------------------------------------------------------

## Layer 5 --- Parsing, Mapping, Validation and Normalisation

This layer turns raw supplier rows into predictable internal records.

### Parsing

Support CSV, XLSX, JSON, and supplier APIs. Stream or process bounded
batches for large files.

### Supplier column mapping

Supplier A may use `product_name`; supplier B may use `Item Name`; the
canonical field is `title`.

Store versioned mapping profiles:

``` json
{
  "supplier_id": "supplier_123",
  "mapping_version": 3,
  "fields": {
    "title": "Item Name",
    "supplier_sku": "Product Code",
    "price": "Cost",
    "currency": "Currency"
  }
}
```

Keep the mapping version on each import for reproducibility.

### Canonical input schema

``` python
from decimal import Decimal
from pydantic import BaseModel, Field

class SupplierProductInput(BaseModel):
    supplier_sku: str = Field(min_length=1, max_length=150)
    title: str = Field(min_length=1, max_length=500)
    description: str | None = None
    brand: str | None = None
    price: Decimal | None = None
    currency: str | None = None
    barcode: str | None = None
    attributes: dict[str, object] = Field(default_factory=dict)
```

### Normalisation rules

-   Trim whitespace and normalise Unicode.
-   Preserve original title separately.
-   Resolve known brand aliases through controlled dictionaries.
-   Convert units to canonical units while retaining source values.
-   Validate currencies using ISO 4217.
-   Use `Decimal`/database `NUMERIC` for financial values.
-   Preserve meaningful leading zeros in identifiers.
-   Standardise categories through taxonomy mapping.
-   Preserve source language and translation provenance.

### Validation categories

  Type           Example                   Outcome
  -------------- ------------------------- ----------------
  Structural     Missing title             Reject row
  Type           Invalid price             Reject or flag
  Domain         Unsupported currency      Review/reject
  Business       Negative price            Reject
  Completeness   Missing brand             Warning/review
  Consistency    Conflicting screen size   Review
  Referential    Unknown supplier          Import error

Never silently replace invalid data with guessed defaults.

------------------------------------------------------------------------

## Layer 6 --- Product Identity, Matching and Deduplication

### Business objective

Determine whether an incoming record is a new product, an offer for an
existing product, a possible duplicate, or a different variant.

### Multi-stage matching

**Stage A: Exact identifiers** - GTIN, UPC, EAN. - Manufacturer part
number. - Brand + model. - Trusted supplier cross-reference.

**Stage B: Candidate retrieval** - Normalised title search. - PostgreSQL
full-text or trigram search. - Vector similarity. - Brand/category
filters.

**Stage C: Candidate scoring** - Identifier agreement. - Brand
agreement. - Model agreement. - Title similarity. - Attribute
similarity. - Variant mismatch penalties.

Do not treat embedding similarity alone as proof of identity.

### Illustrative scoring function

``` python
def score_candidate(features: dict[str, float]) -> float:
    weights = {
        "identifier": 0.35,
        "brand": 0.15,
        "model": 0.20,
        "title": 0.15,
        "attributes": 0.15,
    }
    score = sum(
        weights[key] * features.get(key, 0.0)
        for key in weights
    )
    return max(0.0, min(score, 1.0))
```

Weights are examples. Calibrate them against labelled examples and
category-specific risks.

### Example decision thresholds

-   `>= 0.95`: strong candidate, subject to hard identifier and variant
    rules.
-   `0.75–0.95`: human review.
-   `< 0.75`: new candidate or review according to policy.

### Variant protection

Do not merge products that differ materially in size, colour, capacity,
model generation, pack quantity, voltage, or regional specification.
Some products should be represented as a family with variants.

### Match output

``` json
{
  "supplier_product_id": "sp_123",
  "candidate_product_id": "prod_456",
  "score": 0.91,
  "decision": "REVIEW",
  "evidence": [
    "Brand matches",
    "Model identifier matches",
    "Title similarity is high",
    "Colour attribute differs"
  ]
}
```

Store evidence and algorithm version for explainability.

------------------------------------------------------------------------

## Layer 7 --- AI Enrichment and Classification

**Technology:** LLM with structured output, embeddings, optional
LangGraph.

### AI responsibilities

-   Extract attributes from supplier descriptions.
-   Convert unstructured specifications into structured fields.
-   Suggest taxonomy categories.
-   Generate channel-specific title/bullet suggestions.
-   Identify ambiguous or contradictory source statements.
-   Summarise evidence for reviewers.

### AI must not

-   Invent identifiers, prices, certifications, dimensions, or safety
    claims.
-   Override verified source data without a recorded decision.
-   Auto-approve high-risk fields.
-   Publish directly without policy checks.

### Evidence-grounded output

``` json
{
  "attributes": {
    "brand": {
      "value": "Samsung",
      "source": "supplier_title",
      "confidence": 0.98
    },
    "screen_size_inches": {
      "value": 55,
      "source": "supplier_title",
      "confidence": 0.95
    },
    "resolution": {
      "value": "UHD",
      "source": "supplier_title",
      "confidence": 0.91
    }
  },
  "missing_attributes": ["model_number"],
  "warnings": [],
  "needs_review": false
}
```

LLM confidence values are not calibrated probabilities by default. Treat
them as model signals and calibrate against an evaluation dataset.

### Prompt requirements

-   Use only supplied evidence.
-   Return null for unknown values.
-   Include evidence source for each field.
-   Follow a strict JSON schema.
-   Never infer product claims from general knowledge.
-   Flag contradictions.
-   Separate extracted facts from generated marketing copy.

### AI workflow

``` text
Load source evidence
       ↓
Select category attribute schema
       ↓
Retrieve approved supporting documents
       ↓
LLM structured extraction/classification
       ↓
Parse and validate response
       ↓
Check evidence references
       ↓
Run deterministic business rules
       ↓
Persist suggestions and model metadata
       ↓
Accept allowed fields or create review task
```

### LangGraph

Use LangGraph only where state, branching, retries, or human checkpoints
justify it.

Possible nodes: - `load_product` - `retrieve_evidence` -
`extract_attributes` - `classify_category` - `validate_output` -
`calculate_quality` - `route_to_review` - `persist_suggestions`

Use typed state, bounded retries, timeouts, and durable checkpoints when
workflows must resume. Keep deterministic validation in ordinary
application code.

### AI evaluation

Track attribute precision/recall, exact identifier accuracy, category
top-1/top-k accuracy, unsupported-claim rate, human override rate,
latency, and cost. Maintain a versioned labelled dataset and regression
tests for model, prompt, schema, and retrieval changes.

------------------------------------------------------------------------

## Layer 8 --- Quality Scoring and Policy Engine

A quality score prioritises review; it does not replace hard validation.

### Quality dimensions

-   Required-field completeness.
-   Identifier validity.
-   Attribute consistency.
-   Image availability/quality.
-   Category compatibility.
-   Evidence coverage.
-   Duplicate ambiguity.
-   Channel-specific requirements.

### Example completeness score

``` python
def quality_score(product: dict) -> int:
    score = 0
    if product.get("title"):
        score += 15
    if product.get("brand"):
        score += 10
    if product.get("barcode"):
        score += 20
    if product.get("category"):
        score += 15
    if product.get("description"):
        score += 10
    if product.get("images"):
        score += 15
    if product.get("attributes"):
        score += 15
    return score
```

This only measures simple completeness. A score of 100 does not prove
correctness.

### Policy routing

``` python
def route_product(result):
    if result.has_hard_validation_error:
        return "REJECTED"
    if result.has_identifier_conflict:
        return "NEEDS_REVIEW"
    if result.has_variant_ambiguity:
        return "NEEDS_REVIEW"
    if result.match_requires_review:
        return "NEEDS_REVIEW"
    if result.quality_score < 70:
        return "NEEDS_REVIEW"
    if result.has_unsupported_ai_claim:
        return "NEEDS_REVIEW"
    return "READY_FOR_APPROVAL"
```

Business policy determines which fields may be auto-accepted. Hard rules
must never be bypassed by a high score.

------------------------------------------------------------------------

## Layer 9 --- Human Review and Approval

### Responsibilities

-   Show source and proposed values side by side.
-   Display matching candidates and evidence.
-   Show missing/conflicting attributes.
-   Support approve, edit, reject, merge, and request-information
    actions.
-   Record reviewer, timestamp, reason, and before/after values.
-   Support assignment and prioritisation.
-   Prevent conflicting concurrent decisions.

### Review decision contract

``` json
{
  "action": "APPROVE",
  "reviewer_note": "Verified against supplier specification sheet",
  "field_overrides": {},
  "expected_version": 4
}
```

Use optimistic concurrency. `expected_version` is
`supplier_products.version`. If another reviewer updates the record
first, reject the stale decision and ask the reviewer to reload.

### Audit fields

Actor, role, tenant, resource IDs, timestamp, action, before/after
values, reason, source import, AI model/prompt version, and correlation
ID.

Never overwrite raw source data when a reviewer edits a canonical value.

------------------------------------------------------------------------

## Layer 10 --- Canonical Catalogue and Supplier Offers

### Canonical product

-   Internal product ID.
-   Brand and model.
-   Canonical title and description.
-   Category.
-   Variant relationships.
-   Attributes and identifiers.
-   Images and provenance.
-   Status and version.

### Supplier offer

-   Supplier ID and supplier SKU.
-   Canonical product ID.
-   Purchase price and currency.
-   Availability.
-   Minimum order quantity.
-   Lead time.
-   Validity period.
-   Source import.
-   Last verified timestamp.

Keep price history/effective dates where historical decisions need to be
explained. Do not collapse different supplier offers into one price
field.

------------------------------------------------------------------------

## Layer 11 --- Marketplace Transformation and Publishing

### Responsibilities

-   Map canonical attributes to channel-specific fields.
-   Enforce channel requirements.
-   Generate and validate listing payloads.
-   Publish using channel APIs.
-   Store external listing IDs and responses.
-   Reconcile remote listing status.

### Adapter interface

``` python
from typing import Protocol

class MarketplaceAdapter(Protocol):
    async def validate_listing(self, product: dict) -> list[str]:
        ...

    async def publish_listing(self, product: dict) -> dict:
        ...

    async def get_listing_status(self, external_id: str) -> dict:
        ...
```

Implement a separate adapter per channel. Keep channel-specific
authentication, schema, rate limits, and error handling inside the
adapter.

### Publishing lifecycle

``` text
Approved product
    ↓
Select channel
    ↓
Map canonical fields
    ↓
Validate channel requirements
    ↓
Create publishing job
    ↓
Call channel API
    ↓
Store response and external ID
    ↓
Success / retry / manual exception
```

Use idempotency where supported. Retry transient failures only. Do not
retry invalid listing data without correction. Redact secrets from
stored request/response metadata.

------------------------------------------------------------------------

## Layer 12 --- Pricing and Landed-Cost Intelligence (Extension)

A related future capability can calculate estimated landed cost:

``` text
Landed Cost =
  Supplier Purchase Cost
  + Freight
  + Insurance
  + Duties and Taxes
  + Customs / Handling
  + Allocated Other Costs
```

Estimated contribution margin:

``` text
Contribution Margin =
  Expected Selling Price
  - Landed Cost
  - Marketplace Fees
  - Payment Fees
  - Fulfilment Costs
  - Other Variable Costs
```

Actual formulas depend on country, tax treatment, Incoterms, currency
timing, channel rules, and accounting policy. Finance/legal stakeholders
must approve them. Use deterministic, tested calculations; AI may
explain changes but should not perform authoritative financial
arithmetic.

------------------------------------------------------------------------

## Layer 13 --- Notifications, Reporting and Operations

### Notifications

-   Import completed/partially completed/failed.
-   Review tasks assigned.
-   Review backlog exceeds threshold.
-   Publishing failed.
-   Supplier data changed materially.

### Operational dashboard

-   Imports by status.
-   Total and failed records.
-   Queue depth and oldest job age.
-   Processing throughput and latency.
-   Review backlog and average review time.
-   AI usage and cost.
-   Duplicate match outcomes.
-   Publishing success/failure rates.

------------------------------------------------------------------------

# 6. Database Design

This is a logical starting schema. Production requires migrations,
indexes, tenant constraints, retention policies, and query-plan review.

``` sql
CREATE TABLE tenants (
    id UUID PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE users (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    email TEXT NOT NULL,
    role TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, email)
);

CREATE TABLE suppliers (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE import_jobs (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    supplier_id UUID NOT NULL REFERENCES suppliers(id),
    status TEXT NOT NULL,
    source_key TEXT,
    source_checksum TEXT,
    original_filename TEXT,
    content_type TEXT,
    byte_size BIGINT,
    mapping_version INTEGER,
    idempotency_key TEXT,
    total_rows INTEGER NOT NULL DEFAULT 0,
    processed_rows INTEGER NOT NULL DEFAULT 0,
    valid_rows INTEGER NOT NULL DEFAULT 0,
    review_rows INTEGER NOT NULL DEFAULT 0,
    failed_rows INTEGER NOT NULL DEFAULT 0,
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    error_summary TEXT,
    UNIQUE (tenant_id, idempotency_key)
);

CREATE TABLE supplier_products (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    supplier_id UUID NOT NULL REFERENCES suppliers(id),
    import_job_id UUID NOT NULL REFERENCES import_jobs(id),
    source_record_key TEXT NOT NULL,
    supplier_sku TEXT,
    raw_data JSONB NOT NULL,
    normalized_data JSONB,
    status TEXT NOT NULL,
    error_code TEXT,
    error_detail TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (import_job_id, source_record_key)
);

CREATE TABLE canonical_products (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    canonical_title TEXT NOT NULL,
    brand TEXT,
    model TEXT,
    description TEXT,
    category_id UUID,
    attributes JSONB NOT NULL DEFAULT '{}'::jsonb,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE product_identifiers (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    canonical_product_id UUID NOT NULL REFERENCES canonical_products(id),
    identifier_type TEXT NOT NULL,
    identifier_value TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, identifier_type, identifier_value)
);

CREATE TABLE supplier_offers (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    supplier_id UUID NOT NULL REFERENCES suppliers(id),
    supplier_product_id UUID NOT NULL REFERENCES supplier_products(id),
    canonical_product_id UUID REFERENCES canonical_products(id),
    supplier_sku TEXT,
    price NUMERIC(18, 4),
    currency TEXT,
    availability TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT supplier_offers_currency_iso CHECK (
        currency IS NULL OR currency ~ '^[A-Z]{3}$'
    )
);

CREATE TABLE product_matches (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    supplier_product_id UUID NOT NULL REFERENCES supplier_products(id),
    canonical_product_id UUID REFERENCES canonical_products(id),
    score NUMERIC(5, 4),
    decision TEXT NOT NULL,
    evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
    algorithm_version TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT product_matches_score_range CHECK (
        score IS NULL OR (score >= 0 AND score <= 1)
    )
);

CREATE TABLE enrichment_runs (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    supplier_product_id UUID NOT NULL REFERENCES supplier_products(id),
    model_name TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    input_hash TEXT NOT NULL,
    output JSONB NOT NULL,
    status TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE outbox_events (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    event_type TEXT NOT NULL,
    event_version INTEGER NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    published_at TIMESTAMPTZ,
    publish_attempts INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE review_tasks (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    supplier_product_id UUID NOT NULL REFERENCES supplier_products(id),
    status TEXT NOT NULL DEFAULT 'PENDING',
    reason TEXT NOT NULL,
    assigned_to UUID REFERENCES users(id),
    decision TEXT,
    resolved_by UUID REFERENCES users(id),
    resolution_note TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at TIMESTAMPTZ
);

CREATE TABLE audit_events (
    id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL REFERENCES tenants(id),
    actor_id UUID REFERENCES users(id),
    entity_type TEXT NOT NULL,
    entity_id UUID NOT NULL,
    action TEXT NOT NULL,
    before_data JSONB,
    after_data JSONB,
    reason TEXT,
    correlation_id TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

### Database design notes

-   `category_id` references `taxonomy_nodes` once that table exists.
    Channel and channel-listing tables use the same tenant-scoped
    pattern and arrive with marketplace publishing.
-   Original file metadata for one file per import lives on
    `import_jobs`. `source_record_key` is the file row number or the
    supplier record id, and it makes batch retries safe to repeat.
-   PostgreSQL unique constraints treat NULL as distinct, so imports
    without an idempotency key do not collide. Store emails in
    normalised lowercase; a plain `TEXT` unique key is case-sensitive.
-   `CHAR(n)` is blank-padded in PostgreSQL, so currency is `TEXT`
    with an ISO 4217 check. Match scores are constrained to 0–1.
-   The first release stores one role on `users`. Add a `user_roles`
    table if one person must hold several roles in the same tenant.
-   Add indexes on tenant, supplier, import, status, and timestamp
    fields.
-   Add composite indexes for frequent tenant-scoped queries.
-   Enforce tenant consistency across related records, potentially with
    composite foreign keys.
-   Consider PostgreSQL row-level security as defence in depth.
-   Add unique constraints for supplier identifiers where business rules
    permit.
-   Use `NUMERIC` for financial values.
-   Keep raw input separate from approved canonical values.
-   Add history for price/product changes.
-   Use JSONB for flexible category attributes, not every frequently
    queried field.
-   Manage schema changes through migrations.

------------------------------------------------------------------------

# 7. Events and API Contracts

## 7.1 Import-created event

``` json
{
  "event_id": "evt_001",
  "event_type": "catalog.import.created",
  "event_version": 1,
  "occurred_at": "2026-11-29T06:00:00Z",
  "tenant_id": "tenant_123",
  "payload": {
    "import_id": "import_123",
    "supplier_id": "supplier_123",
    "source_key": "tenants/tenant_123/suppliers/supplier_123/imports/import_123/source"
  }
}
```

## 7.2 Product-processing event

``` json
{
  "event_type": "catalog.supplier_product.process",
  "event_version": 1,
  "payload": {
    "tenant_id": "tenant_123",
    "import_id": "import_123",
    "supplier_product_id": "sp_123"
  }
}
```

## 7.3 Response conventions

Success:

Create import:

``` json
{
  "data": {
    "import_id": "import_123",
    "status": "QUEUED"
  },
  "request_id": "req_123"
}
```

Import status. Counts match the columns on `import_jobs`.

``` json
{
  "data": {
    "import_id": "import_123",
    "status": "PARTIALLY_COMPLETED",
    "total_rows": 1000,
    "processed_rows": 1000,
    "valid_rows": 940,
    "review_rows": 40,
    "failed_rows": 20
  },
  "request_id": "req_124"
}
```

Error:

``` json
{
  "error": {
    "code": "INVALID_FILE_FORMAT",
    "message": "The uploaded file format is not supported."
  },
  "request_id": "req_123"
}
```

Do not expose stack traces, credentials, internal storage paths, or
sensitive supplier data in API errors.

------------------------------------------------------------------------

# 8. Security and Multi-Tenancy

## 8.1 Security controls

-   TLS in transit.
-   Encryption at rest for database and object storage.
-   Secrets in a managed secret store.
-   Short-lived presigned upload/download URLs.
-   Least-privilege IAM roles.
-   Tenant-scoped authorisation on every resource.
-   File validation and malware scanning based on risk.
-   Rate limits and upload quotas.
-   Audit logs for sensitive actions.
-   Redaction of secrets and unnecessary personal data in logs.
-   Dependency and container vulnerability scanning.
-   Backups and tested restore procedures.

## 8.2 Tenant-scoped data access

``` python
async def get_product(db, tenant_id, product_id):
    return await db.fetch_one(
        """
        SELECT *
        FROM canonical_products
        WHERE tenant_id = :tenant_id
          AND id = :product_id
        """,
        {
            "tenant_id": tenant_id,
            "product_id": product_id,
        },
    )
```

Tenant context must come from the authenticated identity and be checked
server-side. Never authorise based only on client-supplied
tenant/resource IDs.

------------------------------------------------------------------------

# 9. Observability and Failure Management

## 9.1 Structured logging fields

Timestamp, severity, service, environment, request ID, correlation ID,
tenant ID, import ID, supplier-product ID, worker attempt, and error
code.

Avoid logging entire source files, secrets, or unnecessary personal
data.

## 9.2 Metrics

**API:** request count, latency, error rate, authentication failures.\
**Queue:** depth, oldest message age, retries, dead-letter count.\
**Workers:** rows/second, batch duration, memory, failure rate.\
**AI:** calls, latency, token use, cost, schema failures, fallback
rate.\
**Business:** import completion, review backlog, match precision,
accepted enrichment, listing success.

## 9.3 Failure matrix

  Failure                      Handling
  ---------------------------- -----------------------------------------
  Unsupported file             Reject before processing
  Malformed row                Record row error; continue valid rows
  Object storage unavailable   Retry or fail safely
  Queue unavailable            Keep outbox pending and retry dispatch
  Worker crash                 Lease expiry and safe retry
  Database deadlock            Bounded retry with jitter
  LLM rate limit               Backoff and bounded retry
  Invalid LLM output           Schema validation; retry or review
  Marketplace timeout          Retry with idempotency protection
  Permanent listing error      Mark failed and show actionable details

------------------------------------------------------------------------

# 10. Testing Strategy

## 10.1 Unit tests

-   Column mapping.
-   Normalisation.
-   Currency and unit conversion.
-   Required-field validation.
-   Identifier validation.
-   Matching feature calculations.
-   Policy routing.
-   Channel payload transformation.

## 10.2 Integration tests

-   API to database.
-   Upload to object storage.
-   Outbox to queue.
-   Worker to database.
-   AI response validation.
-   Review decision and audit event.
-   Marketplace adapter with mocked provider responses.

## 10.3 End-to-end test

1.  Create tenant, user, and supplier.
2.  Upload representative supplier file.
3.  Verify import job.
4.  Verify asynchronous processing.
5.  Verify normalised supplier products.
6.  Verify match candidates.
7.  Verify review task.
8.  Approve a record.
9.  Verify canonical product and supplier offer.
10. Generate channel listing payload.
11. Verify publishing state.

## 10.4 AI evaluation tests

Include exact duplicates, near duplicates, different variants, missing
attributes, contradictory source values, multilingual titles, invalid
identifiers, and unsupported claims. Track regression metrics whenever
model, prompt, schema, or retrieval changes.

------------------------------------------------------------------------

# 11. Deployment and Infrastructure

## 11.1 Environments

-   **Local:** Docker Compose, PostgreSQL, Redis, local object storage.
-   **Staging:** Production-like managed services and synthetic/test
    supplier data.
-   **Production:** Managed database, managed queue/cache where
    appropriate, S3, containerised API and workers.

## 11.2 Deployment topology

``` text
Internet
  |
HTTPS Load Balancer
  |
  +---- Next.js frontend
  |
  +---- FastAPI API containers
             |
             +---- PostgreSQL
             +---- Redis / Queue
             +---- S3
             |
             +---- Worker containers
                       |
                       +---- AI provider
                       +---- Marketplace APIs
```

## 11.3 CI/CD pipeline

1.  Lint and format.
2.  Type checking.
3.  Unit tests.
4.  Integration tests.
5.  Dependency/container scans.
6.  Build immutable images.
7.  Deploy staging.
8.  Smoke tests.
9.  Promote production.
10. Monitor and rollback if needed.

Run database migrations as a controlled deployment step, not
independently from every application replica.

## 11.4 Scaling

Scale API and workers independently. Worker scaling signals include
queue depth, oldest job age, processing duration, DB connection use, and
model-provider limits. Do not scale worker concurrency beyond database
or provider capacity.

------------------------------------------------------------------------

# 12. Performance and Cost Design

## 12.1 Batch processing

Start with bounded batches, for example 250--500 rows, then benchmark.

Benefits: - Bounded memory. - Fewer database round trips. - Easier
progress reporting. - Smaller retry units. - Controlled AI concurrency.

## 12.2 Avoid unnecessary AI calls

1.  Validate with deterministic code.
2.  Normalise known formats.
3.  Check exact identifiers.
4.  Retrieve likely candidates.
5.  Call AI only for ambiguous extraction, classification, or evidence
    summarisation.

Cache repeatable enrichment only when source hash, schema version,
prompt version, and model version match.

## 12.3 Cost controls

-   Per-tenant quotas.
-   Per-import limits.
-   Model selection by task complexity.
-   Token and concurrency limits.
-   Retry budgets.
-   Cost dashboards.
-   Human review for uncertain/high-cost cases.

------------------------------------------------------------------------

# 13. Implementation Roadmap

## Phase 1 --- Foundation

-   Repository structure.
-   FastAPI app.
-   PostgreSQL schema and migrations.
-   Authentication and tenant isolation.
-   Supplier management.
-   Local upload.
-   Import job API.

**Exit:** User uploads a valid file and sees a persisted import job.

## Phase 2 --- Reliable ingestion

-   S3 integration.
-   File validation.
-   Column mapping profiles.
-   Redis queue and worker.
-   Batch parser.
-   Row-level error report.
-   Idempotency and retries.

**Exit:** Representative large file processes asynchronously and safely
retries without duplicate records.

## Phase 3 --- Catalogue core

-   Canonical product and supplier offer models.
-   Deterministic normalisation.
-   Exact identifier matching.
-   Candidate search.
-   Variant rules.

**Exit:** Supplier records link to canonical products while retaining
independent offers.

## Phase 4 --- AI intelligence

-   Structured attribute extraction.
-   Taxonomy classification.
-   Evidence tracking.
-   Output validation.
-   Quality policy.
-   Evaluation dataset.

**Exit:** AI suggestions are measurable and cannot bypass mandatory
validation.

## Phase 5 --- Human operations

-   Review queue and assignment.
-   Approve/edit/reject/merge.
-   Optimistic concurrency.
-   Audit trail.
-   Notifications.

**Exit:** Uncertain records can be resolved with complete history.

## Phase 6 --- Marketplace integrations

-   Channel schemas.
-   Listing validation.
-   Channel adapters.
-   Publishing queue.
-   Retry and reconciliation.
-   Listing dashboard.

**Exit:** Approved products publish to a test/sandbox channel.

## Phase 7 --- Production hardening

-   Load testing.
-   Security review.
-   Backup/restore test.
-   Observability and alerts.
-   Cost controls.
-   Runbooks and incident procedures.

**Exit:** Agreed service, quality, security, and recovery targets are
met.

------------------------------------------------------------------------

# 14. Key Engineering Trade-offs

  ------------------------------------------------------------------------
  Decision          Choice            Benefit           Trade-off
  ----------------- ----------------- ----------------- ------------------
  Architecture      Modular           Faster initial    Requires module
                    monolith +        delivery          boundaries
                    workers                             

  Processing        Async queue       Handles long jobs Eventual
                                                        consistency

  Storage           S3 originals      Durable and       Lifecycle/access
                                      scalable          controls

  Database          PostgreSQL        Transactions and  Index/query tuning
                                      relations         

  Attributes        JSONB plus core   Flexible schemas  Requires
                    columns                             discipline

  Matching          Exact + lexical + Better candidate  More evaluation
                    vector +          retrieval         complexity
                    attributes                          

  AI                Structured        Flexible but      Evaluation effort
                    suggestions +     controlled        
                    rules                               

  Review            Human approval    Safer decisions   Operational effort
                    for ambiguity                       

  Deployment        API and workers   Independent       More components
                    separate          scaling           
  ------------------------------------------------------------------------

------------------------------------------------------------------------

# 15. Risks and Mitigations

  -----------------------------------------------------------------------
  Risk                                Mitigation
  ----------------------------------- -----------------------------------
  Incorrect product merge             Conservative matching, variant
                                      checks, human review

  AI hallucination                    Evidence-grounded prompts, schema
                                      validation, deterministic rules

  Supplier data poisoning             Source trust, validation,
                                      quarantine, audit

  Cross-tenant exposure               Tenant-scoped repositories, RBAC,
                                      tests, optional RLS

  Duplicate job execution             Idempotency, unique constraints,
                                      leases

  Lost queue event                    Transactional outbox

  Marketplace API changes             Versioned adapters and contract
                                      tests

  Uncontrolled AI cost                Quotas, caching, model routing,
                                      budgets

  Large-file exhaustion               Streaming, file limits, bounded
                                      batches

  Incorrect margin                    Finance-approved deterministic
                                      formulas
  -----------------------------------------------------------------------

------------------------------------------------------------------------

# 16. Open Questions to Validate with the Business

1.  Which supplier formats and source systems are actually used?
2.  What are typical and maximum import sizes?
3.  Are supplier SKUs unique per supplier, tenant, or globally?
4.  Which identifiers are reliable and available?
5.  Which product categories are in scope first?
6.  Which marketplace channels are required initially?
7.  What are channel-specific listing and image requirements?
8.  Which fields may be auto-accepted and which require review?
9.  What are audit and data-retention requirements?
10. How are supplier price and availability updates received?
11. What tenant-isolation and data-residency constraints apply?
12. What are baseline processing time, error rate, and operating cost?
13. Which AI providers and data-processing terms are approved?
14. What service-level objectives apply to imports and publishing?

------------------------------------------------------------------------

# 17. Interview Discussion Guide

### Why use a queue?

Imports can take minutes and should not hold HTTP requests open. A queue
decouples request handling from processing and enables retries and
independent worker scaling.

### Why separate canonical products and supplier offers?

Product identity and supplier commercial terms are different concepts.
Multiple suppliers can offer the same product at different prices and
availability.

### Why not let an LLM process the whole file?

LLMs are not substitutes for parsers, databases, validation, or
deterministic calculations. Use AI where language understanding adds
value.

### How do you prevent duplicate processing?

Use idempotency keys, unique constraints, deterministic record
identities, safe upserts, and worker-side duplicate checks.

### How do you handle uncertain matches?

Retrieve candidates, combine multiple signals, apply calibrated
thresholds, and route ambiguous or high-risk matches to a reviewer.

### How do you prevent hallucinations?

Require evidence, use structured output, validate against source data
and business rules, store provenance, and review unsupported claims.

### Why a modular monolith?

It is easier to build and operate initially. Workers can scale
separately. Services can be extracted later when a real scaling or
ownership boundary appears.

### How do you prove business value?

Compare measured pre/post processing time, error rates, review effort,
throughput, publishing success, and cost per accepted product.

------------------------------------------------------------------------

# 18. Suggested Repository Structure

``` text
catalogue-intelligence/
├── apps/
│   └── api/
│       ├── app/
│       │   ├── api/
│       │   ├── core/
│       │   ├── db/
│       │   ├── models/
│       │   ├── repositories/
│       │   ├── schemas/
│       │   ├── services/
│       │   └── main.py
│       └── tests/
├── workers/
│   ├── import_worker/
│   ├── catalogue_worker/
│   └── publishing_worker/
├── frontend/
│   └── web/
├── packages/
│   ├── contracts/
│   └── shared/
├── infra/
│   ├── docker/
│   ├── terraform/
│   └── monitoring/
├── docs/
│   ├── product-requirements.md
│   ├── architecture.md
│   ├── data-model.md
│   └── runbooks/
├── docker-compose.yml
├── .env.example
├── Makefile
└── README.md
```

Keep domain logic in services/domain modules, not route handlers. Keep
external systems behind adapters so they can be mocked in tests.

------------------------------------------------------------------------

# 19. Final Architecture Principles

1.  Preserve raw supplier input; never destroy the source of truth.
2.  Separate canonical product identity from supplier offers.
3.  Make imports asynchronous and workers idempotent.
4.  Apply deterministic validation before and after AI.
5.  Treat AI output as a suggestion until policy accepts it.
6.  Preserve evidence and provenance for important transformations.
7.  Use human review for ambiguity and high-risk decisions.
8.  Enforce tenant isolation at every data-access boundary.
9.  Design retries, observability, and auditability from the beginning.
10. Start with a modular monolith and extract services only when
    justified.
11. Measure business outcomes instead of assuming AI creates value.
12. Validate assumptions with business stakeholders before production.

------------------------------------------------------------------------

**End of technical specification.**
