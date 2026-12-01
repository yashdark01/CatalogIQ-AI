"""LangGraph evidence-grounded product enrichment & quality-scoring pipeline."""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, TypedDict

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field

from app.ai.providers import get_chat_model
from app.core.config import settings
from app.core.metrics import (
    GROUNDING_FAILURES_TOTAL,
    LLM_LATENCY_SECONDS,
    LLM_REQUESTS_TOTAL,
    LLM_TOKENS_TOTAL,
)

MAX_EVIDENCE_CHARS = 6000

PROMPT_VERSION = "1.0"
SCHEMA_VERSION = "1.0"

SYSTEM_PROMPT = """You are a product catalogue intelligence assistant.
Rules:
1. Use ONLY the supplied supplier product data as evidence.
2. Return null for any field that is not explicitly supported by the supplied data.
3. For every extracted attribute (including brand, model_number, category_path, and extracted_attributes), set `source` to the exact field name from the input (e.g. "title", "description", "raw_data.specs").
4. NEVER invent identifiers (barcodes, GTIN, UPC, EAN), prices, certifications, or dimensions.
5. Flag contradictions or ambiguities in `warnings`.
"""


class EvidenceField(BaseModel):
    value: Any
    source: str
    confidence: float = Field(ge=0.0, le=1.0, default=0.8)


class EnrichmentOutput(BaseModel):
    brand: EvidenceField | None = None
    model_number: EvidenceField | None = None
    category_path: EvidenceField | None = None
    extracted_attributes: dict[str, EvidenceField] | None = Field(default_factory=dict)
    warnings: list[str] | None = Field(default_factory=list)


class EnrichmentState(TypedDict, total=False):
    raw_data: dict[str, Any]
    normalized_data: dict[str, Any]
    evidence_keys: set[str]
    source_text_map: dict[str, str]
    evidence_text: str
    llm_output: dict[str, Any]
    validated_output: dict[str, Any]
    has_unsupported_ai_claim: bool
    quality_score: int
    route_decision: str
    node_latencies_ms: dict[str, float]
    token_usage: dict[str, int]
    llm_error: bool


def calculate_quality_score(product: dict[str, Any], enriched: dict[str, Any]) -> int:
    """Deterministic completeness score (0-100) from spec Layer 8."""
    score = 0
    if product.get("title"):
        score += 15
    if product.get("brand") or (enriched.get("brand") or {}).get("value"):
        score += 10
    if product.get("barcode"):
        score += 20
    cat_raw = enriched.get("category_path")
    cat_val = cat_raw.get("value") if isinstance(cat_raw, dict) else cat_raw
    if cat_val:
        score += 15
    if product.get("description"):
        score += 10
    attrs = dict(product.get("attributes") or {})
    attrs.update(enriched.get("extracted_attributes") or {})
    if attrs:
        score += 15
    if (enriched.get("model_number") or {}).get("value"):
        score += 15
    return min(100, score)


def route_product(
    quality_score: int,
    has_unsupported_ai_claim: bool,
    has_warnings: bool,
    row_status: str = "VALID",
) -> str:
    """Deterministic policy routing (spec Layer 8)."""
    if row_status == "FAILED":
        return "REJECTED"
    if has_unsupported_ai_claim or has_warnings or quality_score < 70 or row_status == "REVIEW":
        return "NEEDS_REVIEW"
    return "READY_FOR_APPROVAL"


