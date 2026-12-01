"""Local ONNX product embeddings (fastembed BAAI/bge-small-en-v1.5, 384-dim) with offline fallback."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
from typing import Any

logger = logging.getLogger("catalogiq.embeddings")

EMBEDDING_DIM = 384
_MODEL_NAME = "BAAI/bge-small-en-v1.5"
_embedder: Any = None
_embedder_failed = False


def _get_embedder():
    global _embedder, _embedder_failed
    if _embedder is not None:
        return _embedder
    if _embedder_failed:
        return None
    try:
        from fastembed import TextEmbedding

        _embedder = TextEmbedding(model_name=_MODEL_NAME)
        return _embedder
    except Exception as exc:
        logger.warning("fastembed unavailable (%s); using deterministic local hash embeddings.", exc)
        _embedder_failed = True
        return None


def build_product_embedding_text(
    title: str,
    brand: str | None = None,
    model: str | None = None,
    attributes: dict[str, Any] | None = None,
) -> str:
    parts = [title.strip()]
    if brand and brand.strip():
        parts.append(f"brand: {brand.strip()}")
    if model and model.strip():
        parts.append(f"model: {model.strip()}")
    if attributes:
        attr_str = " ".join(
            f"{k}: {v.get('value') if isinstance(v, dict) else v}"
            for k, v in sorted(attributes.items())
            if v is not None
        )
        if attr_str:
            parts.append(attr_str[:300])
    return " | ".join(p for p in parts if p)


def _hash_fallback_embed(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """Deterministic L2-normalized token + char-trigram projection for offline/test environments."""
    vec = [0.0] * dim
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    features = list(tokens)
    for tok in tokens:
        if len(tok) >= 3:
            features.extend(tok[i : i + 3] for i in range(len(tok) - 2))
    if not features:
        return vec
    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        h = int.from_bytes(digest[:4], "little")
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[h % dim] += sign
    norm = math.sqrt(sum(x * x for x in vec))
    if norm > 0:
        vec = [round(x / norm, 6) for x in vec]
    return vec


def embed_text_sync(text: str) -> list[float]:
    if not text or not text.strip():
        return [0.0] * EMBEDDING_DIM
    model = _get_embedder()
    if model is not None:
        try:
            vec = next(model.embed([text]))
            return [float(x) for x in vec]
        except Exception as exc:
            logger.warning("fastembed inference error (%s); using hash fallback.", exc)
    return _hash_fallback_embed(text)


async def embed_product_text(
    title: str,
    brand: str | None = None,
    model: str | None = None,
    attributes: dict[str, Any] | None = None,
) -> list[float]:
    text = build_product_embedding_text(title, brand=brand, model=model, attributes=attributes)
    return await asyncio.to_thread(embed_text_sync, text)


def cosine_similarity(a: list[float] | None, b: list[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))
