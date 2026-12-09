"""Shared idempotency reservation and atomic database-only operations."""

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, NamedTuple
from uuid import UUID, uuid4

import psycopg
from fastapi import Request
from psycopg.types.json import Jsonb

from .api import APIError

ResponseData = tuple[int, dict[str, Any]]
IDEMPOTENCY_OPENAPI = {
    "parameters": [{
        "name": "Idempotency-Key", "in": "header", "required": True,
        "schema": {"type": "string", "format": "uuid"},
    }],
}


@dataclass(frozen=True)
class Reservation:
    id: UUID
    fence: int


class Operation(NamedTuple):
    id: UUID
    request_hash: bytes
    state: str
    fence: int
    http_status: int | None
    response_body: dict | None
    expired: bool
    leased: bool


def parse_uuid(value: str) -> UUID:
    parsed = UUID(value)
    if value.lower() != str(parsed):
        raise ValueError("UUID tidak dalam bentuk standar.")
    return parsed


def idempotency_key(request: Request) -> UUID:
    values = request.headers.getlist("idempotency-key")
    if not values:
        raise APIError(400, "IDEMPOTENCY_KEY_REQUIRED", "Header Idempotency-Key diperlukan.")
    try:
        if len(values) == 1:
            return parse_uuid(values[0])
    except ValueError:
        pass
    raise APIError(400, "IDEMPOTENCY_KEY_INVALID", "Idempotency-Key harus berupa UUID.")


def in_progress() -> APIError:
    return APIError(409, "REQUEST_IN_PROGRESS", "Permintaan masih diproses.", retry_after=1)


async def get_operation(
    db: psycopg.AsyncConnection, scope: str, key: UUID, *, lock: bool = False,
) -> Operation | None:
    query = """
        SELECT id, request_hash, state, fence, http_status, response_body,
            expires_at <= clock_timestamp(),
            coalesce(lease_until > clock_timestamp(), false)
        FROM voiceattend.api_operations
        WHERE scope = %s AND key = %s
    """
    if lock:
        query += " FOR UPDATE NOWAIT"
    cursor = await db.execute(query, (scope, key))
    row = await cursor.fetchone()
    return Operation(*row) if row is not None else None


def existing_response(operation: Operation, digest: bytes) -> ResponseData | None:
    if operation.expired:
        raise APIError(409, "IDEMPOTENCY_KEY_EXPIRED", "Jangka waktu retry sudah berakhir.")
    if operation.request_hash != digest:
        raise APIError(409, "IDEMPOTENCY_KEY_REUSED", "Key sudah dipakai untuk payload berbeda.")
    if operation.state == "done":
        if operation.http_status is None or operation.response_body is None:
            raise APIError(500, "INTERNAL_ERROR", "Hasil operasi tidak tersedia.")
        return operation.http_status, operation.response_body
    if operation.leased:
        raise in_progress()
    return None


async def reserve(
    db: psycopg.AsyncConnection, scope: str, key: UUID, digest: bytes, *, lease_seconds: int = 15,
) -> Reservation | ResponseData:
    async with db.transaction():
        cursor = await db.execute(
            """
            WITH stamp AS (SELECT clock_timestamp() AS now)
            INSERT INTO voiceattend.api_operations (
                id, scope, key, request_hash, state, lease_until, fence,
                created_at, expires_at, cleanup_pending
            )
            SELECT %s, %s, %s, %s, 'running', now + make_interval(secs => %s), 1,
                now, now + interval '24 hours', false
            FROM stamp
            ON CONFLICT (scope, key) DO NOTHING
            RETURNING id, fence
            """,
            (uuid4(), scope, key, digest, lease_seconds),
        )
        inserted = await cursor.fetchone()
        if inserted:
            return Reservation(*inserted)

        operation = await get_operation(db, scope, key)
        if operation is None:
            # The row may have been removed by expiry cleanup. Retry the reservation.
            raise in_progress()
        response = existing_response(operation, digest)
        if response is not None:
            return response

        operation = await get_operation(db, scope, key, lock=True)
        if operation is None:
            raise in_progress()
        response = existing_response(operation, digest)
        if response is not None:
            return response
        await db.execute(
            """
            UPDATE voiceattend.api_operations
            SET state = 'running', lease_until = clock_timestamp() + make_interval(secs => %s), fence = %s
            WHERE id = %s
            """,
            (lease_seconds, operation.fence + 1, operation.id),
        )
        return Reservation(operation.id, operation.fence + 1)


async def remove_expired_atomic_operations(db: psycopg.AsyncConnection, scope: str) -> None:
    # These operations have no domain references or external cleanup. Leave
    # rows held by other transactions for a later mutation.
    await db.execute(
        """
        WITH expired AS (
            SELECT id FROM voiceattend.api_operations
            WHERE scope = %s AND expires_at <= statement_timestamp()
            LIMIT 32 FOR UPDATE SKIP LOCKED
        )
        DELETE FROM voiceattend.api_operations WHERE id IN (SELECT id FROM expired)
        """,
        (scope,),
    )


async def run_operation(
    db: psycopg.AsyncConnection, scope: str, key: UUID, payload: dict,
    mutate: Callable[[UUID], Awaitable[ResponseData]], *, referenced: bool = False,
) -> ResponseData:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(canonical).digest()
    try:
        reservation = await reserve(db, scope, key, digest)
        if isinstance(reservation, tuple):
            return reservation

        async with db.transaction():
            operation = await get_operation(db, scope, key, lock=True)
            if operation is None or operation.fence != reservation.fence or not operation.leased or operation.expired:
                raise in_progress()

            # Business rejections raised by the mutation are terminal. If a future
            # mutation raises after writing, undo its writes before recording the error.
            try:
                async with db.transaction():
                    status, body = await mutate(operation.id)
            except APIError as error:
                if not 400 <= error.status < 500:
                    raise
                status, body = error.status, {"error": error.body}

            # The operation row remains locked through COMMIT. The mutation effect
            # and its replay body become visible together or roll back together.
            await db.execute(
                """
                UPDATE voiceattend.api_operations
                SET state = 'done', lease_until = NULL, http_status = %s, response_body = %s
                WHERE id = %s
                """,
                (status, Jsonb(body), operation.id),
            )
            if not referenced:
                await remove_expired_atomic_operations(db, scope)
            return status, body
    except psycopg.errors.LockNotAvailable:
        raise in_progress() from None