def build_enrichment_graph(llm: BaseChatModel):
    """Build the 4-node LangGraph enrichment & quality-scoring workflow."""

    def load_evidence(state: EnrichmentState) -> EnrichmentState:
        t_start = time.perf_counter()
        raw = state.get("raw_data") or {}
        norm = state.get("normalized_data") or {}
        norm_attrs = norm.get("attributes") if isinstance(norm.get("attributes"), dict) else {}
        keys = set(raw.keys()) | set(norm.keys()) | set(norm_attrs.keys()) | {"title", "description", "brand", "attributes"}
        keys |= {f"raw_data.{k}" for k in raw.keys()}
        keys |= {f"normalized_data.{k}" for k in norm.keys()}
        keys |= {f"attributes.{k}" for k in raw.keys()}
        keys |= {f"attributes.{k}" for k in norm_attrs.keys()}
        keys |= {f"normalized_data.attributes.{k}" for k in norm_attrs.keys()}

        payload = {"normalized_data": norm, "raw_data": raw}
        attr_text = " ".join(str(v or "").lower() for v in norm_attrs.values()).strip()
        source_text_map: dict[str, str] = {"attributes": attr_text}
        for k, v in raw.items():
            s = str(v or "").lower()
            source_text_map[k] = s
            source_text_map[f"raw_data.{k}"] = s
            source_text_map[f"attributes.{k}"] = s
        for k, v in norm.items():
            s = str(v or "").lower()
            prev = source_text_map.get(k, "")
            source_text_map[k] = f"{prev} {s}".strip()
            source_text_map[f"normalized_data.{k}"] = s
        for k, v in norm_attrs.items():
            s = str(v or "").lower()
            prev = source_text_map.get(k, "")
            source_text_map[k] = f"{prev} {s}".strip()
            source_text_map[f"attributes.{k}"] = s
            source_text_map[f"normalized_data.attributes.{k}"] = s

        evidence_json = json.dumps(payload, ensure_ascii=False, default=str)
        if len(evidence_json) > MAX_EVIDENCE_CHARS:
            evidence_json = evidence_json[:MAX_EVIDENCE_CHARS]
        latencies = dict(state.get("node_latencies_ms") or {})
        latencies["load_evidence"] = round((time.perf_counter() - t_start) * 1000, 3)
        return {
            "evidence_keys": keys,
            "source_text_map": source_text_map,
            "evidence_text": evidence_json,
            "node_latencies_ms": latencies,
        }

    async def extract_and_classify(state: EnrichmentState) -> EnrichmentState:
        t_start = time.perf_counter()
        structured_llm = llm.with_structured_output(EnrichmentOutput, include_raw=True)
        messages = [
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(content=f"Extract structured attributes from:\n{state['evidence_text']}"),
        ]
        result = None
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                result = await asyncio.wait_for(
                    structured_llm.ainvoke(messages),
                    timeout=float(settings.AI_TIMEOUT_SECONDS),
                )
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
                if attempt < 2:
                    await asyncio.sleep(0.5 * (2**attempt))

        if last_exc is not None:
            out = EnrichmentOutput(
                warnings=[f"LLM structured output failed ({type(last_exc).__name__}); routed to manual review."]
            ).model_dump()
            latencies = dict(state.get("node_latencies_ms") or {})
            latencies["extract_and_classify"] = round((time.perf_counter() - t_start) * 1000, 3)
            return {
                "llm_output": out,
                "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                "node_latencies_ms": latencies,
                "llm_error": True,
            }

        raw_msg = None
        parsed_obj = result
        if isinstance(result, dict) and "parsed" in result:
            raw_msg = result.get("raw")
            parsed_obj = result.get("parsed")

        if isinstance(parsed_obj, BaseModel):
            out = parsed_obj.model_dump()
        elif isinstance(parsed_obj, dict):
            out = parsed_obj
        else:
            out = EnrichmentOutput().model_dump()

        usage = getattr(raw_msg, "usage_metadata", None) or getattr(result, "usage_metadata", None) or {}
        if not usage and isinstance(result, dict):
            usage = result.get("usage_metadata") or {}
        prompt_t = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        comp_t = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        total_t = int(usage.get("total_tokens") or (prompt_t + comp_t))
        latencies = dict(state.get("node_latencies_ms") or {})
        latencies["extract_and_classify"] = round((time.perf_counter() - t_start) * 1000, 3)
        return {
            "llm_output": out,
            "token_usage": {
                "prompt_tokens": prompt_t,
                "completion_tokens": comp_t,
                "total_tokens": total_t,
            },
            "node_latencies_ms": latencies,
            "llm_error": False,
        }

    def validate_output(state: EnrichmentState) -> EnrichmentState:
        t_start = time.perf_counter()
        raw_out = dict(state.get("llm_output") or {})
        allowed_keys = state.get("evidence_keys") or set()
        source_map = state.get("source_text_map") or {}
        unsupported = False
        warnings = list(raw_out.get("warnings") or [])

        def _is_grounded(value: Any, src: str) -> bool:
            val_str = str(value).strip().lower()
            if not val_str:
                return False
            haystack = source_map.get(src, "")
            if not haystack:
                return False
            if val_str in haystack:
                return True
            val_tokens = re.findall(r"[a-z0-9]+", val_str)
            if not val_tokens:
                return False
            hay_tokens = set(re.findall(r"[a-z0-9]+", haystack))
            return all(tok in hay_tokens for tok in val_tokens)

        def _check_field(field: dict[str, Any] | None, name: str) -> dict[str, Any] | None:
            nonlocal unsupported
            if not field or field.get("value") is None:
                return None
            src = str(field.get("source") or "").strip()
            if src not in allowed_keys:
                unsupported = True
                warnings.append(f"Dropped unsupported claim for '{name}' (unknown source '{src}').")
                return None
            if not _is_grounded(field.get("value"), src):
                unsupported = True
                warnings.append(
                    f"Dropped ungrounded claim for '{name}' (value '{field.get('value')}' not found in '{src}')."
                )
                return None
            return field

        def _check_category(field: Any) -> dict[str, Any] | None:
            nonlocal unsupported
            if field is None:
                return None
            if isinstance(field, str):
                if not field.strip():
                    return None
                unsupported = True
                warnings.append(
                    "Dropped unsupported claim for 'category_path' (missing source evidence)."
                )
                return None
            if not isinstance(field, dict) or field.get("value") is None:
                return None
            val_str = str(field.get("value") or "").strip()
            if not val_str:
                return None
            src = str(field.get("source") or "").strip()
            if src not in allowed_keys:
                unsupported = True
                warnings.append(
                    f"Dropped unsupported claim for 'category_path' (unknown source '{src}')."
                )
                return None
            haystack = source_map.get(src, "")
            if not haystack:
                unsupported = True
                warnings.append(
                    f"Dropped ungrounded claim for 'category_path' (empty source '{src}')."
                )
                return None
            hay_tokens = set(re.findall(r"[a-z0-9]+", haystack))
            # Check segments from most specific (leaf) to general; at least one meaningful token must be grounded.
            cat_tokens = [t for t in re.findall(r"[a-z0-9]+", val_str.lower()) if len(t) >= 3]
            grounded = False
            for tok in cat_tokens:
                if tok in hay_tokens or (tok.endswith("s") and len(tok) >= 4 and tok[:-1] in hay_tokens):
                    grounded = True
                    break
                if any(ht.startswith(tok) or tok.startswith(ht) for ht in hay_tokens if len(ht) >= 4):
                    grounded = True
                    break
            if not grounded:
                unsupported = True
                warnings.append(
                    f"Dropped ungrounded claim for 'category_path' (value '{val_str}' not supported by '{src}')."
                )
                return None
            return field

        validated = {
            "brand": _check_field(raw_out.get("brand"), "brand"),
            "model_number": _check_field(raw_out.get("model_number"), "model_number"),
            "category_path": _check_category(raw_out.get("category_path")),
            "extracted_attributes": {},
            "warnings": warnings,
        }

        for attr_name, attr_val in (raw_out.get("extracted_attributes") or {}).items():
            checked = _check_field(attr_val, attr_name)
            if checked is not None:
                validated["extracted_attributes"][attr_name] = checked

        latencies = dict(state.get("node_latencies_ms") or {})
        latencies["validate_output"] = round((time.perf_counter() - t_start) * 1000, 3)
        return {
            "validated_output": validated,
            "has_unsupported_ai_claim": unsupported,
            "node_latencies_ms": latencies,
        }

    def calculate_quality(state: EnrichmentState) -> EnrichmentState:
        t_start = time.perf_counter()
        norm = state.get("normalized_data") or {}
        validated = state.get("validated_output") or {}
        score = calculate_quality_score(norm, validated)
        decision = route_product(
            quality_score=score,
            has_unsupported_ai_claim=bool(state.get("has_unsupported_ai_claim")),
            has_warnings=bool(validated.get("warnings")),
        )
        latencies = dict(state.get("node_latencies_ms") or {})
        latencies["calculate_quality"] = round((time.perf_counter() - t_start) * 1000, 3)
        return {
            "quality_score": score,
            "route_decision": decision,
            "node_latencies_ms": latencies,
        }

    workflow = StateGraph(EnrichmentState)
    workflow.add_node("load_evidence", load_evidence)
    workflow.add_node("extract_and_classify", extract_and_classify)
    workflow.add_node("validate_output", validate_output)
    workflow.add_node("calculate_quality", calculate_quality)

    workflow.set_entry_point("load_evidence")
    workflow.add_edge("load_evidence", "extract_and_classify")
    workflow.add_edge("extract_and_classify", "validate_output")
    workflow.add_edge("validate_output", "calculate_quality")
    workflow.add_edge("calculate_quality", END)
    return workflow.compile()


