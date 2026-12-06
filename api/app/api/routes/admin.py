"""Tenant administration, team memberships, settings, and DLQ operations."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal, Optional, Protocol

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_PERMISSIONS, get_current_user, require_permission
from app.core.config import settings
from app.core.db import get_db
from app.core.queue import (
    DLQ_KEY,
    ENRICH_DLQ_KEY,
    ENRICH_STREAM_KEY,
    PUBLISH_DLQ_KEY,
    PUBLISH_STREAM_KEY,
    STREAM_KEY,
    ensure_consumer_group,
    flush_outbox_best_effort,
)
from app.core.redis import get_redis
from app.core.security import hash_password, sha256_hex
from app.models import AuditEvent, OutboxEvent, Supplier, SupplierMembership, Tenant, User, UserActionToken


class EmailSender(Protocol):
    async def send_reset_email(self, email: str, token: str) -> None:
        ...


class NoopEmailSender:
    async def send_reset_email(self, email: str, token: str) -> None:
        return None


_email_sender: EmailSender = NoopEmailSender()

router = APIRouter()

_DLQ_TO_STREAM = {
    DLQ_KEY: STREAM_KEY,
    ENRICH_DLQ_KEY: ENRICH_STREAM_KEY,
    PUBLISH_DLQ_KEY: PUBLISH_STREAM_KEY,
}


def _rid(request: Request) -> str:
    return getattr(request.state, "request_id", request.headers.get("X-Request-Id", ""))


def _envelope(data, request_id: str = ""):
    return {"data": data, "request_id": request_id}


class UserCreateRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    role: Literal[
        "tenant_admin",
        "catalogue_manager",
        "supplier_operator",
        "reviewer",
        "analyst",
        "integration_service",
    ]
    supplier_ids: list[str] = Field(default_factory=list)


class UserUpdateRequest(BaseModel):
    role: Optional[
        Literal[
            "tenant_admin",
            "catalogue_manager",
            "supplier_operator",
            "reviewer",
            "analyst",
            "integration_service",
        ]
    ] = None
    is_active: Optional[bool] = None
    revoke_sessions: bool = False


class SupplierMembershipsUpdate(BaseModel):
    supplier_ids: list[str] = Field(default_factory=list)


class TenantSettingsUpdate(BaseModel):
    slug: Optional[str] = Field(default=None, min_length=2, max_length=100)
    ai_monthly_budget_usd: Optional[float] = Field(default=None, ge=0.0)
    source_retention_days: Optional[int] = Field(default=None, ge=1, le=3650)


class DlqReplayRequest(BaseModel):
    dlq_key: Literal["catalog:imports:dlq", "catalog:enrich:dlq", "catalog:publish:dlq"]
    msg_id: str = Field(min_length=1, max_length=64)


@router.get("/users")
async def list_users(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "admin.manage")
    users = (
        await db.execute(
            select(User)
            .where(User.tenant_id == user.tenant_id)
            .order_by(User.created_at.asc())
        )
    ).scalars().all()
    memberships = (
        await db.execute(
            select(SupplierMembership).where(SupplierMembership.tenant_id == user.tenant_id)
        )
    ).scalars().all()
    by_user: dict[str, list[str]] = {}
    for m in memberships:
        by_user.setdefault(m.user_id, []).append(m.supplier_id)
    return _envelope(
        [
            {
                "id": u.id,
                "email": u.email,
                "role": u.role,
                "is_active": u.is_active,
                "supplier_ids": by_user.get(u.id, []),
                "created_at": u.created_at.isoformat(),
            }
            for u in users
        ],
        _rid(request),
    )


@router.post("/users", status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "admin.manage")
    if body.role not in ROLE_PERMISSIONS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid role")

    sup_ids = list(dict.fromkeys(body.supplier_ids))
    if sup_ids:
        found = set(
            (
                await db.execute(
                    select(Supplier.id).where(
                        Supplier.tenant_id == user.tenant_id,
                        Supplier.id.in_(sup_ids),
                    )
                )
            ).scalars().all()
        )
        missing = sorted(set(sup_ids) - found)
        if missing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Supplier(s) not found: {', '.join(missing)}",
            )

    new_user = User(
        tenant_id=user.tenant_id,
        email=body.email.strip().lower(),
        password_hash=hash_password(body.password),
        role=body.role,
        is_active=True,
    )
    db.add(new_user)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists in the tenant",
        ) from exc

    for sid in sup_ids:
        db.add(SupplierMembership(tenant_id=user.tenant_id, user_id=new_user.id, supplier_id=sid))
    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="user",
            entity_id=new_user.id,
            action="USER_CREATED",
            after_data={"email": new_user.email, "role": new_user.role, "supplier_ids": sup_ids},
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    return _envelope(
        {
            "id": new_user.id,
            "email": new_user.email,
            "role": new_user.role,
            "is_active": new_user.is_active,
            "supplier_ids": sup_ids,
        },
        _rid(request),
    )


@router.patch("/users/{target_user_id}")
async def update_user(
    target_user_id: str,
    body: UserUpdateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "admin.manage")
    target = (
        await db.execute(
            select(User).where(User.id == target_user_id, User.tenant_id == user.tenant_id)
        )
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if target.id == user.id and body.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot disable your own active admin account",
        )

    before = {"role": target.role, "is_active": target.is_active, "token_version": target.token_version}
    if body.role is not None:
        target.role = body.role
    if body.is_active is not None:
        target.is_active = body.is_active
        if not body.is_active:
            target.token_version += 1
    if body.revoke_sessions:
        target.token_version += 1

    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="user",
            entity_id=target.id,
            action="USER_UPDATED",
            before_data=before,
            after_data={"role": target.role, "is_active": target.is_active, "token_version": target.token_version},
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    return _envelope(
        {
            "id": target.id,
            "email": target.email,
            "role": target.role,
            "is_active": target.is_active,
        },
        _rid(request),
    )


@router.put("/users/{target_user_id}/suppliers")
async def set_user_suppliers(
    target_user_id: str,
    body: SupplierMembershipsUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "admin.manage")
    target = (
        await db.execute(
            select(User).where(User.id == target_user_id, User.tenant_id == user.tenant_id)
        )
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    sup_ids = list(dict.fromkeys(body.supplier_ids))
    if sup_ids:
        found = set(
            (
                await db.execute(
                    select(Supplier.id).where(
                        Supplier.tenant_id == user.tenant_id,
                        Supplier.id.in_(sup_ids),
                    )
                )
            ).scalars().all()
        )
        missing = sorted(set(sup_ids) - found)
        if missing:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Supplier(s) not found: {', '.join(missing)}",
            )

    await db.execute(
        delete(SupplierMembership).where(
            SupplierMembership.tenant_id == user.tenant_id,
            SupplierMembership.user_id == target.id,
        )
    )
    for sid in sup_ids:
        db.add(SupplierMembership(tenant_id=user.tenant_id, user_id=target.id, supplier_id=sid))
    await db.commit()
    return _envelope({"user_id": target.id, "supplier_ids": sup_ids}, _rid(request))


@router.get("/tenant/settings")
async def get_tenant_settings(
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "admin.manage")
    tenant = (await db.execute(select(Tenant).where(Tenant.id == user.tenant_id))).scalar_one()
    return _envelope(
        {
            "id": tenant.id,
            "name": tenant.name,
            "slug": tenant.slug,
            "ai_monthly_budget_usd": (
                float(tenant.ai_monthly_budget_usd) if tenant.ai_monthly_budget_usd is not None else None
            ),
            "source_retention_days": tenant.source_retention_days,
        },
        _rid(request),
    )


@router.patch("/tenant/settings")
async def update_tenant_settings(
    body: TenantSettingsUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    require_permission(user, "admin.manage")
    tenant = (await db.execute(select(Tenant).where(Tenant.id == user.tenant_id))).scalar_one()
    if body.slug is not None:
        tenant.slug = body.slug.strip().lower()
    if body.ai_monthly_budget_usd is not None:
        tenant.ai_monthly_budget_usd = Decimal(str(body.ai_monthly_budget_usd))
    if body.source_retention_days is not None:
        tenant.source_retention_days = body.source_retention_days
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Tenant slug already in use") from exc
    return _envelope(
        {
            "id": tenant.id,
            "name": tenant.name,
            "slug": tenant.slug,
            "ai_monthly_budget_usd": (
                float(tenant.ai_monthly_budget_usd) if tenant.ai_monthly_budget_usd is not None else None
            ),
            "source_retention_days": tenant.source_retention_days,
        },
        _rid(request),
    )


@router.get("/dlq")
async def list_dlq_entries(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
):
    """List dead-letter entries belonging strictly to the authenticated admin's tenant."""
    require_permission(user, "admin.manage")
    r = await get_redis()
    items = []
    for dlq_key in (DLQ_KEY, ENRICH_DLQ_KEY, PUBLISH_DLQ_KEY):
        entries = await r.xrevrange(dlq_key, count=limit)
        for msg_id, fields in entries:
            if fields.get("tenant_id") != user.tenant_id:
                continue
            items.append(
                {
                    "dlq_key": dlq_key,
                    "msg_id": msg_id,
                    "aggregate_id": fields.get("aggregate_id") or fields.get("import_id"),
                    "error_class": fields.get("error_class"),
                    "error": fields.get("error"),
                    "attempt": fields.get("attempt"),
                    "last_state": fields.get("last_state"),
                    "failed_at": fields.get("failed_at"),
                }
            )
    return _envelope(items[:limit], _rid(request))


