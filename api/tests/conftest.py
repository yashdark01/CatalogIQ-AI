"""Pytest configuration and shared fixtures."""
from __future__ import annotations

import asyncio
import os
import uuid

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

from app.core.config import settings
from app.core.db import get_db
from app.core.security import hash_password
from app.core.storage import ensure_bucket
from app.main import app
from app.models import Base, Supplier, SupplierMembership, Tenant, User

from sqlalchemy.pool import NullPool

# Point at the test database (replace only the trailing database name)
TEST_DB_URL = (
    settings.DATABASE_URL.rsplit("/", 1)[0] + "/catalogue_test"
)

test_engine = create_async_engine(TEST_DB_URL, echo=False, poolclass=NullPool)
TestSession = async_sessionmaker(test_engine, expire_on_commit=False, class_=AsyncSession)


@pytest_asyncio.fixture(scope="session", autouse=True)
async def setup_db():
    async with test_engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    await ensure_bucket()
    yield
    await test_engine.dispose()


@pytest_asyncio.fixture()
async def db() -> AsyncSession:
    async with TestSession() as session:
        yield session


@pytest_asyncio.fixture()
async def client(db: AsyncSession):
    app.dependency_overrides[get_db] = lambda: db

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as ac:
        yield ac

    app.dependency_overrides.clear()


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _make_tenant(db: AsyncSession, name: str = "Test Tenant") -> Tenant:
    t = Tenant(name=name)
    db.add(t)
    await db.flush()
    return t


async def _make_user(
    db: AsyncSession,
    tenant_id: str,
    email: str = None,
    role: str = "tenant_admin",
    password: str = "testpass123",
) -> User:
    u = User(
        tenant_id=tenant_id,
        email=(email or f"user_{uuid.uuid4().hex[:6]}@test.com").lower(),
        password_hash=hash_password(password),
        role=role,
    )
    db.add(u)
    await db.flush()
    return u


async def _make_supplier(db: AsyncSession, tenant_id: str, name: str = "Test Supplier") -> Supplier:
    s = Supplier(tenant_id=tenant_id, name=name)
    db.add(s)
    await db.flush()
    return s


async def _login(client: AsyncClient, email: str, password: str = "testpass123") -> dict:
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.cookies


pytest_plugins = []
