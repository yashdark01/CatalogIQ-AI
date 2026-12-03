from __future__ import annotations

import hashlib
import tempfile
import time
from contextlib import asynccontextmanager
from typing import Any, BinaryIO

import aioboto3
from botocore.exceptions import ClientError

from app.core.config import settings
from app.core.metrics import STORAGE_LATENCY_SECONDS, STORAGE_OPERATIONS_TOTAL

_session = aioboto3.Session()


@asynccontextmanager
async def _track_storage(op: str):
    t0 = time.perf_counter()
    try:
        yield
        STORAGE_OPERATIONS_TOTAL.labels(op, "ok").inc()
    except Exception:
        STORAGE_OPERATIONS_TOTAL.labels(op, "error").inc()
        raise
    finally:
        STORAGE_LATENCY_SECONDS.labels(op).observe(time.perf_counter() - t0)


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
    async with _track_storage("ensure_bucket"):
        async with get_s3_client() as s3:
            try:
                await s3.head_bucket(Bucket=settings.S3_BUCKET)
            except ClientError:
                await s3.create_bucket(Bucket=settings.S3_BUCKET)


async def put_object(key: str, body: bytes, content_type: str) -> None:
    async with _track_storage("put_object"):
        async with get_s3_client() as s3:
            await s3.put_object(
                Bucket=settings.S3_BUCKET,
                Key=key,
                Body=body,
                ContentType=content_type,
            )


async def delete_object(key: str) -> None:
    """Idempotently delete an object from S3/MinIO."""
    async with _track_storage("delete_object"):
        async with get_s3_client() as s3:
            try:
                await s3.delete_object(Bucket=settings.S3_BUCKET, Key=key)
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "")
                if code not in {"NoSuchKey", "404"}:
                    raise


async def head_object(key: str) -> dict:
    async with _track_storage("head_object"):
        async with get_s3_client() as s3:
            return await s3.head_object(Bucket=settings.S3_BUCKET, Key=key)


async def get_object_bytes(key: str) -> bytes:
    """Download an object from S3/MinIO as raw bytes."""
    async with _track_storage("get_object"):
        async with get_s3_client() as s3:
            resp = await s3.get_object(Bucket=settings.S3_BUCKET, Key=key)
            async with resp["Body"] as stream:
                return await stream.read()


async def put_object_stream(key: str, file_obj: BinaryIO, content_type: str) -> None:
    """Upload a file-like stream to S3/MinIO without buffering the entire payload in RAM."""
    file_obj.seek(0)
    async with _track_storage("put_object_stream"):
        async with get_s3_client() as s3:
            await s3.upload_fileobj(
                file_obj,
                settings.S3_BUCKET,
                key,
                ExtraArgs={"ContentType": content_type},
            )


async def download_to_temp_file(
    key: str,
    max_in_memory: int = 2 * 1024 * 1024,
    chunk_size: int = 1024 * 1024,
) -> tempfile.SpooledTemporaryFile:
    """Stream an S3/MinIO object into a SpooledTemporaryFile (spills to disk above max_in_memory)."""
    tmp = tempfile.SpooledTemporaryFile(max_size=max_in_memory, mode="w+b")
    try:
        async with _track_storage("download_to_temp_file"):
            async with get_s3_client() as s3:
                await s3.download_fileobj(settings.S3_BUCKET, key, tmp)
        tmp.seek(0)
        return tmp
    except Exception:
        tmp.close()
        raise


async def spool_upload_file(
    upload: Any,
    max_bytes: int,
    max_in_memory: int = 2 * 1024 * 1024,
    chunk_size: int = 1024 * 1024,
) -> tuple[tempfile.SpooledTemporaryFile, int, str]:
    """
    Stream an UploadFile into a SpooledTemporaryFile while computing byte_size and SHA-256.
    Raises ValueError('PAYLOAD_TOO_LARGE') if max_bytes is exceeded.
    """
    tmp = tempfile.SpooledTemporaryFile(max_size=max_in_memory, mode="w+b")
    hasher = hashlib.sha256()
    byte_size = 0
    try:
        while True:
            chunk = await upload.read(chunk_size)
            if not chunk:
                break
            byte_size += len(chunk)
            if byte_size > max_bytes:
                raise ValueError("PAYLOAD_TOO_LARGE")
            hasher.update(chunk)
            tmp.write(chunk)
        tmp.seek(0)
        return tmp, byte_size, hasher.hexdigest()
    except Exception:
        tmp.close()
        raise
