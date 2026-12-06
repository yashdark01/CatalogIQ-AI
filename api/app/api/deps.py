from __future__ import annotations

from urllib.parse import urlparse

import jwt
from fastapi import Cookie, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.security import decode_access_token, is_jti_revoked
from app.models import Supplier, SupplierMembership, User

IMPORT_ALLOWED_ROLES = {"tenant_admin", "catalogue_manager", "supplier_operator"}
SUPPLIER_FULL_ACCESS_ROLES = {"tenant_admin", "catalogue_manager"}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "tenant_admin": {
        "suppliers.read",
        "suppliers.read_all",
        "suppliers.write",
        "mappings.read",
        "supplier_mappings.write",
        "mapping_runs.read",
        "mapping_runs.write",
        "imports.read",
        "imports.write",
        "catalog.read",
        "reviews.read",
        "reviews.write",
        "products.read",
        "products.approve",
        "products.publish",
        "listings.read",
        "listings.write",
        "audit.read",
        "dashboard.read",
        "ai.read",
        "metrics.read",
        "admin.manage",
    },
    "catalogue_manager": {
        "suppliers.read",
        "suppliers.read_all",
        "suppliers.write",
        "mappings.read",
        "supplier_mappings.write",
        "mapping_runs.read",
        "mapping_runs.write",
        "imports.read",
        "imports.write",
        "catalog.read",
        "reviews.read",
        "reviews.write",
        "products.read",
        "products.approve",
        "products.publish",
        "listings.read",
        "listings.write",
        "audit.read",
        "dashboard.read",
        "ai.read",
    },
    "supplier_operator": {
        "suppliers.read",
        "mappings.read",
        "mapping_runs.read",
        "mapping_runs.write",
        "imports.read",
        "imports.write",
        "catalog.read",
        "dashboard.read",
        "ai.read",
    },
    "reviewer": {
        "suppliers.read_all",
        "imports.read",
        "catalog.read",
        "reviews.read",
        "reviews.write",
        "products.read",
        "products.approve",
        "listings.read",
        "audit.read",
        "dashboard.read",
        "ai.read",
    },
    "analyst": {
        "suppliers.read",
        "suppliers.read_all",
        "mappings.read",
        "mapping_runs.read",
        "imports.read",
        "catalog.read",
        "reviews.read",
        "products.read",
        "listings.read",
        "audit.read",
        "dashboard.read",
        "ai.read",
    },
    "integration_service": {
        "suppliers.read",
        "suppliers.read_all",
        "mappings.read",
        "mapping_runs.read",
        "imports.read",
        "imports.write",
        "catalog.read",
        "products.read",
        "products.publish",
        "listings.read",
        "listings.write",
        "audit.read",
        "dashboard.read",
        "ai.read",
    },
}


def has_permission(role: str, permission: str) -> bool:
    """Return True if the given role is explicitly granted the permission (deny-by-default)."""
    return permission in ROLE_PERMISSIONS.get(role, set())


def require_permission(user: User, permission: str) -> None:
    """Raise 403 if the user's role is not explicitly granted the permission."""
    if not has_permission(user.role, permission):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted")


def verify_csrf_origin(request: Request) -> None:
    """Verify Origin/Referer on cookie-authenticated unsafe requests when browser headers are present."""
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    if not request.cookies.get(settings.COOKIE_NAME):
        return
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    candidate = origin
    if not candidate and referer:
        parsed = urlparse(referer)
        if parsed.scheme and parsed.netloc:
            candidate = f"{parsed.scheme}://{parsed.netloc}"
    if candidate and candidate not in settings.CORS_ORIGINS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF origin rejected")


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
    _cookie_doc: str | None = Cookie(default=None, alias=settings.COOKIE_NAME),
) -> User:
    token = request.cookies.get(settings.COOKIE_NAME) or _cookie_doc
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        payload = decode_access_token(token)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired") from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token") from exc

    verify_csrf_origin(request)

    jti = payload.get("jti")
    if jti and await is_jti_revoked(jti):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token revoked")

    user_id: str = payload.get("sub", "")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if int(payload.get("ver", 1)) != int(user.token_version):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session invalidated")
    if user.role not in ROLE_PERMISSIONS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Role not permitted")
    return user


async def require_supplier_access(
    supplier_id: str,
    user: User,
    db: AsyncSession,
    *,
    verify_exists: bool = False,
) -> None:
    """Raise 403 if user cannot access the given supplier (and 404 if verify_exists and missing)."""
    if has_permission(user.role, "suppliers.read_all"):
        if verify_exists:
            sup_res = await db.execute(
                select(Supplier.id).where(
                    Supplier.id == supplier_id,
                    Supplier.tenant_id == user.tenant_id,
                )
            )
            if sup_res.scalar_one_or_none() is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Supplier not found")
        return
    if user.role != "supplier_operator":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Role not permitted")

    result = await db.execute(
        select(SupplierMembership).where(
            SupplierMembership.tenant_id == user.tenant_id,
            SupplierMembership.user_id == user.id,
            SupplierMembership.supplier_id == supplier_id,
        )
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No access to this supplier",
        )


async def get_accessible_supplier_ids(
    user: User,
    db: AsyncSession,
) -> list[str] | None:
    """Return assigned supplier IDs for supplier_operator, or None for explicitly tenant-wide roles."""
    if has_permission(user.role, "suppliers.read_all"):
        return None
    if user.role != "supplier_operator":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not permitted")
    res = await db.execute(
        select(SupplierMembership.supplier_id).where(
            SupplierMembership.tenant_id == user.tenant_id,
            SupplierMembership.user_id == user.id,
        )
    )
    return list(res.scalars().all())