async def run_enrichment(
    raw_data: dict[str, Any],
    normalized_data: dict[str, Any],
    provider: str | None = None,
    model: str | None = None,
    llm: BaseChatModel | None = None,
) -> dict[str, Any]:
    """Run the LangGraph enrichment pipeline using the chosen (or default Groq) model."""
    t0 = time.perf_counter()
    chat_model = llm or get_chat_model(provider=provider, model=model)
    graph = build_enrichment_graph(chat_model)
    final_state = await graph.ainvoke(
        {
            "raw_data": raw_data,
            "normalized_data": normalized_data,
        }
    )
    latency_ms = round((time.perf_counter() - t0) * 1000, 2)
    prov_label = provider or settings.AI_DEFAULT_PROVIDER
    mod_label = model or settings.AI_DEFAULT_MODEL
    has_err = bool(final_state.get("llm_error"))
    has_unsup = bool(final_state.get("has_unsupported_ai_claim"))
    usage = final_state.get("token_usage") or {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
    }
    LLM_REQUESTS_TOTAL.labels(prov_label, mod_label, "error" if has_err else "ok").inc()
    LLM_LATENCY_SECONDS.labels(prov_label, mod_label).observe(latency_ms / 1000.0)
    if usage.get("prompt_tokens"):
        LLM_TOKENS_TOTAL.labels(prov_label, mod_label, "prompt").inc(usage["prompt_tokens"])
    if usage.get("completion_tokens"):
        LLM_TOKENS_TOTAL.labels(prov_label, mod_label, "completion").inc(usage["completion_tokens"])
    if has_unsup:
        GROUNDING_FAILURES_TOTAL.inc()

    return {
        "validated_output": final_state.get("validated_output") or {},
        "has_unsupported_ai_claim": has_unsup,
        "quality_score": int(final_state.get("quality_score") or 0),
        "route_decision": final_state.get("route_decision") or "NEEDS_REVIEW",
        "latency_ms": latency_ms,
        "node_latencies_ms": final_state.get("node_latencies_ms") or {},
        "token_usage": usage,
        "llm_error": has_err,
    }
