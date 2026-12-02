"""Multi-stage Hybrid Product Matching: Exact ID + Lexical + Semantic Vector RRF (Layer 6)."""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import case, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.embeddings import cosine_similarity, embed_product_text
from app.core.metrics import MATCH_DECISIONS_TOTAL
from app.models import CanonicalProduct, ProductIdentifier

ALGORITHM_VERSION = "2.0"
VARIANT_KEYS = ("size", "colour", "color", "capacity", "voltage", "pack_quantity")
_RRF_K = 60


def _tokens(text: str | None) -> set[str]:
    if not text:
        return set()
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _title_similarity(t1: str | None, t2: str | None) -> float:
    if not t1 or not t2:
        return 0.0
    jacc = _jaccard(_tokens(t1), _tokens(t2))
    seq = SequenceMatcher(None, t1.strip().lower(), t2.strip().lower()).ratio()
    return round(0.6 * jacc + 0.4 * seq, 4)


def _has_variant_conflict(incoming_attrs: dict[str, Any], cand_attrs: dict[str, Any]) -> bool:
    for key in VARIANT_KEYS:
        v1 = incoming_attrs.get(key)
        v2 = cand_attrs.get(key)
        if isinstance(v1, dict):
            v1 = v1.get("value")
        if isinstance(v2, dict):
            v2 = v2.get("value")
        if v1 is not None and v2 is not None and str(v1).strip().lower() != str(v2).strip().lower():
            return True
    return False


def score_candidate(features: dict[str, float]) -> float:
    if features.get("identifier", 0.0) > 0.0:
        weights = {
            "identifier": 0.35,
            "brand": 0.15,
            "model": 0.20,
            "title": 0.15,
            "attributes": 0.15,
        }
    else:
        # Stage B/C (Hybrid Lexical + Semantic): weights sum to 1.0
        weights = {
            "brand": 0.20,
            "model": 0.20,
            "title": 0.25,
            "vector": 0.25,
            "attributes": 0.10,
        }
    score = sum(weights[k] * features.get(k, 0.0) for k in weights)
    return round(max(0.0, min(score, 1.0)), 4)


