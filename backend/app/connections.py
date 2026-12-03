import asyncio
import logging
import re
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg_pool import AsyncConnectionPool

from .config import Settings

REQUIRED_MIGRATION = "20261203000100"
ENROLLMENT_BUCKET = "enrollment-audio"

BACKEND_IDENTITY = """
    SELECT session_user = 'voiceattend_app'
        AND current_user = 'voiceattend_app'
        AND NOT rolsuper
        AND NOT rolbypassrls
        AND pg_catalog.pg_has_role(current_user, 'voiceattend_backend', 'USAGE')
    FROM pg_catalog.pg_roles
    WHERE rolname = current_user
"""


def make_database_pool(database_url: str) -> AsyncConnectionPool:
    try:
        params = conninfo_to_dict(database_url)
    except psycopg.ProgrammingError:
        raise ValueError("DATABASE_URL bukan URI PostgreSQL yang valid.") from None
    if not re.fullmatch(r"voiceattend_app(?:\.[a-z0-9]+)?", params.get("user", "")):
        raise ValueError("DATABASE_URL harus memakai login voiceattend_app.")
    if not re.fullmatch(r"[a-zA-Z0-9.:-]+", params.get("host", "")):
        raise ValueError("DATABASE_URL harus memakai satu hostname TCP.")
    port = params.get("port") or "5432"
    if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
        raise ValueError("DATABASE_URL harus memakai satu port TCP yang valid.")
    if int(port) == 6543:
        raise ValueError("DATABASE_URL harus memakai Direct connection atau Session pooler.")

    # The driver and pool may log raw PostgreSQL errors and connection details.
    logging.getLogger("psycopg").disabled = True
    logging.getLogger("psycopg.pool").disabled = True
    return AsyncConnectionPool(
        database_url,
        kwargs={
            "autocommit": True,
            "connect_timeout": 3,
            "port": port,
            "sslmode": "verify-full",
            "sslrootcert": params.get("sslrootcert") or "system",
            "gssencmode": "disable",
        },
        name="voiceattend",
        min_size=0,
        max_size=4,
        max_waiting=8,
        timeout=3,
        reconnect_timeout=5,
        open=False,
    )


@asynccontextmanager
async def open_connections(settings: Settings):
    async with AsyncExitStack() as stack:
        database = None
        if settings.database_url:
            database = make_database_pool(settings.database_url)
            await stack.enter_async_context(database)

        storage = None
        if settings.supabase_url and settings.supabase_storage_key:
            storage = await stack.enter_async_context(
                httpx.AsyncClient(
                    base_url=settings.supabase_url,
                    headers={"apikey": settings.supabase_storage_key},
                    timeout=httpx.Timeout(3.0),
                    follow_redirects=False,
                )
            )
        yield database, storage


async def database_status(pool: AsyncConnectionPool | None) -> str:
    if pool is None:
        return "not_configured"
    try:
        async with asyncio.timeout(5), pool.connection() as connection:
            cursor = await connection.execute(BACKEND_IDENTITY)
            if await cursor.fetchone() != (True,):
                return "invalid_role"
            cursor = await connection.execute(
                """
                SELECT EXISTS (
                    SELECT 1 FROM voiceattend.schema_migrations WHERE version = %s
                )
                """,
                (REQUIRED_MIGRATION,),
            )
            return "ready" if await cursor.fetchone() == (True,) else "migration_missing"
    except (psycopg.errors.UndefinedTable, psycopg.errors.InvalidSchemaName):
        return "migration_missing"
    except psycopg.errors.InsufficientPrivilege:
        return "access_denied"
    except (psycopg.Error, TimeoutError, OSError):
        return "unavailable"


async def storage_status(client: httpx.AsyncClient | None) -> str:
    if client is None:
        return "not_configured"
    try:
        async with asyncio.timeout(4):
            response = await client.get(f"/storage/v1/bucket/{ENROLLMENT_BUCKET}")
            if response.status_code == 404:
                return "bucket_missing"
            response.raise_for_status()
            bucket = response.json()
    except (httpx.HTTPError, TimeoutError, ValueError):
        return "unavailable"

    if not isinstance(bucket, dict) or bucket.get("id") != ENROLLMENT_BUCKET:
        return "unavailable"
    if bucket.get("public") is True:
        return "bucket_public"
    return "ready" if bucket.get("public") is False else "unavailable"
