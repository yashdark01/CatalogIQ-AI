"""Multi-stage Hybrid Product Matching: Exact ID + Lexical + Semantic Vector RRF (Layer 6)."""
from __future__ import annotations

import logging
import re
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import case, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.embeddings import (
    build_product_embedding_text,
    cosine_similarity,
    embed_product_text_with_meta,
    embed_texts_batch_with_meta,
)
from app.core.metrics import MATCH_DECISIONS_TOTAL, MATCH_VECTOR_FALLBACK_TOTAL
from app.models import CanonicalProduct, ProductIdentifier

logger = logging.getLogger("catalogiq.matching")

ALGORITHM_VERSION = "3.0"
VARIANT_KEYS = (
    "size",
    "colour",
    "color",
    "capacity",
    "voltage",
    "wattage",
    "pack_quantity",
    "edition",
    "storage",
    "ram",
    "length",
    "weight",
)
_RRF_K = 60

_UNIT_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*(kg|kilograms?|g|grams?|mg|l|litres?|liters?|ml|millilitres?|v|volts?|w|watts?|m|meters?|metres?|cm|mm|pack|pcs|pieces?)\s*$",
    re.IGNORECASE,
)

_UNIT_SCALES: dict[str, tuple[str, float]] = {
    "mg": ("g", 0.001),
    "g": ("g", 1.0),
    "gram": ("g", 1.0),
    "grams": ("g", 1.0),
    "kg": ("g", 1000.0),
    "kilogram": ("g", 1000.0),
    "kilograms": ("g", 1000.0),
    "ml": ("ml", 1.0),
    "millilitre": ("ml", 1.0),
    "millilitres": ("ml", 1.0),
    "l": ("ml", 1000.0),
    "litre": ("ml", 1000.0),
    "litres": ("ml", 1000.0),
    "liter": ("ml", 1000.0),
    "liters": ("ml", 1000.0),
    "v": ("v", 1.0),
    "volt": ("v", 1.0),
    "volts": ("v", 1.0),
    "w": ("w", 1.0),
    "watt": ("w", 1.0),
    "watts": ("w", 1.0),
    "mm": ("mm", 1.0),
    "cm": ("mm", 10.0),
    "m": ("mm", 1000.0),
    "meter": ("mm", 1000.0),
    "meters": ("mm", 1000.0),
    "metre": ("mm", 1000.0),
    "metres": ("mm", 1000.0),
    "pack": ("pack", 1.0),
    "pcs": ("pack", 1.0),
    "piece": ("pack", 1.0),
    "pieces": ("pack", 1.0),
}


def normalize_attribute_value(val: Any) -> str:
    """Normalize common units (e.g., 1 kg == 1000 g, 750 ml == 0.75 L, 220 V == 220 volts)."""
    if isinstance(val, dict):
        val = val.get("value")
    if val is None:
        return ""
    s = str(val).strip().lower()
    m = _UNIT_RE.match(s)
    if m:
        num = float(m.group(1))
        unit = m.group(2).lower()
        if unit in _UNIT_SCALES:
            base_unit, scale = _UNIT_SCALES[unit]
            scaled = num * scale
            num_str = f"{scaled:g}"
            return f"{num_str}{base_unit}"
    return re.sub(r"\s+", " ", s)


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


def _attribute_similarity(incoming_attrs: dict[str, Any], cand_attrs: dict[str, Any]) -> float:
    """Compare attributes by (key, unit-normalized value), not just key overlap."""
    inc_norm = {
        str(k).strip().lower(): normalize_attribute_value(v)
        for k, v in (incoming_attrs or {}).items()
        if normalize_attribute_value(v)
    }
    cand_norm = {
        str(k).strip().lower(): normalize_attribute_value(v)
        for k, v in (cand_attrs or {}).items()
        if normalize_attribute_value(v)
    }
    if not inc_norm or not cand_norm:
        return 0.0
    all_keys = set(inc_norm) | set(cand_norm)
    matched = sum(1.0 for k in (set(inc_norm) & set(cand_norm)) if inc_norm[k] == cand_norm[k])
    return round(matched / len(all_keys), 4)