@router.post("/dlq/replay")
async def replay_dlq_entry(
    body: DlqReplayRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Replay a tenant-owned DLQ entry back onto its active Redis Stream and delete from DLQ."""
    require_permission(user, "admin.manage")
    target_stream = _DLQ_TO_STREAM.get(body.dlq_key)
    if not target_stream:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid DLQ key")

    r = await get_redis()
    entries = await r.xrange(body.dlq_key, min=body.msg_id, max=body.msg_id)
    if not entries:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="DLQ entry not found")
    _id, fields = entries[0]
    if fields.get("tenant_id") != user.tenant_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted")

    payload = {}
    if fields.get("payload"):
        try:
            payload = json.loads(fields["payload"])
        except json.JSONDecodeError:
            payload = {}
    if not payload:
        agg = fields.get("aggregate_id") or fields.get("import_id") or ""
        if target_stream == PUBLISH_STREAM_KEY:
            payload = {"listing_id": agg, "tenant_id": user.tenant_id}
        else:
            payload = {"import_id": agg, "tenant_id": user.tenant_id}
    payload["attempt"] = "1"
    payload["replayed_by"] = user.id

    await ensure_consumer_group()
    new_id = await r.xadd(target_stream, {k: str(v) for k, v in payload.items()})
    await r.xdel(body.dlq_key, body.msg_id)

    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="dlq",
            entity_id=fields.get("aggregate_id") or body.msg_id,
            action="DLQ_REPLAYED",
            after_data={"dlq_key": body.dlq_key, "stream": target_stream, "new_msg_id": new_id},
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    return _envelope({"replayed": True, "stream": target_stream, "msg_id": new_id}, _rid(request))


@router.post("/users/{target_user_id}/reset-token")
async def issue_user_reset_token(
    target_user_id: str,
    request: Request,
    purpose: Literal["invite", "password_reset"] = Query(default="password_reset"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Issue a single-use hashed invite or password-reset token for a tenant user."""
    require_permission(user, "admin.manage")
    target = (
        await db.execute(
            select(User).where(User.id == target_user_id, User.tenant_id == user.tenant_id)
        )
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    raw_token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    tok = UserActionToken(
        tenant_id=user.tenant_id,
        user_id=target.id,
        purpose=purpose,
        token_hash=sha256_hex(raw_token.encode("utf-8")),
        expires_at=expires_at,
    )
    db.add(tok)
    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="user",
            entity_id=target.id,
            action="USER_RESET_TOKEN_ISSUED",
            after_data={"purpose": purpose, "expires_at": expires_at.isoformat()},
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    await _email_sender.send_reset_email(target.email, raw_token)
    payload: dict = {"issued": True, "purpose": purpose, "expires_at": expires_at.isoformat()}
    if settings.ENV.lower() != "production":
        payload["token"] = raw_token
    return _envelope(payload, _rid(request))


@router.get("/outbox")
async def list_outbox_events(
    request: Request,
    status_filter: str = Query(default="FAILED", alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Inspect tenant outbox counts, oldest pending age, and events for operational visibility."""
    require_permission(user, "admin.manage")
    from sqlalchemy import func

    counts_rows = (
        await db.execute(
            select(OutboxEvent.status, func.count(OutboxEvent.id))
            .where(OutboxEvent.tenant_id == user.tenant_id)
            .group_by(OutboxEvent.status)
        )
    ).all()
    oldest_pending = (
        await db.execute(
            select(func.min(OutboxEvent.created_at)).where(
                OutboxEvent.tenant_id == user.tenant_id,
                OutboxEvent.status == "PENDING",
            )
        )
    ).scalar_one()
    oldest_age_s = (
        round(max(0.0, (datetime.now(timezone.utc) - oldest_pending).total_seconds()), 2)
        if oldest_pending is not None
        else 0.0
    )
    events = (
        await db.execute(
            select(OutboxEvent)
            .where(
                OutboxEvent.tenant_id == user.tenant_id,
                OutboxEvent.status == status_filter.upper(),
            )
            .order_by(OutboxEvent.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return _envelope(
        {
            "counts": {s: int(c) for s, c in counts_rows},
            "oldest_pending_seconds": oldest_age_s,
            "events": [
                {
                    "id": e.id,
                    "aggregate_type": e.aggregate_type,
                    "aggregate_id": e.aggregate_id,
                    "stream_key": e.stream_key,
                    "status": e.status,
                    "attempts": e.attempts,
                    "last_error": e.last_error,
                    "created_at": e.created_at.isoformat(),
                }
                for e in events
            ],
        },
        _rid(request),
    )


@router.post("/outbox/{event_id}/replay")
async def replay_outbox_event(
    event_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Reset a tenant-owned FAILED/PENDING outbox event to PENDING for immediate dispatch."""
    require_permission(user, "admin.manage")
    ev = (
        await db.execute(
            select(OutboxEvent).where(
                OutboxEvent.id == event_id,
                OutboxEvent.tenant_id == user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if ev is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Outbox event not found")
    if ev.status == "PUBLISHED":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Outbox event already published")

    ev.status = "PENDING"
    ev.attempts = 0
    ev.next_attempt_at = datetime.now(timezone.utc)
    ev.last_error = None
    db.add(
        AuditEvent(
            tenant_id=user.tenant_id,
            actor_id=user.id,
            entity_type="outbox_event",
            entity_id=ev.id,
            action="OUTBOX_REPLAYED",
            after_data={"aggregate_type": ev.aggregate_type, "aggregate_id": ev.aggregate_id},
            correlation_id=_rid(request),
        )
    )
    await db.commit()
    await flush_outbox_best_effort()
    return _envelope({"replayed": True, "id": ev.id, "status": "PENDING"}, _rid(request))
