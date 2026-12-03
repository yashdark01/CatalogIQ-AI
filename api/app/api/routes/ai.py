from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.ai.providers import list_available_models
from app.api.deps import get_current_user, require_permission
from app.core.config import settings
from app.models import User

router = APIRouter()


@router.get("/models")
async def get_models(request: Request, user: User = Depends(get_current_user)):
    """List supported AI providers/models and highlight the default (Groq)."""
    require_permission(user, "ai.read")
    return {
        "data": {
            "default_provider": settings.AI_DEFAULT_PROVIDER,
            "default_model": settings.AI_DEFAULT_MODEL,
            "models": list_available_models(),
        },
        "request_id": request.headers.get("X-Request-Id", ""),
    }
