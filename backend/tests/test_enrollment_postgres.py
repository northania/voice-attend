"""Opt-in disposable PostgreSQL fixture, with mocked Storage and model."""

import asyncio
import hashlib
import io
import json
import os
import secrets
import unittest
import wave
from itertools import cycle
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import numpy as np
from psycopg.conninfo import make_conninfo

from app.audio import prepare_audio
from app.config import Settings
from app.connections import database_status
from app.enrollment import CONSENT_TEXT
from app.enrollment_storage import OBJECT_ROOT, sweep_operation
from app.enrollment_store import EnrollmentStore, SCOPE, enrollment_unavailable
from app.main import create_app
from app.model import MODEL_REVISION, PIPELINE_VERSION
from app.stt import stt_unavailable
from test_audio import synthetic_samples, wav_bytes
from test_enrollment import FILES, FORM, PASSED, PATH, fixture_transcripts
from test_realtime import subscribe, wait_for_signal

PORT = os.environ.get("VOICEATTEND_TEST_PG_PORT")


@unittest.skipUnless(PORT, "Disposable loopback PostgreSQL fixture not configured")
class EnrollmentPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = make_conninfo(
            host="localhost", hostaddr="127.0.0.1", port=int(PORT), dbname="postgres",
            user="voiceattend_app", password=os.environ["VOICEATTEND_TEST_PG_PASSWORD"],
            sslrootcert=os.environ["VOICEATTEND_TEST_PG_CA"],
        )
        with patch.object(Settings, "load", return_value=Settings((), dsn, None, None, None)):
            self.app = create_app()
        await self.enterAsyncContext(self.app.router.lifespan_context(self.app))
        self.db = self.app.state.database
        self.assertEqual(await database_status(self.db), "ready")
        self.store = EnrollmentStore(self.db)
        self.objects = {}
        self.uploads = 0
        self.fail_upload = self.fail_delete = False
        self.started = asyncio.Event()
        self.resume = asyncio.Event()
        self.pause_upload = False
        self.storage = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.MockTransport(self.storage_request), base_url="https://storage.invalid",
        ))
        self.app.state.storage = self.storage
        vector = np.zeros(192, dtype=np.float32)
        vector[0] = 1
        self.app.state.model = AsyncMock()
        self.app.state.model.voiceprint.return_value = vector
        self.enterContext(patch("app.enrollment.prepare_audio", return_value=PASSED))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test",
        ))
        self.form = FORM | {"nim": f"{secrets.randbelow(10**10):010}"}
        self.app.state.stt = AsyncMock()
        self.app.state.stt.transcribe.side_effect = cycle(fixture_transcripts(self.form))

    async def storage_request(self, request):
        path = request.url.path
        if request.method == "GET":
            self.assertEqual(path, "/storage/v1/bucket/enrollment-audio")
            return httpx.Response(200, json={"id": "enrollment-audio", "public": False})
        if request.method == "POST":
            key = path.removeprefix(OBJECT_ROOT + "/")
            self.assertTrue(key.startswith("enrollments/"))
            self.assertEqual(request.headers["x-upsert"], "false")
            self.assertEqual(request.headers["content-type"], "audio/wav")
            self.assertNotIn(key, self.objects)
            self.uploads += 1
            self.objects[key] = request.content
            if self.pause_upload:
                self.pause_upload = False
                self.started.set()
                await self.resume.wait()
            if self.fail_upload and key.endswith("K02.wav"):
                return httpx.Response(503)
            return httpx.Response(200, json={"Key": f"enrollment-audio/{key}"})
        self.assertEqual((request.method, path), ("DELETE", OBJECT_ROOT))
        if self.fail_delete:
            return httpx.Response(503)
        for key in json.loads(request.content)["prefixes"]:
            self.objects.pop(key, None)
        return httpx.Response(200, json=[])

    async def post(self, key=None, form=None, files=FILES):
        return await self.client.post(
            PATH, data=form or self.form, files=files,
            headers={"Idempotency-Key": str(key or uuid4())},
        )

    async def students(self, **params):
        response = await self.client.get("/api/v1/students", params=params)
        self.assertEqual(response.status_code, 200)
        return response.json()["data"]

    async def operation(self, key):
        async with self.db.connection() as db:
            cursor = await db.execute(
                "SELECT id, state, fence, cleanup_keys FROM voiceattend.api_operations WHERE scope = %s AND key = %s",
                (SCOPE, key),
            )
            return await cursor.fetchone()

    async def test_speech_rejection_replays_without_objects_and_replacement_needs_new_key(self):
        key = uuid4()
        transcripts = fixture_transcripts(self.form)
        self.app.state.stt.transcribe.side_effect = [transcripts[0], "kata lain yang tidak sesuai", transcripts[2]]
        rejection = await self.post(key)
        self.assertEqual(rejection.status_code, 422)
        self.assertEqual(rejection.json()["error"]["error_code"], "AUDIO_SPEECH_MISMATCH")
        self.assertEqual(rejection.json()["error"]["details"], {"slots": {"K02": ["SPEECH_TEXT_MISMATCH"]}})
        op_id, state, _, cleanup_keys = await self.operation(key)
        self.assertEqual((state, cleanup_keys), ("done", []))
        self.assertEqual((self.uploads, self.objects), (0, {}))
        self.app.state.model.voiceprint.assert_not_awaited()
        async with self.db.connection() as db:
            cursor = await db.execute(
                """
                SELECT (SELECT count(*) FROM voiceattend.students WHERE nim = %s),
                       (SELECT count(*) FROM voiceattend.voice_profiles p JOIN voiceattend.students s
                           ON s.id = p.student_id WHERE s.nim = %s),
                       (SELECT count(*) FROM voiceattend.enrollment_recordings WHERE operation_id = %s)
                """, (self.form["nim"], self.form["nim"], op_id),
            )
            self.assertEqual(await cursor.fetchone(), (0, 0, 0))

        self.assertEqual((await self.post(key)).json(), rejection.json())
        self.assertEqual(self.app.state.stt.transcribe.await_count, 3)
        replacement = [FILES[0], ("audio_2", ("replacement.wav", b"new recording")), FILES[2]]
        changed = await self.post(key, files=replacement)
        self.assertEqual(changed.json()["error"]["error_code"], "IDEMPOTENCY_KEY_REUSED")
        self.app.state.stt.transcribe.side_effect = transcripts
        success = await self.post(files=replacement)
        self.assertEqual(success.status_code, 201, success.json())
        self.assertEqual((self.uploads, len(self.objects)), (3, 3))

    async def test_stt_outage_then_same_operation_succeeds_without_duplicate_upload(self):
        key = uuid4()
        self.app.state.stt.transcribe.side_effect = stt_unavailable()
        first = await self.post(key)
        self.assertEqual(first.status_code, 503)
        self.assertEqual(first.json()["error"]["error_code"], "STT_UNAVAILABLE")
        self.assertEqual((await self.operation(key))[1:], ("retryable", 1, []))
        self.assertEqual((self.uploads, self.objects), (0, {}))
        self.assertEqual((await self.students(q=self.form["nim"]))["items"], [])
        transcripts = fixture_transcripts(self.form)
        transcripts[0] = "Nama saya Zyraqh Van Quill, nomor induk mahasiswa saya dua sembilan."
        self.app.state.stt.transcribe.side_effect = transcripts
        success = await self.post(key)
        self.assertEqual(success.status_code, 201, success.json())
        self.assertEqual(success.json()["data"]["student"]["name"], self.form["name"])
        self.assertEqual(success.json()["data"]["student"]["nim"], self.form["nim"])
        self.assertEqual((await self.operation(key))[2], 2)
        self.assertEqual((await self.post(key)).json(), success.json())
        self.assertEqual((self.uploads, len(self.objects)), (3, 3))

    async def test_success_persists_metadata_and_replays_without_writes(self):
        subscriber = await subscribe(self.app.state.events)
        key = uuid4()
        clips = [
            (field, (name, wav_bytes(synthetic_samples() * (1 - index / 10))))
            for index, (field, (name, _)) in enumerate(FILES)
        ]
        with patch("app.enrollment.prepare_audio", wraps=prepare_audio):
            response = await self.post(key, files=clips)
        self.assertEqual(response.status_code, 201, response.json())
        await wait_for_signal(subscriber, ("students.changed", {}))
        data = response.json()["data"]
        sid = data["student"]["id"]
        self.assertEqual(self.uploads, 3)
        self.assertEqual(set(data), {"student", "registered_at"})
        self.assertEqual(data["student"], {"id": sid, "nim": self.form["nim"], "name": self.form["name"]})
        async with self.db.connection() as db:
            cursor = await db.execute(
                """
                SELECT consent_text, consent_at <= registered_at,
                    model_revision, pipeline_version, cardinality(embedding)
                FROM voiceattend.students JOIN voiceattend.voice_profiles ON student_id = id
                WHERE id = %s
                """,
                (sid,),
            )
            self.assertEqual(await cursor.fetchone(), (CONSENT_TEXT, True, MODEL_REVISION, PIPELINE_VERSION, 192))
            cursor = await db.execute(
                """
                SELECT slot, object_key, media_type, byte_size, duration_ms, sha256
                FROM voiceattend.enrollment_recordings WHERE student_id = %s ORDER BY slot
                """, (sid,),
            )
            rows = await cursor.fetchall()
        self.assertEqual([row[0] for row in rows], [1, 2, 3])
        for _, object_key, media_type, size, duration, digest in rows:
            audio = self.objects[object_key]
            self.assertEqual((media_type, size, duration, digest), (
                "audio/wav", len(audio), 3000, hashlib.sha256(audio).hexdigest(),
            ))
            with wave.open(io.BytesIO(audio)) as wav:
                self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, 16000))
        replay = await self.post(key, self.form | {"name": f" {self.form['name']} "}, list(reversed(clips)))
        self.assertEqual(replay.json(), response.json())
        self.assertEqual(self.uploads, 3)
        changed = await self.post(key, files=clips[:2] + [("audio_3", ("new.wav", b"changed"))])
        self.assertEqual(changed.json()["error"]["error_code"], "IDEMPOTENCY_KEY_REUSED")
        duplicate = await self.post()
        self.assertEqual(duplicate.json()["error"]["error_code"], "NIM_ALREADY_EXISTS")
        self.assertEqual((await self.students(q=self.form["nim"], limit=1))["items"], [data["student"]])
        self.assertEqual((await self.students(q=self.form["nim"], offset=1))["items"], [])
        self.assertEqual((await self.students(q="%"))["items"], [])

        # Even an erroneous journal entry must not delete a committed recording.
        op_id = (await self.operation(key))[0]
        async with self.db.connection() as db:
            await db.execute(
                "UPDATE voiceattend.api_operations SET cleanup_pending = true, cleanup_keys = %s WHERE id = %s",
                ([rows[0][1]], op_id),
            )
        await sweep_operation(self.store, self.storage, op_id)
        self.assertEqual(len(self.objects), 3)

    async def test_partial_upload_cleanup_retry_and_late_write(self):
        self.fail_upload = True
        key = uuid4()
        self.assertEqual((await self.post(key)).status_code, 503)
        self.assertEqual((await self.students(q=self.form["nim"]))["items"], [])
        op_id, state, _, keys = await self.operation(key)
        self.assertEqual((state, len(keys), len(self.objects)), ("retryable", 3, 2))
        self.fail_delete = True
        with self.assertRaises(httpx.HTTPStatusError):
            await sweep_operation(self.store, self.storage, op_id)
        self.assertEqual(len(self.objects), 2)

        self.fail_delete = self.fail_upload = False
        replay = await self.post(key)
        self.assertEqual(replay.status_code, 201)
        self.assertEqual((await self.operation(key))[2], 2)
        second_generation = {name for name in self.objects if "/2/" in name}
        self.assertEqual(len(second_generation), 3)
        await sweep_operation(self.store, self.storage, op_id)
        self.assertEqual(set(self.objects), second_generation)
        self.objects[keys[1]] = b"write completed after timeout"
        await sweep_operation(self.store, self.storage, op_id)
        self.assertEqual(set(self.objects), second_generation)

    async def test_database_failed_and_unknown_commit_replay(self):
        key = uuid4()
        vector = self.app.state.model.voiceprint.return_value
        self.app.state.model.voiceprint.return_value = vector[:-1]
        response = await self.post(key)
        self.assertEqual(response.status_code, 503)
        self.assertEqual((await self.students(q=self.form["nim"]))["items"], [])
        op_id = (await self.operation(key))[0]
        await sweep_operation(self.store, self.storage, op_id)
        self.assertFalse(self.objects)

        self.app.state.model.voiceprint.return_value = vector
        finalize = EnrollmentStore.finalize

        async def committed_then_lost(store, *args, **kwargs):
            await finalize(store, *args, **kwargs)
            raise enrollment_unavailable()

        with patch.object(EnrollmentStore, "finalize", committed_then_lost):
            uncertain = await self.post(key)
        self.assertEqual(uncertain.status_code, 503)
        await sweep_operation(self.store, self.storage, op_id)
        self.assertEqual(len(self.objects), 3)
        replay = await self.post(key)
        self.assertEqual(replay.status_code, 201)
        self.assertEqual(self.uploads, 6)

    async def test_concurrent_same_key_and_different_keys_same_nim(self):
        key = uuid4()
        self.pause_upload = True
        async with asyncio.TaskGroup() as tasks:
            first = tasks.create_task(self.post(key))
            try:
                await asyncio.wait_for(self.started.wait(), 3)
                running = await self.post(key)
                self.assertEqual(running.json()["error"]["error_code"], "REQUEST_IN_PROGRESS")
                changed = await self.post(key, self.form | {"name": "Another Fixture"})
                self.assertEqual(changed.json()["error"]["error_code"], "IDEMPOTENCY_KEY_REUSED")
                competitor = await self.post()
                self.assertEqual(competitor.status_code, 201)
            finally:
                self.resume.set()
        self.assertEqual(first.result().json()["error"]["error_code"], "NIM_ALREADY_EXISTS")
        op_id = (await self.operation(key))[0]
        await sweep_operation(self.store, self.storage, op_id)
        self.assertEqual(len(self.objects), 3)
        self.assertEqual(len((await self.students(q=self.form["nim"]))["items"]), 1)

    async def test_cancelled_upload_recovered_after_lease_expires(self):
        key = uuid4()
        self.pause_upload = True
        task = asyncio.create_task(self.post(key))
        try:
            await asyncio.wait_for(self.started.wait(), 3)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        finally:
            self.resume.set()
        op_id, state, _, keys = await self.operation(key)
        self.assertEqual((state, len(keys)), ("running", 3))
        await sweep_operation(self.store, self.storage, op_id)
        self.assertEqual(len(self.objects), 1)
        async with self.db.connection() as db:
            await db.execute(
                "UPDATE voiceattend.api_operations SET lease_until = created_at + interval '1 microsecond' WHERE id = %s",
                (op_id,),
            )
        await sweep_operation(self.store, self.storage, op_id)
        self.assertFalse(self.objects)
        self.assertEqual((await self.operation(key))[1], "retryable")
        self.assertEqual((await self.post(key)).status_code, 201)


    async def test_expired_enrollment_clears_cache_and_retires_journal_in_own_scope(self):
        op_id, session_op_id, idem_key = uuid4(), uuid4(), uuid4()
        abandoned = f"enrollments/{op_id}/1/K01.wav"
        self.objects[abandoned] = b"fixture object"
        async with self.db.connection() as db:
            for record_id, scope, keys in (
                (op_id, SCOPE, [abandoned]),
                (session_op_id, "admin:sessions:create", []),
            ):
                await db.execute(
                    """
                    INSERT INTO voiceattend.api_operations (
                        id, scope, key, request_hash, state, fence, http_status, response_body,
                        created_at, expires_at, cleanup_pending, cleanup_keys
                    )
                    VALUES (%s, %s, %s, %s, 'done', 1, 201, '{}',
                        statement_timestamp() - interval '25 hours', statement_timestamp() - interval '1 hour',
                        %s, %s)
                    """,
                    (record_id, scope, idem_key, bytes(32), bool(keys), keys),
                )
        page = await self.store.recovery_page(None)
        self.assertIn(op_id, page)
        self.assertNotIn(session_op_id, page)
        await sweep_operation(self.store, self.storage, op_id)
        self.assertFalse(self.objects)
        async with self.db.connection() as db:
            cursor = await db.execute(
                "SELECT http_status, response_body, cleanup_pending, cleanup_keys FROM voiceattend.api_operations WHERE id = %s",
                (op_id,),
            )
            self.assertEqual(await cursor.fetchone(), (None, None, False, []))
        replay = await self.post(idem_key)
        self.assertEqual(replay.json()["error"]["error_code"], "IDEMPOTENCY_KEY_EXPIRED")
