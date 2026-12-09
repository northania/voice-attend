import asyncio
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from app.api import APIError
from app.spoken_challenge import MODELS
from app.stt import STTService


class STTServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_load_once_and_extract_with_pinned_small_beam5(self):
        samples = object()

        def transcribe(received):
            self.assertIs(received, samples)
            return "kosong nol 0 1.11"

        service = STTService("cpu", Path("fixture-cache"))
        with patch("app.stt.load_transcriber", return_value=transcribe) as load:
            await asyncio.gather(service.initialize(), service.initialize())
            await service.initialize()
        load.assert_called_once_with(Path("fixture-cache/small.pt"), "cpu", MODELS["small"], beam_size=5)
        self.assertEqual(service.status, "ready")
        self.assertEqual(await service.code(samples), "000111")

    async def test_timeout_keeps_worker_busy_until_thread_returns(self):
        entered, release = Event(), Event()

        def transcribe(_samples):
            entered.set()
            release.wait(3)
            return "123456"

        service = STTService("cpu", Path("fixture-cache"))
        with patch("app.stt.load_transcriber", return_value=transcribe):
            await service.initialize()
        with patch("app.stt.INFERENCE_TIMEOUT", 0.05):
            try:
                with self.assertRaises(APIError) as failure:
                    await service.code(object())
                self.assertTrue(entered.is_set())
                self.assertEqual(failure.exception.body["error_code"], "STT_UNAVAILABLE")
                with self.assertRaises(APIError) as busy:
                    await service.transcribe(object())
                self.assertEqual(busy.exception.body["error_code"], "STT_BUSY")
            finally:
                release.set()
        async with asyncio.timeout(2):
            while service._job is not None:
                await asyncio.sleep(0.01)
        self.assertEqual(await service.code(object()), "123456")

    async def test_missing_or_bad_cache_does_not_download_or_expose_details(self):
        service = STTService("cpu", Path("fixture-cache"))
        with patch("app.stt.load_transcriber", side_effect=ValueError("internal path")):
            with self.assertLogs("app.stt", level="WARNING") as logs:
                await service.initialize()
        self.assertEqual(service.status, "unavailable")
        self.assertNotIn("internal path", " ".join(logs.output))
        with self.assertRaises(APIError) as failure:
            await service.code(object())
        self.assertEqual(failure.exception.body["error_code"], "STT_UNAVAILABLE")
