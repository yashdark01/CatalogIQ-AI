"""Seed script: creates one tenant, one admin user, and one supplier.

Usage:
    docker compose run --rm api uv run python -m app.scripts.seed
"""
from __future__ import annotations

import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

from app.core.config import settings
from app.core.security import hash_password
from app.models import Supplier, Tenant, User


async def seed() -> None:
    engine = create_async_engine(settings.DATABASE_URL)
    Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async with Session() as db:
        existing = (
            await db.execute(
                select(User).where(User.email == settings.SEED_ADMIN_EMAIL.lower())
            )
        ).scalars().first()
        if existing is not None:
            print(f"✓ Already seeded: {existing.email} (tenant {existing.tenant_id})")
            await engine.dispose()
            return

        tenant = Tenant(name="Demo Tenant")
        db.add(tenant)
        await db.flush()

        user = User(
            tenant_id=tenant.id,
            email=settings.SEED_ADMIN_EMAIL.lower(),
            password_hash=hash_password(settings.SEED_ADMIN_PASSWORD),
            role="tenant_admin",
        )
        db.add(user)

        supplier = Supplier(tenant_id=tenant.id, name="Demo Supplier")
        db.add(supplier)

        await db.commit()
        print(f"✓ Tenant:   {tenant.id}  ({tenant.name})")
        print(f"✓ Admin:    {user.email}")
        print(f"✓ Supplier: {supplier.id}  ({supplier.name})")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed())
