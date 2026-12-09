import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import numpy as np

from app.audio import AudioQuality
from app.api import APIError
from app.config import Settings
from app.enrollment_store import EnrollmentStore
from app.enrollment import CONSENT_VERSION
from app.enrollment_speech import PROMPTS
from app.main import create_app
from app.model import ModelInferenceError, ModelUnavailable
from app.operations import Reservation
from app.stt import stt_busy, stt_unavailable

PATH = "/api/v1/enrollments"
FORM = {"name": "Mahasiswa Fixture", "nim": "0000000010", "consent_accepted": "true", "consent_version": CONSENT_VERSION}
FILES = [(f"audio_{n}", (f"fixture{n}.wav", f"fixture audio {n}".encode())) for n in range(1, 4)]
PCM = np.zeros(48000, dtype=np.float32)
PASSED = (PCM, AudioQuality(True, 3000, []))


def fixture_transcripts(form):
    return [template.format(name=form["name"], nim=form["nim"]) for template in PROMPTS.values()]


class EnrollmentMockTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.object(Settings, "load", return_value=Settings((), None, None, None, None)):
            self.app = create_app()
        self.app.state.database = None
        self.app.state.storage = None
        self.app.state.stt = AsyncMock()
        self.app.state.stt.transcribe.side_effect = fixture_transcripts(FORM)
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test",
        ))
        self.headers = {"Idempotency-Key": str(uuid4())}

    async def post(self, form=FORM, files=FILES, headers=None):
        return await self.client.post(PATH, data=form, files=files, headers=self.headers if headers is None else headers)

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.json()["error"]["error_code"], code)

    async def test_identity_consent_and_exact_multipart(self):
        for form, files, code in (
            (FORM | {"nim": "１２３４５６７８９０"}, FILES, "VALIDATION_ERROR"),
            (FORM | {"name": " "}, FILES, "VALIDATION_ERROR"),
            (FORM | {"name": "---"}, FILES, "VALIDATION_ERROR"),
            (FORM | {"expected_text": "isi bebas"}, FILES, "VALIDATION_ERROR"),
            (FORM | {"consent_accepted": "false"}, FILES, "CONSENT_REQUIRED"),
            ({key: value for key, value in FORM.items() if key != "consent_accepted"}, FILES, "CONSENT_REQUIRED"),
            (FORM, FILES[:2], "VALIDATION_ERROR"),
            (FORM, FILES + [FILES[0]], "VALIDATION_ERROR"),
            (FORM, FILES + [("audio_4", ("extra.wav", b"extra"))], "VALIDATION_ERROR"),
        ):
            with self.subTest(form=form, slots=len(files)):
                self.assert_error(await self.post(form, files), 422, code)
        self.assert_error(await self.post(headers={}), 400, "IDEMPOTENCY_KEY_REQUIRED")
        self.assert_error(await self.post(), 503, "ENROLLMENT_UNAVAILABLE")

    async def test_bad_quality_does_not_invoke_model_or_upload(self):
        fake = AsyncMock(spec=EnrollmentStore)
        attempt = Reservation(uuid4(), 1)
        fake.reserve.return_value = attempt
        self.app.state.model = AsyncMock()
        with (
            patch("app.enrollment.EnrollmentStore", return_value=fake),
            patch("app.enrollment.prepare_audio", side_effect=[PASSED, (PCM, AudioQuality(False, 3000, ["CLIPPING"])), PASSED]),
        ):
            response = await self.post()
        self.assert_error(response, 422, "AUDIO_QUALITY_FAILED")
        self.assertEqual(response.json()["error"]["details"], {"slots": {"K02": ["CLIPPING"]}})
        self.app.state.model.voiceprint.assert_not_awaited()
        self.app.state.stt.transcribe.assert_not_awaited()
        fake.finalize.assert_not_awaited()
        fake.finish_failure.assert_awaited_once()

    async def test_model_unavailable_busy_and_inference_error(self):
        for failure in (ModelUnavailable("unavailable"), ModelUnavailable("busy"), ModelInferenceError("fixture error")):
            fake = AsyncMock(spec=EnrollmentStore)
            fake.reserve.return_value = Reservation(uuid4(), 1)
            self.app.state.model = AsyncMock()
            self.app.state.stt.transcribe.side_effect = fixture_transcripts(FORM)
            self.app.state.model.voiceprint.side_effect = failure
            with (
                patch("app.enrollment.EnrollmentStore", return_value=fake),
                patch("app.enrollment.prepare_audio", return_value=PASSED),
                patch("app.enrollment.upload_recording") as upload,
            ):
                response = await self.post()
            self.assert_error(response, 503, "ENROLLMENT_UNAVAILABLE")
            self.assertNotIn(str(failure), response.text)
            upload.assert_not_awaited()
            fake.finalize.assert_not_awaited()
            fake.finish_failure.assert_awaited_once()

    async def test_public_prompts_match_backend_and_have_no_identity_values(self):
        response = await self.client.get(PATH + "/prompts")
        self.assertEqual(response.status_code, 200)
        slots = response.json()["data"]["slots"]
        self.assertEqual({row["code"]: row["template"] for row in slots}, PROMPTS)
        self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_unreadable_clip_identifies_slot_before_stt(self):
        fake = AsyncMock(spec=EnrollmentStore)
        fake.reserve.return_value = Reservation(uuid4(), 1)
        with (
            patch("app.enrollment.EnrollmentStore", return_value=fake),
            patch("app.enrollment.prepare_audio", side_effect=[PASSED, APIError(422, "AUDIO_UNREADABLE", "Unreadable")]),
        ):
            response = await self.post()
        self.assert_error(response, 422, "AUDIO_UNREADABLE")
        self.assertEqual(response.json()["error"]["details"], {"slots": {"K02": ["AUDIO_UNREADABLE"]}})
        self.app.state.stt.transcribe.assert_not_awaited()

    async def test_speech_failure_reports_only_slot_and_never_persists(self):
        fake = AsyncMock(spec=EnrollmentStore)
        attempt = Reservation(uuid4(), 1)
        fake.reserve.return_value = attempt
        self.app.state.model = AsyncMock()
        transcripts = fixture_transcripts(FORM)
        transcripts[1] = "Ucapan fixture berbeda"
        self.app.state.stt.transcribe.side_effect = transcripts
        with (
            patch("app.enrollment.EnrollmentStore", return_value=fake),
            patch("app.enrollment.prepare_audio", return_value=PASSED),
            patch("app.enrollment.upload_recording") as upload,
        ):
            response = await self.post()
        self.assert_error(response, 422, "AUDIO_SPEECH_MISMATCH")
        self.assertEqual(response.json()["error"]["details"], {"slots": {"K02": ["SPEECH_TEXT_MISMATCH"]}})
        self.assertNotIn(transcripts[1], response.text)
        self.app.state.model.voiceprint.assert_not_awaited()
        self.assertEqual(self.app.state.stt.transcribe.await_count, 3)
        self.assertTrue(all(call.args[0] is PCM and len(call.args) == 1 and not call.kwargs
                            for call in self.app.state.stt.transcribe.await_args_list))
        upload.assert_not_awaited()
        fake.finalize.assert_not_awaited()
        fake.finish_failure.assert_awaited_once()
        self.assertTrue(all(call.args == (attempt,) for call in fake.renew.await_args_list))

    async def test_stt_failures_are_retryable_and_distinct_from_wrong_speech(self):
        for failure in (stt_busy(), stt_unavailable()):
            fake = AsyncMock(spec=EnrollmentStore)
            fake.reserve.return_value = Reservation(uuid4(), 1)
            self.app.state.model = AsyncMock()
            self.app.state.stt.transcribe.side_effect = failure
            with (
                patch("app.enrollment.EnrollmentStore", return_value=fake),
                patch("app.enrollment.prepare_audio", return_value=PASSED),
                patch("app.enrollment.upload_recording") as upload,
            ):
                response = await self.post()
            self.assert_error(response, 503, failure.body["error_code"])
            self.assertEqual(response.headers["retry-after"], "2")
            self.app.state.model.voiceprint.assert_not_awaited()
            upload.assert_not_awaited()
            fake.finalize.assert_not_awaited()
            fake.finish_failure.assert_awaited_once()
