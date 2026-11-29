# CatalogIQ AI — Intelligent Schema Mapping Engine

**Technical Design & Implementation Specification**  
**Version:** 1.0  
**Date:** 29 November 2026  
**Status:** Proposed implementation

---

## 1. Executive Summary

CatalogIQ AI should support supplier files whose column names and structures differ from the platform's canonical product schema.

The **Intelligent Schema Mapping Engine** analyses an uploaded CSV, XLSX, or JSON file and recommends mappings from supplier fields to canonical fields. It combines:

1. Deterministic aliases and exact matches.
2. Data profiling and type inference.
3. Semantic similarity and optional LLM reasoning.
4. Deterministic validation and ambiguity checks.
5. Human approval and reusable supplier-specific mapping profiles.

The LLM must recommend mappings, not silently control data ingestion. Every proposed mapping must pass validation and follow an explicit approval policy.

### Example

| Supplier field | Canonical field |
|---|---|
| `product_name` | `title` |
| `manufacturer_name` | `brand` |
| `barcode_number` | `gtin` |
| `selling_price` | `price` |
| `available_qty` | `stock_quantity` |
| `item_ref` | `supplier_sku` |

This design addresses the import failure where a file contains `product_name` but the validation layer expects `title`.

---

## 2. Goals and Non-goals

### Goals

- Accept different supplier naming conventions.
- Suggest mappings using field names and representative values.
- Detect missing, ambiguous, conflicting, and incompatible mappings.
- Explain why a mapping was suggested.
- Let users review, edit, approve, and save mappings.
- Reuse approved mappings for future imports from the same supplier.
- Detect supplier schema drift.
- Keep the import pipeline deterministic and auditable.
- Avoid exposing one supplier's mapping profiles to another supplier.

### Non-goals for the first release

- Automatically infer every possible business meaning from arbitrary files.
- Let an LLM execute SQL or modify database schemas.
- Allow the LLM to bypass validation or authorization.
- Automatically combine multiple source columns without an explicit transformation.
- Treat model-generated confidence as a calibrated probability.

---

## 3. High-Level Architecture

```text
Supplier uploads CSV / XLSX / JSON
                |
                v
       File storage and import job
                |
                v
         File profiling engine
  - inspect headers
  - sample values
  - infer types
  - measure null/unique ratios
                |
                v
       Intelligent mapping engine
                |
       +--------+---------+
       |        |         |
       v        v         v
   Aliases   Semantic    LLM
   / exact   matching   fallback
       |        |         |
       +--------+---------+
                |
                v
       Mapping validation engine
  - canonical target exists
  - source field exists
  - type compatibility
  - duplicate target detection
  - required field checks
  - ambiguity checks
                |
                v
        Human review interface
                |
                v
       Approved mapping profile
                |
                v
       Normalisation and validation
                |
                v
       Existing catalogue pipeline
```

### Architectural principle

Use the least expensive and most deterministic method first. Invoke an LLM only for fields that remain unresolved or ambiguous after deterministic and semantic matching.

---

## 4. Canonical Product Schema

Create one canonical schema that represents the internal product record. The mapping engine should map supplier fields into this schema rather than directly into database columns.

A suggested first version:

| Canonical field | Type | Required | Description |
|---|---|---:|---|
| `title` | string | Yes | Product display name |
| `supplier_sku` | string | Yes* | Supplier's product identifier |
| `brand` | string | No | Product brand or manufacturer |
| `mpn` | string | No | Manufacturer part number |
| `gtin` | string | No | Global Trade Item Number |
| `category` | string | No | Supplier or mapped category |
| `description` | string | No | Product description |
| `price` | decimal | No | Price; currency must be known |
| `currency` | string | No | ISO currency code |
| `stock_quantity` | integer | No | Available inventory quantity |
| `weight` | decimal | No | Weight; unit must be known |
| `weight_unit` | string | No | g, kg, lb, etc. |
| `image_url` | string | No | Product image URL |
| `color` | string | No | Product colour |
| `size` | string | No | Product size or dimensions |
| `material` | string | No | Product material |

\* Whether `supplier_sku` is required depends on the product onboarding policy. Do not assume every supplier has a SKU.

Canonical fields should have metadata:

- Field name and description.
- Data type.
- Required/optional status.
- Accepted formats and units.
- Validation rules.
- Whether multiple source fields can contribute.
- Whether transformation is permitted.
- Sensitivity and tenant visibility where relevant.

Keep schema metadata versioned. A mapping profile created against one schema version must be checked before use with a newer version.

---

## 5. Mapping Pipeline

### Stage 1 — File profiling

Before mapping, inspect the file safely.

Collect:

- Original filename and file type.
- Sheet name, where applicable.
- Source column names.
- A bounded sample of representative values.
- Inferred data type.
- Null ratio.
- Unique-value ratio.
- Approximate value lengths.
- Example formats and patterns.
- File and row limits.

Do not send an entire supplier file to an LLM. Send only the minimum necessary schema information and a small, privacy-reviewed sample.

### Stage 2 — Header normalisation

Normalise header strings before comparing them:

- Trim whitespace.
- Convert to lowercase for matching.
- Normalise spaces and punctuation.
- Preserve the original header for display and audit.
- Do not silently collapse distinct headers into the same normalised name.

If two source headers normalise to the same key, report a collision and require resolution rather than overwriting one.

### Stage 3 — Deterministic alias matching

Use a curated alias dictionary for common supplier naming conventions (`product_name` -> `title`, `manufacturer_name` -> `brand`, `barcode_number` -> `gtin`, `selling_price` -> `price`, `available_qty` -> `stock_quantity`, etc.).

### Stage 4 — Semantic matching

For unresolved fields, compare header tokens, canonical field name/description, sample values, inferred data type, and value patterns.

### Stage 5 — LLM fallback

Use an LLM only when deterministic and semantic methods do not produce a safe mapping. The model receives canonical schema definitions, unresolved source headers, inferred types/stats, and a small redacted sample of values, returning structured suggestions validated by Pydantic.

---

## 6. Mapping Decision Policy

| Condition | Action |
|---|---|
| Exact canonical header match and valid type | Auto-suggest; apply only if product policy permits |
| Unique, curated alias and compatible type | Auto-suggest; validate |
| Strong semantic match with no competing target | Human confirmation initially |
| LLM-only suggestion | Human confirmation |
| Low confidence | Manual mapping |
| Two source fields compete for one target | Resolve explicitly |
| One source field could map to multiple targets | Require review |
| Incompatible data type | Reject suggestion or require transformation |
| Required canonical field missing | Block import or request manual mapping |

Initial confidence bands: `0.95–1.00` high-confidence suggestion, `0.80–0.94` review suggested, `< 0.80` manual mapping.

---

## 7. Validation Rules & 8. Human Review Experience

- Structural validation (source exists, target exists, no duplicate targets, required `title` mapped).
- Type validation (`string`, `decimal`, `integer`, `url`, `gtin`, `currency`, `weight` — never parse GTIN/SKU as integers).
- 6-step horizontal UI flow: `1 Upload -> 2 Preprocessing -> 3 AutoMapping -> 4 Cleanup -> 5 Review -> 6 Submit`.

---

## 9. Supplier Mapping Profiles & Schema Drift

Before reusing a saved profile:
1. Compare incoming headers with the saved `source_schema`.
2. Detect added, removed, renamed, or type-changed columns.
3. Reuse only mappings that remain valid.
4. Flag changed or ambiguous mappings for review.
5. Record which `profile_version` was used for the import.
