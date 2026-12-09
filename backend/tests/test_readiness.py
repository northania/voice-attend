import socket
import unittest
from unittest.mock import patch

import httpx

from app.config import Settings
from app.connections import database_status, make_database_pool, storage_status
from app.main import create_app


class ReadinessTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_configuration_keeps_liveness_available(self):
        with patch.object(Settings, "load", return_value=Settings((), None, None, None, None)):
            app = create_app()
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                live = await client.get("/api/v1/health/live")
                readiness = await client.get("/api/v1/health")
        self.assertEqual(live.status_code, 200)
        self.assertEqual(readiness.status_code, 503)
        self.assertEqual(
            readiness.json()["error"]["details"],
            {"database": "not_configured", "storage": "not_configured", "model": "not_checked", "stt": "not_configured"},
        )

    async def test_failed_connection_and_pool_shutdown(self):
        # Reserve a loopback port without listening or using any external host.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            pool = make_database_pool(f"postgresql://voiceattend_app@127.0.0.1:{port}/postgres")
            async with pool:
                self.assertEqual(await database_status(pool), "unavailable")
            self.assertTrue(pool.closed)

    def test_rejects_postgres_login_and_unsupported_connection_options(self):
        for url in (
            "postgresql://postgres:fixture-password@localhost/postgres",
            "postgresql://voiceattend_app@localhost/postgres?user=postgres",
            "postgresql://voiceattend_app@localhost/postgres?host=/tmp",
            "postgresql://voiceattend_app@localhost:6543/postgres",
            "postgresql://voiceattend_app@localhost/postgres?port=5432,6543",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError) as error:
                make_database_pool(url)
            self.assertNotIn("fixture-password", str(error.exception))

    async def test_storage_bucket_metadata_only(self):
        for code, body, expected in (
            (200, {"id": "enrollment-audio", "public": False}, "ready"),
            (200, {"id": "enrollment-audio", "public": True}, "bucket_public"),
            (200, {"id": "other", "public": False}, "unavailable"),
            (200, {"id": "enrollment-audio", "public": "false"}, "unavailable"),
            (404, {}, "bucket_missing"),
            (401, {"message": "upstream fixture"}, "unavailable"),
            (503, {}, "unavailable"),
        ):
            with self.subTest(code=code, body=body):
                def respond(request):
                    self.assertEqual(request.method, "GET")
                    self.assertEqual(request.url.path, "/storage/v1/bucket/enrollment-audio")
                    self.assertEqual(request.headers["apikey"], "sb_secret_fixture")
                    self.assertNotIn("authorization", request.headers)
                    return httpx.Response(code, json=body)

                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(respond),
                    base_url="https://storage.invalid",
                    headers={"apikey": "sb_secret_fixture"},
                ) as client:
                    self.assertEqual(await storage_status(client), expected)

    async def test_integrated_readiness_and_client_cleanup_with_mock_probes(self):
        settings = Settings((), None, "https://storage.invalid", "sb_secret_fixture", None, challenge_key=bytes(32))
        with patch.object(Settings, "load", return_value=settings):
            app = create_app()
        transport = httpx.MockTransport(
            lambda _: httpx.Response(200, json={"id": "enrollment-audio", "public": False})
        )
        storage = httpx.AsyncClient(base_url=settings.supabase_url, transport=transport)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            with patch("app.connections.httpx.AsyncClient", return_value=storage):
                async with app.router.lifespan_context(app):
                    with patch("app.health.database_status", return_value="ready"):
                        self.assertEqual((await client.get("/api/v1/health")).status_code, 503)
                        app.state.stt.status = "ready"
                        readiness = await client.get("/api/v1/health")
                        self.assertEqual(readiness.status_code, 200)
                        self.assertEqual(readiness.json()["data"]["details"]["model"], "not_checked")
                    with patch("app.health.database_status", return_value="migration_missing"):
                        readiness = await client.get("/api/v1/health")
                        self.assertEqual(readiness.status_code, 503)
                        self.assertEqual(
                            readiness.json()["error"]["details"]["database"], "migration_missing"
                        )
        self.assertTrue(storage.is_closed)


if __name__ == "__main__":
    unittest.main()
