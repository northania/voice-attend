import asyncio
import contextlib
import os
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

import httpx
import numpy as np

from app.config import Settings
from app.main import create_app
from app.model import (
    EMBEDDING_DIM, MODEL_REVISION, ModelInferenceError, ModelService,
    ModelUnavailable, model_snapshot,
)

from test_audio import synthetic_samples


class MockedModelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.service = ModelService("cpu", Path("unused"))
        self.runtime = Mock()
        self.runtime.inference_mode.side_effect = contextlib.nullcontext
        self.model = Mock()
        self.model.encode_batch.return_value.reshape.return_value.cpu.return_value.numpy.return_value = np.ones(
            EMBEDDING_DIM, dtype=np.float32,
        )

    async def test_missing_model_and_inference_failure(self):
        with self.assertRaises(ModelUnavailable):
            await self.service.embedding(synthetic_samples())
        with patch("app.model.load_classifier", side_effect=ImportError):
            await self.service.initialize()
        self.assertEqual(self.service.status, "unavailable")

        service = ModelService("cpu", Path("unused"))
        with patch("app.model.load_classifier", return_value=(self.runtime, self.model)):
            await service.initialize()
        self.model.encode_batch.side_effect = RuntimeError("fixture error details")
        with self.assertRaisesRegex(ModelInferenceError, "^Inferensi model gagal"):
            await service.embedding(synthetic_samples())

    async def test_once_embedding_and_voiceprint(self):
        with patch("app.model.load_classifier", return_value=(self.runtime, self.model)) as load:
            await asyncio.gather(self.service.initialize(), self.service.initialize())
            load.assert_called_once_with("cpu", Path("unused"))
        self.assertEqual(self.service.status, "ready")
        audio = synthetic_samples()
        embedding = await self.service.embedding(audio)
        self.assertEqual(embedding.shape, (192,))
        self.assertAlmostEqual(float(np.linalg.norm(embedding)), 1.0, places=6)

        vectors = np.eye(3, 192, dtype=np.float32) * np.array([[2], [3], [4]], dtype=np.float32)
        values = self.model.encode_batch.return_value.reshape.return_value.cpu.return_value.numpy
        values.side_effect = iter(vectors)
        voiceprint = await self.service.voiceprint((audio, audio, audio))
        np.testing.assert_allclose(voiceprint[:3], np.full(3, 1 / np.sqrt(3)), atol=1e-6)
        np.testing.assert_array_equal(voiceprint[3:], 0)
        self.assertEqual(self.runtime.inference_mode.call_count, 2)
        with self.assertRaises(ValueError):
            await self.service.voiceprint((audio, audio))

    async def test_concurrent_inference_remains_bounded_after_cancellation(self):
        started, can_finish, finished = Event(), Event(), Event()
        original_result = self.model.encode_batch.return_value

        def slow_encode(_):
            started.set()
            can_finish.wait(3)
            finished.set()
            return original_result

        self.model.encode_batch.side_effect = slow_encode
        with patch("app.model.load_classifier", return_value=(self.runtime, self.model)):
            await self.service.initialize()
        task = asyncio.create_task(self.service.embedding(synthetic_samples()))
        try:
            self.assertTrue(await asyncio.to_thread(started.wait, 2))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            with self.assertRaises(ModelUnavailable):
                await self.service.embedding(synthetic_samples())
        finally:
            can_finish.set()
        self.assertTrue(await asyncio.to_thread(finished.wait, 2))
        self.model.encode_batch.assert_called_once()

    def test_model_revision_and_download_policy(self):
        with tempfile.TemporaryDirectory() as cache:
            download = Mock(return_value=cache)
            hub = SimpleNamespace(snapshot_download=download)
            with patch.dict("sys.modules", {"huggingface_hub": hub}):
                with self.assertRaises(ModelUnavailable):
                    model_snapshot(Path(cache))
                self.assertEqual(download.call_args.kwargs["revision"], MODEL_REVISION)
                self.assertTrue(download.call_args.kwargs["local_files_only"])
                self.assertFalse(download.call_args.kwargs["token"])
                self.assertNotIn("*.py", download.call_args.kwargs["allow_patterns"])

    async def test_health_responds_while_loading_or_unavailable(self):
        started, can_finish = Event(), Event()

        def missing_model(*_):
            started.set()
            can_finish.wait(3)
            raise ModelUnavailable("Fixture cache missing")

        with patch.object(Settings, "load", return_value=Settings((), None, None, None, None, "cpu")):
            app = create_app()
        with (
            patch("app.model.load_classifier", side_effect=missing_model),
            patch("app.health.database_status", return_value="ready"),
            patch("app.health.storage_status", return_value="ready"),
        ):
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test",
            ) as client:
                try:
                    self.assertTrue(await asyncio.to_thread(started.wait, 2))
                    self.assertEqual((await client.get("/api/v1/health/live")).status_code, 200)
                    readiness = await client.get("/api/v1/health")
                    self.assertEqual(readiness.status_code, 503)
                    self.assertEqual(readiness.json()["error"]["details"]["model"], "loading")
                finally:
                    can_finish.set()
                async with asyncio.timeout(2):
                    while app.state.model.status == "loading":
                        await asyncio.sleep(0.01)
                readiness = await client.get("/api/v1/health")
                self.assertEqual(readiness.status_code, 503)
                self.assertEqual(readiness.json()["error"]["details"]["model"], "unavailable")


@unittest.skipUnless(os.environ.get("VOICEATTEND_TEST_MODEL_CACHE"), "Cache model nyata belum dipilih")
class RealModelTests(unittest.IsolatedAsyncioTestCase):
    async def test_pinned_cpu_embedding_and_three_clip_voiceprint(self):
        service = ModelService("cpu", Path(os.environ["VOICEATTEND_TEST_MODEL_CACHE"]))
        await service.initialize()
        self.assertEqual(service.status, "ready")
        audio = synthetic_samples()
        for vector in (await service.embedding(audio), await service.voiceprint((audio, np.roll(audio, 120), audio))):
            self.assertEqual(vector.shape, (192,))
            self.assertTrue(np.isfinite(vector).all())
            self.assertAlmostEqual(float(np.linalg.norm(vector)), 1, places=6)
