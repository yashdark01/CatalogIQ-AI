from __future__ import annotations

import ipaddress
from datetime import datetime, timezone

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, verify_csrf_origin
from app.core.config import settings
from app.core.db import get_db
from app.core.redis import get_redis
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    revoke_jti,
    sha256_hex,
    verify_password,
)
from app.models import AuditEvent, Tenant, User, UserActionToken

router = APIRouter()


class LoginRequest(BaseModel):
    email: str
    password: str
    tenant_slug: str | None = None


class UserOut(BaseModel):
    id: str
    tenant_id: str
    email: str
    role: str


def _envelope(data, request_id: str = ""):
    return {"data": data, "request_id": request_id}


def _rid(request: Request) -> str:
    return request.headers.get("X-Request-Id", "")


_DUMMY_PASSWORD_HASH = hash_password("catalogiq_dummy_constant_timing_secret")

_LUA_RATE_LIMIT_INCR = """
local c = redis.call("incr", KEYS[1])
if c == 1 then
    redis.call("expire", KEYS[1], tonumber(ARGV[1]))
end
return c
"""


def _client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    xff = request.headers.get("x-forwarded-for", "").strip()
    if not xff or peer == "unknown":
        return peer
    try:
        peer_ip = ipaddress.ip_address(peer)
        trusted = any(
            peer_ip in ipaddress.ip_network(cidr, strict=False)
            for cidr in settings.TRUSTED_PROXY_CIDRS
        )
        if trusted:
            first = xff.split(",", 1)[0].strip()
            if first:
                return str(ipaddress.ip_address(first))
    except ValueError:
        pass
    return peer


async def _check_login_rate_limit(ip: str, email: str) -> None:
    r = await get_redis()
    max_attempts = settings.LOGIN_RATE_LIMIT_MAX_ATTEMPTS
    for key in (f"rl:login:ip:{ip}", f"rl:login:acct:{email}"):
        count = await r.get(key)
        if count is not None and int(count) >= max_attempts:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many login attempts; please try again later",
            )


async def _record_login_failure(ip: str, email: str) -> None:
    r = await get_redis()
    win = str(settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS)
    for key in (f"rl:login:ip:{ip}", f"rl:login:acct:{email}"):
        await r.eval(_LUA_RATE_LIMIT_INCR, 1, key, win)


async def _clear_login_failures(ip: str, email: str) -> None:
    r = await get_redis()
    await r.delete(f"rl:login:acct:{email}", f"rl:login:ip:{ip}")


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    email = body.email.strip().lower()
    client_ip = _client_ip(request)
    await _check_login_rate_limit(client_ip, email)

    stmt = select(User).where(User.email == email, User.is_active.is_(True))
    if body.tenant_slug:
        stmt = stmt.join(Tenant, Tenant.id == User.tenant_id).where(
            Tenant.slug == body.tenant_slug.strip().lower()
        )
    stmt = stmt.order_by(User.created_at.asc())
    result = await db.execute(stmt)
    users = list(result.scalars().all())

    # Constant-time Argon2 path when no matching email exists to prevent timing user enumeration
    if not users:
        verify_password(body.password, _DUMMY_PASSWORD_HASH)
        await _record_login_failure(client_ip, email)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    # If multiple active tenants share this email and no tenant_slug was specified, avoid ambiguous password match
    matching = [u for u in users if verify_password(body.password, u.password_hash)]
    if len(matching) > 1 and not body.tenant_slug:
        await _record_login_failure(client_ip, email)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Multiple workspaces match this account; specify tenant_slug",
        )
    user = matching[0] if matching else None

    if user is None:
        await _record_login_failure(client_ip, email)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    await _clear_login_failures(client_ip, email)
    token = create_access_token(user.id, user.tenant_id, user.role, token_version=user.token_version)
    response.set_cookie(
        key=settings.COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.COOKIE_SECURE,
        max_age=settings.JWT_EXPIRE_HOURS * 3600,
    )
    out = UserOut(id=user.id, tenant_id=user.tenant_id, email=user.email, role=user.role)
    return _envelope(out.model_dump(), _rid(request))


@router.post("/logout")
async def logout(request: Request, response: Response):
    verify_csrf_origin(request)
    token = request.cookies.get(settings.COOKIE_NAME)
    if token:
        try:
            payload = decode_access_token(token)
            await revoke_jti(payload.get("jti", ""), payload.get("exp"))
        except jwt.PyJWTError:
            pass
    response.delete_cookie(settings.COOKIE_NAME)
    return _envelope({"message": "logged out"}, _rid(request))


@router.post("/revoke-sessions")
async def revoke_sessions(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Invalidate all issued access tokens for the authenticated user."""
    user.token_version += 1
    await db.commit()
    response.delete_cookie(settings.COOKIE_NAME)
    return _envelope({"revoked": True, "token_version": user.token_version}, _rid(request))


@router.get("/me")
async def me(request: Request, user: User = Depends(get_current_user)):
    out = UserOut(id=user.id, tenant_id=user.tenant_id, email=user.email, role=user.role)
    return _envelope(out.model_dump(), _rid(request))


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(min_length=16, max_length=256)
    new_password: str = Field(min_length=8, max_length=128)


@router.post("/reset-password")
async def reset_password_with_token(
    body: PasswordResetConfirmRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Consume a single-use hashed invite/reset token, set password, and revoke active sessions."""
    t_hash = sha256_hex(body.token.encode("utf-8"))
    tok = (
        await db.execute(select(UserActionToken).where(UserActionToken.token_hash == t_hash).with_for_update())
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if tok is None or tok.used_at is not None or tok.expires_at < now:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired token")

    target = (await db.execute(select(User).where(User.id == tok.user_id))).scalar_one_or_none()
    if target is None or not target.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired token")

    target.password_hash = hash_password(body.new_password)
    target.token_version += 1
    tok.used_at = now
    db.add(
        AuditEvent(
            tenant_id=target.tenant_id,
            actor_id=target.id,
            entity_type="user",
            entity_id=target.id,
            action="PASSWORD_RESET_COMPLETED",
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    return _envelope({"reset": True}, _rid(request))
