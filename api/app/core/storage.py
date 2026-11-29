from __future__ import annotations

from contextlib import asynccontextmanager

import aioboto3
from botocore.exceptions import ClientError

from app.core.config import settings

_session = aioboto3.Session()


@asynccontextmanager
async def get_s3_client():
    async with _session.client(
        "s3",
        endpoint_url=settings.S3_ENDPOINT,
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
        config=__import__("botocore").config.Config(
            s3={"addressing_style": "path"}
        ),
    ) as client:
        yield client


async def ensure_bucket() -> None:
    async with get_s3_client() as s3:
        try:
            await s3.head_bucket(Bucket=settings.S3_BUCKET)
        except ClientError:
            await s3.create_bucket(Bucket=settings.S3_BUCKET)


async def put_object(key: str, body: bytes, content_type: str) -> None:
    async with get_s3_client() as s3:
        await s3.put_object(
            Bucket=settings.S3_BUCKET,
            Key=key,
            Body=body,
            ContentType=content_type,
        )


async def head_object(key: str) -> dict:
    async with get_s3_client() as s3:
        return await s3.head_object(Bucket=settings.S3_BUCKET, Key=key)


async def get_object_bytes(key: str) -> bytes:
    """Download an object from S3/MinIO as raw bytes."""
    async with get_s3_client() as s3:
        resp = await s3.get_object(Bucket=settings.S3_BUCKET, Key=key)
        async with resp["Body"] as stream:
            return await stream.read()
