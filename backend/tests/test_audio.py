import asyncio
import io
import shutil
import subprocess
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import time
from unittest.mock import patch

import httpx
import numpy as np

from app.api import APIError
from app.audio import SAMPLE_RATE, assess_quality, decode_pcm, prepare_audio
from app.audio_temp import LEASE_FILE, PREFIX, remove_orphaned_audio, temporary_audio_directory
from app.config import Settings
from app.main import create_app

PATH = "/api/v1/audio/quality"


def synthetic_samples(seconds=3):
    time = np.arange(round(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    envelope = np.where(time % 1.0 < 0.72, 0.2, 0.001)
    return (np.sin(time * 2 * np.pi * 220) * envelope).astype(np.float32)


def wav_bytes(samples):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as destination:
        destination.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        destination.writeframes((samples * 32767).astype("<i2").tobytes())
    return stream.getvalue()


class AudioQualityTests(unittest.TestCase):
    def test_pass_and_exact_duration_limits(self):
        for seconds in (2, 3, 30):
            with self.subTest(seconds=seconds):
                result = assess_quality(synthetic_samples(seconds))
                self.assertTrue(result.accepted)
                self.assertEqual(result.duration_ms, seconds * 1000)

    def test_less_than_one_frame_only_reports_duration(self):
        result = assess_quality(np.zeros(160, dtype=np.float32))
        self.assertEqual(result.issues, ["DURATION_OUT_OF_RANGE"])
        self.assertEqual(result.duration_ms, 10)

    def test_quality_rejections(self):
        for samples, issue in (
            (synthetic_samples(1), "DURATION_OUT_OF_RANGE"),
            (synthetic_samples(31), "DURATION_OUT_OF_RANGE"),
            (synthetic_samples() * 0.001, "VOLUME_TOO_LOW"),
            (np.ones(3 * SAMPLE_RATE, dtype=np.float32), "CLIPPING"),
            (np.zeros(3 * SAMPLE_RATE, dtype=np.float32), "SPEECH_TOO_SHORT"),
            (np.full(3 * SAMPLE_RATE, 0.1, dtype=np.float32), "DYNAMIC_RANGE_LOW"),
        ):
            with self.subTest(issue=issue):
                result = assess_quality(samples)
                self.assertFalse(result.accepted)
                self.assertIn(issue, result.issues)

    def test_decode_timeout_releases_file_and_slot(self):
        paths = []

        def timeout(command, **options):
            path = Path(command[command.index("-i") + 1])
            self.assertTrue(path.is_file())
            self.assertEqual(options["timeout"], 30)
            paths.append(path)
            raise subprocess.TimeoutExpired(command, 30)

        with patch("app.audio.subprocess.run", side_effect=timeout):
            for _ in range(3):
                with self.assertRaises(APIError) as raised:
                    decode_pcm(b"fixture")
                self.assertEqual(raised.exception.body["error_code"], "AUDIO_UNREADABLE")
        self.assertTrue(all(not path.parent.exists() for path in paths))

    def test_startup_recovery_keeps_live_lease_and_removes_abandoned_audio(self):
        with temporary_audio_directory() as active, TemporaryDirectory(dir=active.parent, prefix=PREFIX) as name:
            abandoned = Path(name)
            (abandoned / LEASE_FILE).write_bytes(b"1")
            (abandoned / "audio").write_bytes(b"fixture")
            with (
                patch.object(Path, "glob", return_value=iter((active, abandoned))),
                patch("app.audio_temp.ORPHAN_GRACE_SECONDS", 0),
            ):
                remove_orphaned_audio(active.parent, time() + 1)
            self.assertTrue(active.exists())
            self.assertFalse(abandoned.exists())

    def test_missing_ffmpeg_is_service_unavailable(self):
        with patch("app.audio.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaises(APIError) as raised:
                decode_pcm(b"fixture")
        self.assertEqual(raised.exception.status, 503)


class AudioCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_removes_input_after_request_cancellation(self):
        decoding = Event()
        exit_worker = Event()
        paths = []

        def fake_decode(command, **options):
            paths.append(Path(command[command.index("-i") + 1]))
            decoding.set()
            exit_worker.wait(3)
            return subprocess.CompletedProcess(command, 0, synthetic_samples().tobytes(), b"")

        with patch("app.audio.subprocess.run", side_effect=fake_decode):
            request = asyncio.create_task(prepare_audio(b"fixture"))
            try:
                self.assertTrue(await asyncio.to_thread(decoding.wait, 2))
                request.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await request
                self.assertTrue(paths[0].is_file())
            finally:
                exit_worker.set()
            async with asyncio.timeout(3):
                while paths[0].parent.exists():
                    await asyncio.sleep(0.01)


class AudioHTTPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.object(Settings, "load", return_value=Settings((), None, None, None, None)):
            app = create_app()
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ))

    async def test_multipart_validation_and_size_limits(self):
        response = await self.client.post(PATH, json={})
        self.assertEqual(response.status_code, 415)
        for files in (
            {"other": ("file.wav", b"x")},
            [("audio", ("first.wav", b"x")), ("audio", ("second.wav", b"x"))],
            {"audio": (None, b"not a file")},
        ):
            response = await self.client.post(PATH, files=files)
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["error"]["details"], {"field": "audio"})
        response = await self.client.post(PATH, files={"audio": ("empty.wav", b"")})
        self.assertEqual(response.json()["error"]["error_code"], "AUDIO_UNREADABLE")
        response = await self.client.post(PATH, content=b"broken", headers={
            "Content-Type": "multipart/form-data; boundary=fixture",
        })
        self.assertEqual(response.status_code, 400)
        with patch("app.audio_routes.MAX_BODY_BYTES", 150), patch("app.audio_routes.MAX_AUDIO_BYTES", 5):
            too_large = await self.client.post(PATH, files={"audio": ("audio", b"x" * 10)})
            self.assertEqual(too_large.status_code, 413)

        async def multipart_chunks():
            yield b"--test\r\nContent-Disposition: form-data; name=audio; filename=a\r\n\r\n"
            yield b"x" * 6
            yield b"\r\n--test--\r\n"

        headers = {"Content-Type": "multipart/form-data; boundary=test"}
        with patch("app.audio_routes.MAX_AUDIO_BYTES", 5):
            self.assertEqual((await self.client.post(PATH, content=multipart_chunks(), headers=headers)).status_code, 413)
        with patch("app.audio_routes.MAX_BODY_BYTES", 80):
            self.assertEqual((await self.client.post(PATH, content=multipart_chunks(), headers=headers)).status_code, 413)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg tidak tersedia")
    async def test_real_ffmpeg_uses_bytes_and_returns_quality_only(self):
        response = await self.client.post(
            PATH, files={"audio": ("wrong.png", wav_bytes(synthetic_samples()), "image/png")},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"data": {"accepted": True, "duration_ms": 3000, "issues": []}})
        self.assertEqual(response.headers["cache-control"], "no-store")

        bad = await self.client.post(PATH, files={"audio": ("spoof.wav", b"not audio", "audio/wav")})
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(bad.json()["error"]["error_code"], "AUDIO_UNREADABLE")

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg tidak tersedia")
    async def test_real_ffmpeg_decoding_cap(self):
        samples, result = await prepare_audio(wav_bytes(synthetic_samples(65)))
        self.assertEqual(samples.shape, (60 * SAMPLE_RATE,))
        self.assertEqual(samples.dtype, np.float32)
        self.assertIn("DURATION_OUT_OF_RANGE", result.issues)
