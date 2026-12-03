from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from app.core.config import settings

_hasher = PasswordHash([Argon2Hasher()])


def hash_password(plain: str) -> str:
    return _hasher.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    return _hasher.verify(plain, hashed)


def create_access_token(
    sub: str,
    tenant_id: str,
    role: str,
    token_version: int = 1,
) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": sub,
        "tenant_id": tenant_id,
        "role": role,
        "ver": token_version,
        "jti": str(uuid.uuid4()),
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "iat": now,
        "exp": now + timedelta(hours=settings.JWT_EXPIRE_HOURS),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256")


def decode_access_token(token: str) -> dict:
    return jwt.decode(
        token,
        settings.JWT_SECRET,
        algorithms=["HS256"],
        issuer=settings.JWT_ISSUER,
        audience=settings.JWT_AUDIENCE,
    )


async def revoke_jti(jti: str, exp_ts: int | float | None = None) -> None:
    """Persist a revoked JWT ID in Redis until token expiry."""
    if not jti:
        return
    from app.core.redis import get_redis

    now_ts = datetime.now(timezone.utc).timestamp()
    ttl = max(60, int((exp_ts or (now_ts + settings.JWT_EXPIRE_HOURS * 3600)) - now_ts))
    r = await get_redis()
    await r.set(f"revoked:jti:{jti}", "1", ex=ttl)


async def is_jti_revoked(jti: str | None) -> bool:
    """Check whether a JWT ID has been explicitly revoked."""
    if not jti:
        return False
    from app.core.redis import get_redis

    r = await get_redis()
    return bool(await r.exists(f"revoked:jti:{jti}"))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