async def match_supplier_product(
    db: AsyncSession,
    tenant_id: str,
    title: str,
    brand: str | None,
    model_number: str | None,
    barcode: str | None,
    attributes: dict[str, Any],
) -> tuple[str | None, float, str, list[str]]:
    """
    Match an incoming supplier product against tenant's canonical_products.

    Returns:
        (canonical_product_id, score, decision, evidence)
        decision is one of: 'AUTO_MATCH', 'REVIEW', 'NEW_PRODUCT'.
    """
    # Stage A: Exact identifier match (barcode)
    if barcode:
        id_res = await db.execute(
            select(ProductIdentifier).where(
                ProductIdentifier.tenant_id == tenant_id,
                ProductIdentifier.identifier_value == barcode,
            )
        )
        ident = id_res.scalar_one_or_none()
        if ident is not None:
            cand_res = await db.execute(
                select(CanonicalProduct).where(CanonicalProduct.id == ident.canonical_product_id)
            )
            cand = cand_res.scalar_one_or_none()
            if cand is not None:
                if _has_variant_conflict(attributes, cand.attributes or {}):
                    return (
                        cand.id,
                        0.85,
                        "REVIEW",
                        ["Exact barcode matches", "Variant attribute differs — review required"],
                    )
                return (cand.id, 1.0, "AUTO_MATCH", ["Exact barcode identifier match"])

    # Stage B: Hybrid Candidate Retrieval (Lexical + Semantic Vector + RRF Fusion)
    CANDIDATE_LIMIT = 150
    title_toks = _tokens(title)
    top_toks = sorted((t for t in title_toks if len(t) >= 3), key=len, reverse=True)[:6]
    filters = []
    score_terms = []
    if brand and brand.strip():
        cond = CanonicalProduct.brand.ilike(brand.strip())
        filters.append(cond)
        score_terms.append(case((cond, 5), else_=0))
    if model_number and model_number.strip():
        cond = CanonicalProduct.model.ilike(model_number.strip())
        filters.append(cond)
        score_terms.append(case((cond, 10), else_=0))
    for tok in top_toks:
        cond = CanonicalProduct.canonical_title.ilike(f"%{tok}%")
        filters.append(cond)
        score_terms.append(case((cond, 2), else_=0))

    lexical_cands: list[CanonicalProduct] = []
    if filters:
        relevance = sum(score_terms[1:], score_terms[0]) if len(score_terms) > 1 else score_terms[0]
        stmt = (
            select(CanonicalProduct)
            .where(CanonicalProduct.tenant_id == tenant_id, or_(*filters))
            .order_by(relevance.desc(), CanonicalProduct.updated_at.desc())
            .limit(CANDIDATE_LIMIT)
        )
        lexical_cands = list((await db.execute(stmt)).scalars().all())
    if not lexical_cands:
        broad_toks = sorted((t for t in title_toks if len(t) >= 2), key=len, reverse=True)[:4]
        if broad_toks:
            broad_filters = [CanonicalProduct.canonical_title.ilike(f"%{tok}%") for tok in broad_toks]
            stmt = (
                select(CanonicalProduct)
                .where(CanonicalProduct.tenant_id == tenant_id, or_(*broad_filters))
                .order_by(CanonicalProduct.updated_at.desc())
                .limit(CANDIDATE_LIMIT)
            )
            lexical_cands = list((await db.execute(stmt)).scalars().all())

    query_vec = await embed_product_text(title, brand=brand, model=model_number, attributes=attributes)
    vector_cands: list[CanonicalProduct] = []
    try:
        if hasattr(CanonicalProduct.embedding, "cosine_distance"):
            vec_stmt = (
                select(CanonicalProduct)
                .where(
                    CanonicalProduct.tenant_id == tenant_id,
                    CanonicalProduct.embedding.is_not(None),
                )
                .order_by(CanonicalProduct.embedding.cosine_distance(query_vec))
                .limit(CANDIDATE_LIMIT)
            )
            vector_cands = list((await db.execute(vec_stmt)).scalars().all())
    except Exception:
        vector_cands = []

    if not vector_cands:
        # Fallback when pgvector extension/embeddings aren't populated: rank recent tenant candidates
        fb_stmt = (
            select(CanonicalProduct)
            .where(CanonicalProduct.tenant_id == tenant_id)
            .order_by(CanonicalProduct.updated_at.desc())
            .limit(CANDIDATE_LIMIT)
        )
        vector_cands = list((await db.execute(fb_stmt)).scalars().all())

    # Reciprocal Rank Fusion (RRF) over lexical + semantic candidate lists
    rrf_scores: dict[str, float] = {}
    cand_by_id: dict[str, CanonicalProduct] = {}
    for rank, cand in enumerate(lexical_cands, start=1):
        cand_by_id[cand.id] = cand
        rrf_scores[cand.id] = rrf_scores.get(cand.id, 0.0) + (1.0 / (_RRF_K + rank))
    for rank, cand in enumerate(vector_cands, start=1):
        cand_by_id[cand.id] = cand
        rrf_scores[cand.id] = rrf_scores.get(cand.id, 0.0) + (1.0 / (_RRF_K + rank))

    cands = [
        cand_by_id[cid]
        for cid, _ in sorted(rrf_scores.items(), key=lambda kv: kv[1], reverse=True)[:CANDIDATE_LIMIT]
    ]
    if not cands:
        return (None, 0.0, "NEW_PRODUCT", ["No matching canonical candidates in tenant"])

    best_cand: CanonicalProduct | None = None
    best_score = 0.0
    best_evidence: list[str] = []
    variant_conflict = False

    attr_keys = set(attributes.keys())

    for cand in cands:
        ev: list[str] = []
        brand_match = (
            1.0
            if (brand and cand.brand and brand.strip().lower() == cand.brand.strip().lower())
            else 0.0
        )
        if brand_match:
            ev.append("Brand matches")

        model_match = (
            1.0
            if (
                model_number
                and cand.model
                and model_number.strip().lower() == cand.model.strip().lower()
            )
            else 0.0
        )
        if model_match:
            ev.append("Model identifier matches")

        title_sim = _title_similarity(title, cand.canonical_title)
        if title_sim >= 0.55:
            ev.append(f"Title similarity {title_sim:.2f}")

        cand_vec = list(cand.embedding) if cand.embedding is not None else None
        if cand_vec is None:
            cand_vec = await embed_product_text(
                cand.canonical_title,
                brand=cand.brand,
                model=cand.model,
                attributes=cand.attributes or {},
            )
        vector_sim = cosine_similarity(query_vec, cand_vec)
        if vector_sim >= 0.70:
            ev.append(f"Semantic similarity {vector_sim:.2f}")

        cand_attr_keys = set((cand.attributes or {}).keys())
        attr_sim = _jaccard(attr_keys, cand_attr_keys) if (attr_keys and cand_attr_keys) else 0.0

        s = score_candidate(
            {
                "identifier": 0.0,
                "brand": brand_match,
                "model": model_match,
                "title": title_sim,
                "vector": vector_sim,
                "attributes": attr_sim,
            }
        )
        # Boost when brand + model + high title agree; without model match, cap boost in REVIEW range
        if brand_match and model_match and title_sim >= 0.7:
            s = max(s, 0.95)
        elif brand_match and vector_sim >= 0.90:
            s = max(s, 0.85)

        if s > best_score:
            best_score = s
            best_cand = cand
            best_evidence = ev
            variant_conflict = _has_variant_conflict(attributes, cand.attributes or {})

    if best_cand is None or best_score < 0.60:
        MATCH_DECISIONS_TOTAL.labels("NEW_PRODUCT").inc()
        return (None, best_score, "NEW_PRODUCT", best_evidence or ["Below match threshold"])

    if variant_conflict:
        best_evidence.append("Variant attribute differs — cannot auto-merge")
        MATCH_DECISIONS_TOTAL.labels("REVIEW").inc()
        return (best_cand.id, min(best_score, 0.90), "REVIEW", best_evidence)

    if best_score >= 0.90:
        MATCH_DECISIONS_TOTAL.labels("AUTO_MATCH").inc()
        return (best_cand.id, best_score, "AUTO_MATCH", best_evidence)

    MATCH_DECISIONS_TOTAL.labels("REVIEW").inc()
    return (best_cand.id, best_score, "REVIEW", best_evidence)
