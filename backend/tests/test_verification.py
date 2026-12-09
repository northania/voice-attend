import math
import unittest
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import numpy as np

from app.audio import AudioQuality
from app.config import Settings
from app.main import create_app
from app.model import ModelInferenceError, ModelUnavailable
from app.operations import Reservation
from app.stt import stt_busy, stt_unavailable
from app.verification_score import decide, score_profiles
from app.verification_store import Attempt, VerificationStore

BASE = "http://127.0.0.1:8000"
AUDIO = b"synthetic test bytes"
PASSED = (np.zeros(48000, dtype=np.float32), AudioQuality(True, 3000, []))
REJECTED = (np.zeros(4800, dtype=np.float32), AudioQuality(False, 300, ["DURATION_OUT_OF_RANGE"]))
FIXTURE_KEY = b"\x11" * 32


class ScoringTests(unittest.TestCase):
    def test_unrounded_thresholds(self):
        for score, margin, expected in (
            (math.nextafter(0.20, 0), 1.0, "TOLAK"),
            (0.20, 1.0, "ULANGI"),
            (math.nextafter(0.30, 0), 1.0, "ULANGI"),
            (0.30, math.nextafter(0.05, 0), "ULANGI"),
            (0.30, 0.05, "HADIR"),
            (0.30, math.nextafter(0.05, 1), "HADIR"),
            (1.0, -0.01, "ULANGI"),
        ):
            with self.subTest(score=score, margin=margin):
                self.assertEqual(decide(score, margin).result, expected)

    def test_cosine_compares_all_profiles_and_handles_no_competitor(self):
        student, first, second = uuid4(), uuid4(), uuid4()
        query = np.zeros(192, dtype=np.float32)
        query[0] = 1

        def profile(score, scale=1):
            vector = np.zeros(192)
            vector[:2] = (score * scale, math.sqrt(1 - score**2) * scale)
            return vector.tolist()

        single = score_profiles(query, student, [(student, profile(0.55, 2))])
        self.assertEqual(single.result, "HADIR")
        self.assertAlmostEqual(single.claim_score, 0.55)
        self.assertEqual(single.margin, 1.0)
        close = score_profiles(query, student, [(first, profile(0.4)), (student, profile(0.55)), (second, profile(0.52))])
        self.assertEqual(close.result, "ULANGI")
        self.assertAlmostEqual(close.margin, 0.03)
        rejected = score_profiles(query, student, [(first, profile(-0.2)), (student, profile(0.19))])
        self.assertEqual(rejected.result, "TOLAK")
        with self.assertRaises(ModelInferenceError):
            score_profiles(query, student, [(student, [0] * 192)])


class VerificationMockTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.object(Settings, "load", return_value=Settings((), None, None, None, None)):
            self.app = create_app()
        self.app.state.database = None
        self.app.state.model = AsyncMock()
        self.app.state.stt = AsyncMock()
        self.app.state.stt.code.return_value = "000111"
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url=BASE,
        ))
        self.student = uuid4()
        self.challenge = uuid4()
        self.path = f"/api/v1/sessions/{uuid4()}/verifications"
        self.headers = {"Idempotency-Key": str(uuid4())}

    async def post(self, *, headers=None, student=None, with_challenge=True):
        data = {"student_id": str(self.student if student is None else student)}
        if with_challenge:
            data["challenge_id"] = str(self.challenge)
        return await self.client.post(
            self.path, data=data,
            files={"audio": ("fixture", AUDIO)}, headers=self.headers if headers is None else headers,
        )

    async def test_rejects_invalid_identity_key_and_unavailable_database(self):
        missing_key = await self.post(headers={})
        invalid = await self.post(student="untrusted name")
        self.assertEqual(missing_key.status_code, 400)
        self.assertEqual(invalid.json()["error"]["details"], {"field": "student_id"})
        missing_challenge = await self.post(with_challenge=False)
        self.assertEqual(missing_challenge.status_code, 422)
        self.assertEqual(missing_challenge.json()["error"]["details"], {"field": "challenge_id"})
        response = await self.post()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["error_code"], "VERIFICATION_UNAVAILABLE")
        self.app.state.model.embedding.assert_not_awaited()

    async def test_model_errors_are_retryable_and_sanitized(self):
        for model_error in (ModelUnavailable("internal model path"), ModelInferenceError("internal model path")):
            store = AsyncMock(spec=VerificationStore)
            store.reserve.return_value = Reservation(uuid4(), 1)
            store.admit.return_value = Attempt(uuid4(), datetime.now(UTC), b"fixture")
            self.app.state.model.embedding.side_effect = model_error
            with (
                patch("app.verification.VerificationStore", return_value=store),
                patch("app.verification.prepare_audio", return_value=PASSED),
                patch("app.verification.decrypt_code", return_value="000111"),
            ):
                response = await self.post()
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("internal model path", response.text)
            store.fail.assert_awaited_once()
            store.complete.assert_not_awaited()

    async def test_code_outcomes_never_run_ecapa_without_a_match(self):
        for extracted, state in (("000112", "mismatch"), (None, "unreadable")):
            store = AsyncMock(spec=VerificationStore)
            store.reserve.return_value = Reservation(uuid4(), 1)
            store.admit.return_value = Attempt(uuid4(), datetime.now(UTC), b"fixture")
            store.complete.return_value = {"data": {"code_check": state, "model_result": None}}
            self.app.state.stt.code.return_value = extracted
            with (
                patch("app.verification.VerificationStore", return_value=store),
                patch("app.verification.prepare_audio", return_value=PASSED),
                patch("app.verification.decrypt_code", return_value="000111"),
            ):
                response = await self.post()
            self.assertEqual(response.status_code, 200)
            self.assertEqual(store.complete.await_args.args[-2:], (None, state))
        self.app.state.model.embedding.assert_not_awaited()

    async def test_stt_errors_are_retryable_without_ecapa(self):
        for failure in (stt_busy(), stt_unavailable()):
            store = AsyncMock(spec=VerificationStore)
            store.reserve.return_value = Reservation(uuid4(), 1)
            store.admit.return_value = Attempt(uuid4(), datetime.now(UTC), b"fixture")
            self.app.state.stt.code.side_effect = failure
            with (
                patch("app.verification.VerificationStore", return_value=store),
                patch("app.verification.prepare_audio", return_value=PASSED),
                patch("app.verification.decrypt_code", return_value="000111"),
            ):
                response = await self.post()
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["error"]["error_code"], failure.body["error_code"])
            store.fail.assert_awaited_once()
            store.complete.assert_not_awaited()
        self.app.state.model.embedding.assert_not_awaited()
