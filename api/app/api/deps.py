from __future__ import annotations

import jwt
from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.security import decode_access_token
from app.models import SupplierMembership, User

IMPORT_ALLOWED_ROLES = {"tenant_admin", "catalogue_manager", "supplier_operator"}
SUPPLIER_FULL_ACCESS_ROLES = {"tenant_admin", "catalogue_manager"}


async def get_current_user(
    db: AsyncSession = Depends(get_db),
    catalogue_session: str | None = Cookie(default=None),
) -> User:
    if not catalogue_session:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        payload = decode_access_token(catalogue_session)
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired")
    except jwt.PyJWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    user_id: str = payload.get("sub", "")
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user


async def require_supplier_access(
    supplier_id: str,
    user: User,
    db: AsyncSession,
) -> None:
    """Raise 403 if user cannot access the given supplier."""
    if user.role in SUPPLIER_FULL_ACCESS_ROLES:
        return
    if user.role not in IMPORT_ALLOWED_ROLES:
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
    """Return assigned supplier IDs for supplier_operator, or None for tenant-wide roles."""
    if user.role != "supplier_operator":
        return None
    res = await db.execute(
        select(SupplierMembership.supplier_id).where(
            SupplierMembership.tenant_id == user.tenant_id,
            SupplierMembership.user_id == user.id,
        )
    )
    return list(res.scalars().all())