def _has_variant_conflict(incoming_attrs: dict[str, Any], cand_attrs: dict[str, Any]) -> bool:
    for key in VARIANT_KEYS:
        v1 = normalize_attribute_value(incoming_attrs.get(key))
        v2 = normalize_attribute_value(cand_attrs.get(key))
        if v1 and v2 and v1 != v2:
            return True
    return False


def score_candidate(features: dict[str, float], *, degraded_lexical_only: bool = False) -> float:
    if features.get("identifier", 0.0) > 0.0:
        weights = {
            "identifier": 0.35,
            "brand": 0.15,
            "model": 0.20,
            "title": 0.15,
            "attributes": 0.15,
        }
    elif degraded_lexical_only:
        # Redistribute vector weight proportionally across lexical signals when embedder unavailable
        weights = {
            "brand": 0.25,
            "model": 0.25,
            "title": 0.35,
            "attributes": 0.15,
        }
    else:
        weights = {
            "brand": 0.20,
            "model": 0.20,
            "title": 0.25,
            "vector": 0.25,
            "attributes": 0.10,
        }
    score = sum(weights[k] * features.get(k, 0.0) for k in weights)
    return round(max(0.0, min(score, 1.0)), 4)


async def match_supplier_product_detailed(
    db: AsyncSession,
    tenant_id: str,
    title: str,
    brand: str | None,
    model_number: str | None,
    barcode: str | None,
    attributes: dict[str, Any],
) -> tuple[str | None, float, str, list[str], dict[str, Any]]:
    """
    Match an incoming supplier product against tenant's canonical_products.

    Returns:
        (canonical_product_id, score, decision, evidence, feature_scores)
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
                feats = {"identifier": 1.0, "degraded_mode": False}
                if _has_variant_conflict(attributes, cand.attributes or {}):
                    MATCH_DECISIONS_TOTAL.labels("REVIEW").inc()
                    return (
                        cand.id,
                        0.85,
                        "REVIEW",
                        ["Exact barcode matches", "Variant attribute differs — review required"],
                        feats,
                    )
                MATCH_DECISIONS_TOTAL.labels("AUTO_MATCH").inc()
                return (cand.id, 1.0, "AUTO_MATCH", ["Exact barcode identifier match"], feats)

    # Stage B: Hybrid Candidate Retrieval (Lexical + Compatible Semantic Vector + RRF Fusion)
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

    query_vec, query_embed_model = await embed_product_text_with_meta(
        title, brand=brand, model=model_number, attributes=attributes
    )
    degraded_mode = query_vec is None
    if degraded_mode:
        MATCH_VECTOR_FALLBACK_TOTAL.labels("embedder_unavailable").inc()
        logger.warning("Matching degraded to lexical-only mode (embedder unavailable)")

    vector_cands: list[CanonicalProduct] = []
    if not degraded_mode and hasattr(CanonicalProduct.embedding, "cosine_distance"):
        try:
            vec_stmt = (
                select(CanonicalProduct)
                .where(
                    CanonicalProduct.tenant_id == tenant_id,
                    CanonicalProduct.embedding.is_not(None),
                    or_(
                        CanonicalProduct.embedding_model == query_embed_model,
                        CanonicalProduct.embedding_model.is_(None),
                    ),
                )
                .order_by(CanonicalProduct.embedding.cosine_distance(query_vec))
                .limit(CANDIDATE_LIMIT)
            )
            vector_cands = list((await db.execute(vec_stmt)).scalars().all())
        except SQLAlchemyError as exc:
            await db.rollback()
            MATCH_VECTOR_FALLBACK_TOTAL.labels("pgvector_query_error").inc()
            logger.warning("pgvector ANN query failed (%s); falling back to lexical retrieval.", exc)
            vector_cands = []
            degraded_mode = True

    if not vector_cands and not lexical_cands:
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
        MATCH_DECISIONS_TOTAL.labels("NEW_PRODUCT").inc()
        return (None, 0.0, "NEW_PRODUCT", ["No matching canonical candidates in tenant"], {"degraded_mode": degraded_mode})

    # Batch-embed any candidates lacking a compatible vector in one call
    cand_vectors: dict[str, list[float] | None] = {}
    missing_for_batch: list[CanonicalProduct] = []
    if not degraded_mode:
        for cand in cands:
            compatible_vec = (
                list(cand.embedding)
                if (
                    cand.embedding is not None
                    and (cand.embedding_model is None or cand.embedding_model == query_embed_model)
                )
                else None
            )
            if compatible_vec is not None:
                cand_vectors[cand.id] = compatible_vec
            else:
                missing_for_batch.append(cand)
        if missing_for_batch:
            batch_texts = [
                build_product_embedding_text(
                    c.canonical_title, brand=c.brand, model=c.model, attributes=c.attributes or {}
                )
                for c in missing_for_batch
            ]
            batch_vecs, _batch_tag = await embed_texts_batch_with_meta(batch_texts)
            for c, bv in zip(missing_for_batch, batch_vecs, strict=False):
                cand_vectors[c.id] = bv

    best_cand: CanonicalProduct | None = None
    best_score = 0.0
    best_evidence: list[str] = []
    best_features: dict[str, Any] = {}
    variant_conflict = False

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

        cand_vec = cand_vectors.get(cand.id) if not degraded_mode else None
        vector_sim = cosine_similarity(query_vec, cand_vec) if (query_vec and cand_vec) else 0.0
        if vector_sim >= 0.70:
            ev.append(f"Semantic similarity {vector_sim:.2f}")

        attr_sim = _attribute_similarity(attributes, cand.attributes or {})
        if attr_sim >= 0.50:
            ev.append(f"Attribute value match {attr_sim:.2f}")

        cand_feats: dict[str, Any] = {
            "identifier": 0.0,
            "brand": brand_match,
            "model": model_match,
            "title": title_sim,
            "vector": vector_sim,
            "attributes": attr_sim,
            "degraded_mode": degraded_mode,
            "embedding_model": query_embed_model,
        }
        cand_variant_conflict = _has_variant_conflict(attributes, cand.attributes or {})
        s = score_candidate(cand_feats, degraded_lexical_only=degraded_mode)
        if brand_match and model_match and title_sim >= 0.7:
            s = max(s, 0.95)
        elif brand_match and vector_sim >= 0.90 and not cand_variant_conflict:
            s = max(s, 0.85)

        if s > best_score:
            best_score = s
            best_cand = cand
            best_evidence = ev
            best_features = cand_feats
            variant_conflict = cand_variant_conflict

    if best_cand is None or best_score < 0.60:
        MATCH_DECISIONS_TOTAL.labels("NEW_PRODUCT").inc()
        return (
            None,
            best_score,
            "NEW_PRODUCT",
            best_evidence or ["Below match threshold"],
            best_features or {"degraded_mode": degraded_mode},
        )

    if variant_conflict:
        best_evidence.append("Variant attribute differs — cannot auto-merge")
        MATCH_DECISIONS_TOTAL.labels("REVIEW").inc()
        return (best_cand.id, min(best_score, 0.90), "REVIEW", best_evidence, best_features)

    if best_score >= 0.90:
        MATCH_DECISIONS_TOTAL.labels("AUTO_MATCH").inc()
        return (best_cand.id, best_score, "AUTO_MATCH", best_evidence, best_features)

    MATCH_DECISIONS_TOTAL.labels("REVIEW").inc()
    return (best_cand.id, best_score, "REVIEW", best_evidence, best_features)


async def match_supplier_product(
    db: AsyncSession,
    tenant_id: str,
    title: str,
    brand: str | None,
    model_number: str | None,
    barcode: str | None,
    attributes: dict[str, Any],
) -> tuple[str | None, float, str, list[str]]:
    """Backwards-compatible 4-tuple wrapper around match_supplier_product_detailed."""
    cand_id, score, decision, evidence, _features = await match_supplier_product_detailed(
        db=db,
        tenant_id=tenant_id,
        title=title,
        brand=brand,
        model_number=model_number,
        barcode=barcode,
        attributes=attributes,
    )
    return cand_id, score, decision, evidence
