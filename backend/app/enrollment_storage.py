"""Private Supabase object writes and recovery for abandoned enrollment uploads."""

import asyncio
import logging
import re
from uuid import UUID

import httpx

from .api import APIError
from .connections import ENROLLMENT_BUCKET, storage_status
from .enrollment_store import EnrollmentStore, enrollment_unavailable

OBJECT_ROOT = f"/storage/v1/object/{ENROLLMENT_BUCKET}"
KEY_FORMAT = re.compile(r"enrollments/[0-9a-f-]{36}/[1-9][0-9]*/K0[123]\.wav")
logger = logging.getLogger(__name__)


async def upload_recording(client: httpx.AsyncClient, key: str, data: bytes) -> None:
    try:
        async with asyncio.timeout(8):
            response = await client.post(
                f"{OBJECT_ROOT}/{key}", content=data,
                headers={"Content-Type": "audio/wav", "x-upsert": "false"},
            )
            response.raise_for_status()
            result = response.json()
        if not isinstance(result, dict) or result.get("Key") != f"{ENROLLMENT_BUCKET}/{key}":
            raise enrollment_unavailable()
    except (httpx.HTTPError, ValueError, TimeoutError):
        raise enrollment_unavailable() from None


async def sweep_operation(
    store: EnrollmentStore, client: httpx.AsyncClient, operation_id: UUID, *, storage_ready: bool = True,
) -> None:
    keys, expired = await store.recoverable_keys(operation_id)
    if not storage_ready:
        return
    # Limit deletion to this application's exact, random operation prefix.
    safe_keys = [
        key for key in keys if key.startswith(f"enrollments/{operation_id}/") and KEY_FORMAT.fullmatch(key)
    ]
    for start in range(0, len(safe_keys), 50):
        batch = safe_keys[start:start + 50]
        async with asyncio.timeout(8):
            response = await client.request("DELETE", OBJECT_ROOT, json={"prefixes": batch})
            response.raise_for_status()
        # Repeat idempotent deletes throughout the replay window to catch an
        # upload whose remote write completed after an earlier timeout/delete.
        if expired:
            await store.retire_keys(operation_id, batch)


async def recover_enrollments(store: EnrollmentStore, client: httpx.AsyncClient) -> None:
    after = None
    while True:
        try:
            operations = await store.recovery_page(after)
            after = operations[-1] if operations else None
            if operations:
                ready = await storage_status(client) == "ready"
                for operation_id in operations:
                    try:
                        await sweep_operation(store, client, operation_id, storage_ready=ready)
                    except (httpx.HTTPError, APIError, TimeoutError):
                        logger.warning("Cleanup objek enrollment tertunda.")
        except APIError:
            logger.warning("Jurnal cleanup enrollment belum dapat dibaca.")
        await asyncio.sleep(15)
