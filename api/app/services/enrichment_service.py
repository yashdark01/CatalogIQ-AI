"""Service orchestrating AI enrichment, deduplication, canonical creation, and review routing."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.ai.embeddings import EMBEDDING_VERSION, embed_product_text_with_meta, get_active_embedding_model_tag
from app.ai.graph import PROMPT_VERSION, SCHEMA_VERSION, route_product, run_enrichment
from app.ai.providers import resolve_provider_and_model
from app.core.db import AsyncSessionLocal
from app.core.metrics import LLM_ESTIMATED_COST_USD_TOTAL
from app.core.queue import publish_import_event
from app.models import (
    CanonicalProduct,
    EnrichmentRun,
    ImportJob,
    ProductIdentifier,
    ProductMatch,
    ReviewTask,
    SupplierOffer,
    SupplierProduct,
    Tenant,
)
from app.services.matching import ALGORITHM_VERSION, match_supplier_product_detailed

logger = logging.getLogger("catalogiq.enrich")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _input_hash(raw_data: dict[str, Any], norm_data: dict[str, Any]) -> str:
    payload = json.dumps({"raw": raw_data, "norm": norm_data}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def enrich_import_job(
    import_id: str,
    provider: str | None = None,
    model: str | None = None,
    session_factory: async_sessionmaker | None = None,
    llm: BaseChatModel | None = None,
    lease_lost: asyncio.Event | None = None,
) -> dict[str, int]:
    """Run LangGraph AI enrichment + matching for all VALID/REVIEW rows of an import job."""
    Session = session_factory or AsyncSessionLocal
    prov, mod = resolve_provider_and_model(provider, model)
    model_id = f"{prov}/{mod}"

    stats = {"enriched": 0, "matched": 0, "created": 0, "review_tasks": 0}

    cached_results: dict[str, dict[str, Any]] = {}
    uncached_inputs: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
    job_snapshot: dict[str, Any] = {}

    # Phase A: Short DB transaction to load products & check cache (no DB session held during LLM calls)
    async with Session() as db:
        job_res = await db.execute(select(ImportJob).where(ImportJob.id == import_id))
        job = job_res.scalar_one_or_none()
        if job is None:
            return stats

        job_snapshot = {
            "tenant_id": job.tenant_id,
            "supplier_id": job.supplier_id,
            "status": job.status,
            "total_rows": job.total_rows,
            "processed_rows": job.processed_rows,
            "valid_rows": job.valid_rows,
            "review_rows": job.review_rows,
            "failed_rows": job.failed_rows,
        }

        rows_res = await db.execute(
            select(SupplierProduct)
            .where(
                SupplierProduct.import_job_id == import_id,
                SupplierProduct.tenant_id == job.tenant_id,
                SupplierProduct.status.in_(["VALID", "REVIEW"]),
            )
            .order_by(SupplierProduct.created_at.asc(), SupplierProduct.id.asc())
        )
        products = rows_res.scalars().all()
        product_ids = [sp.id for sp in products]

        for sp in products:
            norm = sp.normalized_data or {}
            raw = sp.raw_data or {}
            in_hash = _input_hash(raw, norm)
            cached_res = await db.execute(
                select(EnrichmentRun)
                .where(
                    EnrichmentRun.tenant_id == job.tenant_id,
                    EnrichmentRun.input_hash == in_hash,
                    EnrichmentRun.model_name == model_id,
                    EnrichmentRun.prompt_version == PROMPT_VERSION,
                    EnrichmentRun.schema_version == SCHEMA_VERSION,
                    EnrichmentRun.status == "COMPLETED",
                )
                .limit(1)
            )
            cached = cached_res.scalar_one_or_none()
            if cached is not None:
                cached_results[sp.id] = cached.output
            else:
                uncached_inputs.append((sp.id, in_hash, raw, norm))

        if uncached_inputs:
            tenant = (
                await db.execute(select(Tenant).where(Tenant.id == job.tenant_id))
            ).scalar_one_or_none()
            if tenant and tenant.ai_monthly_budget_usd is not None:
                month_start = _now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
                month_runs = (
                    await db.execute(
                        select(EnrichmentRun.output).where(
                            EnrichmentRun.tenant_id == job.tenant_id,
                            EnrichmentRun.created_at >= month_start,
                        )
                    )
                ).scalars().all()
                spent_tokens = sum(
                    int(((o or {}).get("token_usage") or {}).get("total_tokens") or 0)
                    for o in month_runs
                )
                spent_usd = (spent_tokens / 1_000_000) * 0.59
                if spent_usd >= float(tenant.ai_monthly_budget_usd):
                    raise RuntimeError(
                        f"Tenant monthly AI budget (${float(tenant.ai_monthly_budget_usd):.2f}) exceeded"
                    )

    if not job_snapshot:
        return stats

    await publish_import_event(
        import_id,
        {
            "step": "ENRICHING_PRODUCTS",
            "status": job_snapshot["status"],
            "message": f"Starting AI enrichment ({model_id}) on {len(product_ids)} products…",
            "total_rows": job_snapshot["total_rows"],
            "processed_rows": job_snapshot["processed_rows"],
            "valid_rows": job_snapshot["valid_rows"],
            "review_rows": job_snapshot["review_rows"],
            "failed_rows": job_snapshot["failed_rows"],
        },
    )

    # Phase B: Execute LLM calls outside any open DB transaction
    sem = asyncio.Semaphore(5)

    async def _run_one(sp_id: str, raw: dict[str, Any], norm: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if lease_lost is not None and lease_lost.is_set():
            raise RuntimeError("Worker lease lost during AI enrichment")
        async with sem:
            if lease_lost is not None and lease_lost.is_set():
                raise RuntimeError("Worker lease lost during AI enrichment")
            res = await run_enrichment(
                raw_data=raw,
                normalized_data=norm,
                provider=prov,
                model=mod,
                llm=llm,
            )
            return sp_id, res

    if uncached_inputs:
        fresh_pairs = await asyncio.gather(
            *[_run_one(sp_id, raw, norm) for sp_id, _h, raw, norm in uncached_inputs]
        )
        fresh_map = dict(fresh_pairs)
    else:
        fresh_map = {}

    uncached_hashes = {sp_id: h for sp_id, h, _r, _n in uncached_inputs}

    # Phase C: Reopen DB session to persist EnrichmentRun, ProductMatch, CanonicalProduct, SupplierOffer, ReviewTask
    async with Session() as db:
        job_res = await db.execute(select(ImportJob).where(ImportJob.id == import_id))
        job = job_res.scalar_one_or_none()
        if job is None:
            return stats
        rows_res = await db.execute(
            select(SupplierProduct)
            .where(
                SupplierProduct.import_job_id == import_id,
                SupplierProduct.tenant_id == job.tenant_id,
                SupplierProduct.status.in_(["VALID", "REVIEW"]),
            )
            .order_by(SupplierProduct.created_at.asc(), SupplierProduct.id.asc())
        )
        products = rows_res.scalars().all()

        for idx, sp in enumerate(products, start=1):
            if lease_lost is not None and lease_lost.is_set():
                raise RuntimeError("Worker lease lost while persisting enrichment")
            norm = sp.normalized_data or {}
            raw = sp.raw_data or {}
            offer_supplier_id = sp.supplier_id or job.supplier_id
            if offer_supplier_id is None:
                continue

            if sp.id in cached_results:
                enrich_result = cached_results[sp.id]
            elif sp.id in fresh_map:
                enrich_result = fresh_map[sp.id]
                run_status = "FAILED" if enrich_result.get("llm_error") else "COMPLETED"
                tok = (enrich_result.get("token_usage") or {}).get("total_tokens", 0)
                if tok:
                    LLM_ESTIMATED_COST_USD_TOTAL.labels(job.tenant_id, prov, mod).inc(
                        round((int(tok) / 1_000_000) * 0.59, 6)
                    )
                db.add(
                    EnrichmentRun(
                        tenant_id=job.tenant_id,
                        supplier_product_id=sp.id,
                        model_name=model_id,
                        prompt_version=PROMPT_VERSION,
                        schema_version=SCHEMA_VERSION,
                        embedding_model=get_active_embedding_model_tag(),
                        matching_algorithm_version=ALGORITHM_VERSION,
                        input_hash=uncached_hashes[sp.id],
                        output=enrich_result,
                        status=run_status,
                    )
                )
            else:
                continue

            stats["enriched"] += 1
            validated_out = enrich_result.get("validated_output") or {}
            quality_score = int(enrich_result.get("quality_score") or 0)
            has_unsupported = bool(enrich_result.get("has_unsupported_ai_claim"))
            has_warnings = bool(validated_out.get("warnings"))

            brand = norm.get("brand") or (validated_out.get("brand") or {}).get("value")
            model_num = (validated_out.get("model_number") or {}).get("value")
            cat_raw = validated_out.get("category_path")
            category_path = cat_raw.get("value") if isinstance(cat_raw, dict) else cat_raw
            merged_attrs = dict(norm.get("attributes") or {})
            for k, v in (validated_out.get("extracted_attributes") or {}).items():
                if isinstance(v, dict) and v.get("value") is not None:
                    merged_attrs[k] = v["value"]

            # Stage: Product Matching & Deduplication
            cand_id, score, match_decision, evidence, feature_scores = await match_supplier_product_detailed(
                db=db,
                tenant_id=job.tenant_id,
                title=norm.get("title") or sp.supplier_sku or "Untitled",
                brand=brand,
                model_number=model_num,
                barcode=norm.get("barcode"),
                attributes=merged_attrs,
            )

            await db.execute(
                update(ProductMatch)
                .where(
                    ProductMatch.tenant_id == job.tenant_id,
                    ProductMatch.supplier_product_id == sp.id,
                    ProductMatch.is_current.is_(True),
                )
                .values(is_current=False)
            )
            db.add(
                ProductMatch(
                    tenant_id=job.tenant_id,
                    supplier_product_id=sp.id,
                    canonical_product_id=cand_id,
                    score=Decimal(str(score)),
                    decision=match_decision,
                    evidence=evidence,
                    feature_scores=feature_scores,
                    is_current=True,
                    algorithm_version=ALGORITHM_VERSION,
                )
            )

            policy_status = route_product(
                quality_score=quality_score,
                has_unsupported_ai_claim=has_unsupported,
                has_warnings=has_warnings,
                row_status=sp.status,
            )

            # Check if SupplierOffer already links a canonical product (idempotent re-enrich)
            existing_offer = (
                await db.execute(
                    select(SupplierOffer).where(
                        SupplierOffer.supplier_id == offer_supplier_id,
                        SupplierOffer.supplier_product_id == sp.id,
                    )
                )
            ).scalar_one_or_none()

            canonical_id: str | None = None
            if match_decision == "AUTO_MATCH" and cand_id is not None:
                canonical_id = cand_id
                stats["matched"] += 1
            elif match_decision == "NEW_PRODUCT":
                if existing_offer is not None and existing_offer.canonical_product_id is not None:
                    canonical_id = existing_offer.canonical_product_id
                else:
                    canon_title = norm.get("title") or sp.supplier_sku or "Untitled"
                    canon_vec, canon_embed_model = await embed_product_text_with_meta(
                        canon_title,
                        brand=brand,
                        model=model_num,
                        attributes=merged_attrs,
                    )
                    canon = CanonicalProduct(
                        tenant_id=job.tenant_id,
                        canonical_title=canon_title,
                        brand=brand,
                        model=model_num,
                        description=norm.get("description"),
                        category_path=category_path,
                        attributes=merged_attrs,
                        embedding=canon_vec,
                        embedding_model=canon_embed_model,
                        embedding_version=EMBEDDING_VERSION,
                        quality_score=quality_score,
                        status=policy_status,
                    )
                    db.add(canon)
                    await db.flush()
                    canonical_id = canon.id
                    stats["created"] += 1

                    if norm.get("barcode"):
                        id_stmt = pg_insert(ProductIdentifier).values(
                            id=str(__import__("uuid").uuid4()),
                            tenant_id=job.tenant_id,
                            canonical_product_id=canon.id,
                            identifier_type="BARCODE",
                            identifier_value=str(norm["barcode"]),
                            created_at=_now(),
                        ).on_conflict_do_nothing(constraint="uq_tenant_identifier")
                        await db.execute(id_stmt)

            # Upsert SupplierOffer (linked if canonical_id resolved, or pending review)
            price_val = Decimal(str(norm["price"])) if norm.get("price") is not None else None
            offer_stmt = pg_insert(SupplierOffer).values(
                id=str(__import__("uuid").uuid4()),
                tenant_id=job.tenant_id,
                supplier_id=offer_supplier_id,
                supplier_product_id=sp.id,
                canonical_product_id=canonical_id,
                supplier_sku=sp.supplier_sku,
                price=price_val,
                currency=norm.get("currency"),
                availability="IN_STOCK",
                updated_at=_now(),
            ).on_conflict_do_update(
                constraint="uq_offer_supplier_product",
                set_={
                    "canonical_product_id": canonical_id,
                    "price": price_val,
                    "currency": norm.get("currency"),
                    "updated_at": _now(),
                },
            )
            await db.execute(offer_stmt)

            # Create or update ReviewTask idempotently when policy or match requires human review
            if match_decision == "REVIEW" or policy_status == "NEEDS_REVIEW":
                reasons = []
                if match_decision == "REVIEW":
                    reasons.append(f"Ambiguous match (score {score:.2f})")
                if policy_status == "NEEDS_REVIEW":
                    reasons.append(f"Quality score {quality_score}/100 or warnings")
                reason_str = "; ".join(reasons)
                existing_rt = (
                    await db.execute(
                        select(ReviewTask).where(
                            ReviewTask.tenant_id == job.tenant_id,
                            ReviewTask.supplier_product_id == sp.id,
                            ReviewTask.status == "PENDING",
                        )
                    )
                ).scalar_one_or_none()
                if existing_rt is not None:
                    existing_rt.canonical_product_id = canonical_id or cand_id
                    existing_rt.reason = reason_str
                else:
                    db.add(
                        ReviewTask(
                            tenant_id=job.tenant_id,
                            supplier_product_id=sp.id,
                            canonical_product_id=canonical_id or cand_id,
                            status="PENDING",
                            reason=reason_str,
                        )
                    )
                    stats["review_tasks"] += 1

            await db.commit()

            logger.info(
                "\n┌─ [ENRICH %s] Row %d/%d SKU=%s (%s)\n│  Match: %s (score=%.2f) | Quality: %d/100 (%s)\n│  AI Output: %s\n└─",
                import_id[:8],
                idx,
                len(products),
                sp.supplier_sku,
                model_id,
                match_decision,
                score,
                quality_score,
                policy_status,
                json.dumps(validated_out, indent=2, ensure_ascii=False),
            )

            if idx % 10 == 0 or idx == len(products):
                await publish_import_event(
                    import_id,
                    {
                        "step": "ENRICHING_PRODUCTS",
                        "status": job.status,
                        "message": f"Enriched & matched {idx}/{len(products)} products ({model_id}).",
                        "total_rows": job.total_rows,
                        "processed_rows": job.processed_rows,
                        "valid_rows": job.valid_rows,
                        "review_rows": job.review_rows,
                        "failed_rows": job.failed_rows,
                    },
                )

        await publish_import_event(
            import_id,
            {
                "step": "ENRICHMENT_COMPLETED",
                "status": job.status,
                "message": (
                    f"AI enrichment finished ({model_id}): "
                    f"{stats['created']} new products, {stats['matched']} matched, "
                    f"{stats['review_tasks']} review tasks."
                ),
                "total_rows": job.total_rows,
                "processed_rows": job.processed_rows,
                "valid_rows": job.valid_rows,
                "review_rows": job.review_rows,
                "failed_rows": job.failed_rows,
            },
        )

    return stats
