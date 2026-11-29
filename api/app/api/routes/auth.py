from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.db import get_db
from app.core.security import create_access_token, verify_password
from app.models import User

router = APIRouter()


class LoginRequest(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    id: str
    tenant_id: str
    email: str
    role: str


def _envelope(data, request_id: str = ""):
    return {"data": data, "request_id": request_id}


def _rid(request: Request) -> str:
    return request.headers.get("X-Request-Id", "")


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    email = body.email.lower()
    result = await db.execute(
        select(User).where(User.email == email).order_by(User.created_at.asc())
    )
    users = result.scalars().all()
    user = next((u for u in users if verify_password(body.password, u.password_hash)), None)

    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    token = create_access_token(user.id, user.tenant_id, user.role)
    response.set_cookie(
        key=settings.COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=False,  # set True in production with HTTPS
        max_age=settings.JWT_EXPIRE_HOURS * 3600,
    )
    out = UserOut(id=user.id, tenant_id=user.tenant_id, email=user.email, role=user.role)
    return _envelope(out.model_dump(), _rid(request))


@router.post("/logout")
async def logout(response: Response, request: Request):
    response.delete_cookie(settings.COOKIE_NAME)
    return _envelope({"message": "logged out"}, _rid(request))


@router.get("/me")
async def me(request: Request, user: User = Depends(get_current_user)):
    out = UserOut(id=user.id, tenant_id=user.tenant_id, email=user.email, role=user.role)
    return _envelope(out.model_dump(), _rid(request))
