"""Chromium tests with synthetic API responses and loopback SSE. No Supabase."""

import io
import json
import os
import re
import unittest
import wave
from collections import defaultdict, deque
from datetime import UTC, datetime
from email import policy
from email.parser import BytesParser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from urllib.parse import urlsplit
from uuid import UUID

from playwright.sync_api import expect, sync_playwright

FRONTEND = Path(__file__).resolve().parents[1]
NOW = "2099-04-01T01:10:00Z"
STUDENTS = [
    {"id": f"10000000-0000-4000-8000-00000000000{i}", "nim": f"{i:010d}", "name": name}
    for i, name in enumerate(("Peserta Demo", "Peserta Kedua"), 1)
]
SESSIONS = [
    {"id": f"20000000-0000-4000-8000-00000000000{i}", "meeting_number": i, "session_date": "2099-04-01",
     "starts_at": "2099-04-01T01:00:00Z", "ends_at": "2099-04-01T02:00:00Z",
     "effective_end": "2099-04-01T02:00:00Z", "status": "active"}
    for i in (1, 2)
]
ENROLLMENT_PROMPTS = [
    {"code": "K01", "template": "Nama saya {name}, nomor induk mahasiswa saya {nim}."},
    {"code": "K02", "template": "Saya mengikuti perkuliahan dan hadir di kelas hari ini."},
    {"code": "K03", "template": "Satu, dua, tiga, empat, lima, enam, tujuh, delapan, sembilan, sepuluh."},
]


def audio_file(sample=0):
    data = io.BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(sample.to_bytes(2, "little", signed=True) * (16000 * 3))
    return {"name": "clip.wav", "mimeType": "audio/wav", "buffer": data.getvalue()}


def multipart(request):
    content_type = request.headers["content-type"].encode()
    message = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: " + content_type + b"\r\n\r\n" + request.post_data_buffer,
    )
    return {part.get_param("name", header="content-disposition"): part.get_payload(decode=True)
            for part in message.iter_parts()}


def success(route, data, status=200):
    route.fulfill(status=status, json={"data": data})


def failure(route, status, code):
    route.fulfill(status=status, headers={"Retry-After": "0.01"}, json={"error": {"error_code": code}})


class StaticAndEvents(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        if self.path not in ("/api/v1/events", "/api/v1/admin/events"):
            return super().do_GET()
        events = Queue()
        self.server.streams[self.path].append(events)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(f'event: sync\ndata: {{"server_now":"{NOW}"}}\n\n'.encode())
            self.wfile.flush()
            while not self.server.stopped:
                try:
                    event, data = events.get(timeout=0.3)
                    chunk = f"event: {event}\ndata: {json.dumps(data)}\n\n"
                except Empty:
                    chunk = ": tick\n\n"
                self.wfile.write(chunk.encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


class SpokenChallengeBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), partial(StaticAndEvents, directory=FRONTEND))
        cls.server.stopped = False
        cls.server.streams = defaultdict(list)

        def close_server():
            cls.server.stopped = True
            cls.server.shutdown()
            cls.server.server_close()

        Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(close_server)
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"
        manager = sync_playwright()
        cls.playwright = manager.start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser = cls.playwright.chromium.launch(
            executable_path=os.environ.get("VOICEATTEND_TEST_CHROMIUM"),
            args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
        )
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(permissions=["microphone"])
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(error))
        self.addCleanup(lambda: self.assertEqual(self.errors, []))
        self.page.add_init_script('window.VOICEATTEND_API_BASE = "/api/v1";')
        self.page.route("https://**", lambda route: route.abort())
        self.page.route("**/api/v1/**", self.api)
        self.issue_requests = []
        self.submit_requests = []
        self.issue_responses = deque()
        self.submit_responses = deque()
        self.challenge_ids = {}
        self.expires = "2099-04-01T01:12:00Z"
        self.server_now = NOW
        self.prompt_failures = 0
        self.quality_requests = []
        self.quality_responses = deque()
        self.enrollment_prompts = ENROLLMENT_PROMPTS

    def api(self, route):
        request = route.request
        path = urlsplit(request.url).path.removeprefix("/api/v1")
        if path in ("/events", "/admin/events"):
            return route.continue_()
        if path == "/students":
            return success(route, {"items": STUDENTS, "next_offset": None})
        if path == "/sessions":
            return success(route, {"items": SESSIONS, "next_offset": None, "server_now": self.server_now})
        if path == "/audio/quality":
            self.quality_requests.append(multipart(request)["audio"])
            if self.quality_responses:
                return self.quality_responses.popleft()(route)
            return success(route, {"accepted": True, "duration_ms": 3000, "issues": []})
        if path == "/enrollments/prompts":
            if self.prompt_failures:
                self.prompt_failures -= 1
                return failure(route, 503, "SERVICE_UNAVAILABLE")
            return success(route, {"slots": self.enrollment_prompts})
        if path.endswith("/spoken-challenges"):
            key = request.headers["idempotency-key"]
            self.issue_requests.append((path, key, request.post_data_json))
            UUID(key)
            if self.issue_responses:
                return self.issue_responses.popleft()(route)
            return self.issue(route)
        if path.endswith("/verifications"):
            key = request.headers["idempotency-key"]
            fields = multipart(request)
            UUID(key)
            self.assertEqual(set(fields), {"student_id", "challenge_id", "audio"})
            self.submit_requests.append((path, key, fields))
            return self.submit_responses.popleft()(route)
        if path.startswith("/sessions/"):
            session = next(s for s in SESSIONS if s["id"] == path.rsplit("/", 1)[-1])
            return success(route, {"session": session, "server_now": self.server_now})
        return self.extra_api(route, path)

    def extra_api(self, route, path):
        route.fulfill(status=404, json={"error": {"error_code": "UNEXPECTED_ROUTE"}})
        self.errors.append(f"Unexpected fixture route {path}")

    def issue(self, route):
        key = route.request.headers["idempotency-key"]
        challenge = self.challenge_ids.setdefault(key, str(UUID(int=1 + len(self.challenge_ids))))
        return success(route, {"challenge_id": challenge, "code": "012305", "expires_at": self.expires,
                               "server_now": NOW}, status=201)

    def open_absen(self):
        self.page.goto(f"{self.url}/absen.html")
        self.select_student(0)
        self.page.locator("#session-select").select_option(SESSIONS[0]["id"])
        expect(self.page.locator("#to-record")).to_be_enabled()

    def select_student(self, index):
        self.page.locator("#student-input").fill(STUDENTS[index]["name"])
        self.page.get_by_role("option", name=f'{STUDENTS[index]["name"]} {STUDENTS[index]["nim"]}').click()

    def upload(self):
        self.page.locator("#file-input").set_input_files(audio_file())
        expect(self.page.locator("#check-panel")).to_contain_text("Kualitas audio lolos")

    def verification(self, *, code="matched", model="HADIR", attendance="saved", quality=True):
        return lambda route: success(route, {
            "attempt_id": "30000000-0000-4000-8000-000000000001", "code_check": code, "model_result": model,
            "quality": {"accepted": quality, "duration_ms": 3000, "issues": []}, "attendance_state": attendance,
            "attendance_recorded_at": NOW if attendance != "not_recorded" else None,
        })

    def test_issue_failure_retries_same_key_and_shows_leading_zero(self):
        self.issue_responses.extend([lambda route: failure(route, 503, "STT_UNAVAILABLE")] * 3)
        self.open_absen()
        self.page.locator("#to-record").click()
        expect(self.page.locator("#s1-alert")).to_contain_text("Kode belum tersedia")
        self.assertEqual(len(self.issue_requests), 3)
        self.page.locator("#to-record").click()
        expect(self.page.locator("#challenge-code")).to_have_text("012305")
        expect(self.page.locator("#challenge-reading")).to_have_text("nol · satu · dua · tiga · nol · lima")
        expect(self.page.locator("#challenge-time")).to_have_text("Batas kirim 02:00")
        self.assertEqual(len(self.issue_requests), 4)
        self.assertEqual(self.issue_requests, [self.issue_requests[0]] * 4)

    def test_double_click_and_late_response_after_changing_student_and_session(self):
        held = []
        self.issue_responses.append(held.append)
        self.open_absen()
        self.page.locator("#to-record").evaluate("button => { button.click(); button.click(); }")
        expect(self.page.locator("#to-record")).to_be_disabled()
        expect(self.page.locator("#s1-alert")).to_contain_text("Meminta kode")
        self.select_student(1)
        self.page.locator("#session-select").select_option(SESSIONS[1]["id"])
        self.assertEqual(len(held), 1)
        self.issue(held[0])
        expect(self.page.locator("#to-record")).to_be_enabled()
        expect(self.page.locator("#step-2")).to_be_hidden()
        self.page.locator("#to-record").click()
        expect(self.page.locator("#summary")).to_contain_text(STUDENTS[1]["name"])
        self.assertEqual(len(self.issue_requests), 2)
        first, second = self.issue_requests
        self.assertNotEqual(first[1], second[1])
        self.assertEqual(second[0], f'/sessions/{SESSIONS[1]["id"]}/spoken-challenges')
        self.assertEqual(second[2], {"student_id": STUDENTS[1]["id"]})

    def test_replay_server_time_expires_before_submit_then_issues_again(self):
        self.page.clock.install(time=datetime(2045, 1, 1, tzinfo=UTC))
        self.open_absen()
        self.expires = "2099-04-01T01:12:00Z"
        self.server_now = "2099-04-01T01:11:59Z"
        self.page.locator("#to-record").click()
        expect(self.page.locator("#challenge-time")).to_have_text("Batas kirim 00:01")
        self.page.clock.fast_forward(1100)
        expect(self.page.locator("#challenge-time")).to_contain_text("Waktu kirim habis")
        expect(self.page.locator("#submit")).to_be_disabled()
        expect(self.page.locator("#rec-btn")).to_be_disabled()
        self.assertEqual(self.submit_requests, [])
        self.expires = "2099-04-01T01:13:59Z"
        self.page.locator("#new-challenge").click()
        expect(self.page.locator("#rec-btn")).to_be_enabled()
        self.assertNotEqual(self.issue_requests[0][1], self.issue_requests[1][1])

    def test_submitted_audio_retries_after_expiry_with_identical_request(self):
        held = []
        self.page.clock.install(time=datetime(2045, 1, 1, tzinfo=UTC))
        self.open_absen()
        self.expires = "2099-04-01T01:10:20Z"
        self.page.locator("#to-record").click()
        self.upload()
        self.submit_responses.extend([
            held.append,
            lambda route: failure(route, 503, "STT_BUSY"),
            lambda route: failure(route, 409, "REQUEST_IN_PROGRESS"),
            self.verification(attendance="already_recorded"),
        ])
        with self.page.expect_request("**/verifications"):
            self.page.locator("#submit").click()
        self.page.clock.fast_forward(21_000)
        expect(self.page.locator("#challenge-time")).to_contain_text("masih dapat selesai")
        expect(self.page.locator("#new-challenge")).to_be_hidden()
        held[0].abort("timedout")
        expect(self.page.locator("#submit")).to_have_text("Kirim ulang")
        expect(self.page.locator("#file-input")).to_be_disabled()
        expect(self.page.locator("#s2-alert")).to_contain_text("belum terkonfirmasi")
        self.page.locator("#submit").click()
        expect(self.page.locator("#r-title")).to_have_text("Kehadiran sudah tercatat")
        self.assertEqual(len(self.issue_requests), 1)
        self.assertEqual(len(self.submit_requests), 4)
        self.assertEqual(self.submit_requests, [self.submit_requests[0]] * 4)
        self.assertEqual(self.submit_requests[0][2]["audio"], audio_file()["buffer"])

    def test_inflight_result_survives_expiry_or_is_ignored_when_user_leaves(self):
        self.page.clock.install(time=datetime(2045, 1, 1, tzinfo=UTC))
        for leave in (False, True):
            with self.subTest(leave=leave):
                self.open_absen()
                self.expires = "2099-04-01T01:10:20Z"
                self.page.locator("#to-record").click()
                self.upload()
                held = []
                self.submit_responses.append(held.append)
                with self.page.expect_request("**/verifications"):
                    self.page.locator("#submit").click()
                self.page.clock.fast_forward(21_000)
                expect(self.page.locator("#challenge-time")).to_contain_text("masih dapat selesai")
                if leave:
                    self.page.once("dialog", lambda dialog: dialog.accept())
                    self.page.locator("#back-1").click()
                    self.select_student(1)
                with self.page.expect_response("**/verifications"):
                    self.verification()(held[0])
                if leave:
                    expect(self.page.locator("#step-1")).to_be_visible()
                    expect(self.page.locator("#step-3")).to_be_hidden()
                else:
                    expect(self.page.locator("#r-title")).to_have_text("Kehadiran tersimpan")

    def test_terminal_results_and_new_actions(self):
        self.open_absen()
        self.page.locator("#to-record").click()
        cases = [
            (self.verification(code="not_run", model=None, attendance="not_recorded", quality=False), "Rekaman perlu diulang"),
            (self.verification(code="mismatch", model=None, attendance="not_recorded"), "Kode tidak cocok"),
            (self.verification(code="unreadable", model=None, attendance="not_recorded"), "Kode tidak terbaca"),
            (self.verification(model="ULANGI", attendance="not_recorded"), "Verifikasi perlu diulang"),
            (self.verification(model="TOLAK", attendance="not_recorded"), "Suara tidak cocok"),
            (self.verification(), "Kehadiran tersimpan"),
        ]
        for index, (response, title) in enumerate(cases):
            with self.subTest(title=title):
                self.upload()
                self.submit_responses.append(response)
                self.page.locator("#submit").click()
                expect(self.page.locator("#r-title")).to_have_text(title)
                if index < len(cases) - 1:
                    self.page.locator("#retry-record").click()
                    expect(self.page.locator("#rec-btn")).to_be_enabled()
        self.assertEqual(len({key for _, key, _ in self.issue_requests}), len(cases))
        self.assertEqual(len({key for _, key, _ in self.submit_requests}), len(cases))
        self.assertEqual(len({fields["challenge_id"] for _, _, fields in self.submit_requests}), len(cases))
        self.assertFalse({key for _, key, _ in self.issue_requests} & {key for _, key, _ in self.submit_requests})

    def test_admission_rejection_requires_a_new_challenge(self):
        self.open_absen()
        self.page.locator("#to-record").click()
        self.upload()
        self.submit_responses.append(lambda route: failure(route, 409, "CHALLENGE_EXPIRED"))
        self.page.locator("#submit").click()
        expect(self.page.locator("#s2-alert")).to_contain_text("Minta kode baru")
        expect(self.page.locator("#submit")).to_be_disabled()
        self.assertEqual(len(self.issue_requests), 1)
        self.page.locator("#new-challenge").click()
        expect(self.page.locator("#rec-btn")).to_be_enabled()
        expect(self.page.locator("#check-panel")).to_contain_text("Belum ada rekaman")

    def test_enrollment_keeps_media_recorder_and_three_clip_form(self):
        enrolled = []

        def enroll(route, path):
            self.assertEqual(path, "/enrollments")
            UUID(route.request.headers["idempotency-key"])
            enrolled.append(multipart(route.request))
            success(route, {"student": STUDENTS[0]}, 201)

        self.extra_api = enroll
        self.watch_recordings()
        self.page.goto(f"{self.url}/daftar-suara.html")
        self.page.locator("#nama").fill(STUDENTS[0]["name"])
        self.page.locator("#nim").fill(STUDENTS[0]["nim"])
        self.page.locator("#consent").check()
        self.page.get_by_role("button", name="Rekam", exact=True).first.click()
        stop = self.page.get_by_role("button", name="Berhenti")
        expect(stop).to_be_visible()
        # Keep the pointer down across waveform updates. The stop control must stay in place.
        label = stop.locator("span").element_handle()
        label.hover()
        self.page.mouse.down()
        expect(self.page.locator('[data-role="msg"]').first).to_contain_text("Merekam 00:01")
        self.assertTrue(label.evaluate("element => element.isConnected"))
        self.page.mouse.up()
        expect(self.page.locator("#done-count")).to_have_text("1")
        self.assert_recording_finalized(0, self.quality_requests[0])
        uploads = self.page.locator("input[type=file]")
        uploads.nth(1).set_input_files(audio_file())
        uploads.nth(2).set_input_files(audio_file())
        expect(self.page.locator("#done-count")).to_have_text("3")
        self.page.locator("#submit").click()
        expect(self.page.locator("#done")).to_be_visible()
        form, = enrolled
        self.assertEqual(set(form), {"name", "nim", "consent_accepted", "consent_version", "audio_1", "audio_2", "audio_3"})
        self.assertEqual(form["consent_version"], b"demo-v1")
        self.assertGreater(len(form["audio_1"]), 0)

    def fill_enrollment_identity(self):
        self.page.locator("#nama").fill(STUDENTS[0]["name"])
        self.page.locator("#nim").fill(STUDENTS[0]["nim"])
        self.page.locator("#consent").check()
        expect(self.page.locator('[data-role="sentence"]').nth(1)).to_have_text(f'“{self.enrollment_prompts[1]["template"]}”')

    def test_enrollment_prompt_retry_and_identity_change_keep_other_clips(self):
        self.prompt_failures = 1
        self.enrollment_prompts = [ENROLLMENT_PROMPTS[0], {"code": "K02", "template": "Panduan dari server."}, ENROLLMENT_PROMPTS[2]]
        self.page.goto(f"{self.url}/daftar-suara.html")
        first_slot = self.page.locator(".slot").first
        expect(first_slot.locator('[data-role="rec"]')).to_be_disabled()
        self.page.locator("#retry-prompts").click()
        self.fill_enrollment_identity()
        expect(first_slot.locator('[data-role="sentence"]')).to_contain_text("0 0 0 0 0 0 0 0 0 1")
        for upload in self.page.locator("input[type=file]").all():
            upload.set_input_files(audio_file())
        expect(self.page.locator("#done-count")).to_have_text("3")
        self.page.locator("#nim").fill(STUDENTS[1]["nim"])
        expect(first_slot.locator('[data-role="msg"]')).to_contain_text("Belum ada rekaman")
        expect(self.page.locator("#done-count")).to_have_text("2")
        expect(self.page.locator("#submit")).to_be_disabled()

    def test_enrollment_replaces_failed_slot_then_retries_identical_payload(self):
        attempts = []

        def enroll(route, path):
            self.assertEqual(path, "/enrollments")
            attempts.append((route.request.headers["idempotency-key"], multipart(route.request)))
            if len(attempts) == 1:
                return route.fulfill(status=422, json={"error": {"error_code": "AUDIO_SPEECH_MISMATCH",
                    "details": {"slots": {"K02": ["SPEECH_TEXT_MISMATCH"]}}}})
            if len(attempts) <= 4:
                return failure(route, 503, "STT_UNAVAILABLE")
            return success(route, {"student": STUDENTS[0]}, 201)

        self.extra_api = enroll
        self.page.goto(f"{self.url}/daftar-suara.html")
        self.fill_enrollment_identity()
        uploads = self.page.locator("input[type=file]")
        for index, upload in enumerate(uploads.all()):
            upload.set_input_files(audio_file(index))
        submit = self.page.locator("#submit")
        submit.click()
        expect(self.page.locator("#form-alert")).to_contain_text("Rekam ulang K02")
        expect(self.page.locator('[data-role="msg"]').nth(1)).to_contain_text("Ucapan belum sesuai teks panduan")
        expect(self.page.locator("#done-count")).to_have_text("2")
        expect(self.page.locator("#done")).to_be_hidden()
        expect(submit).to_be_disabled()
        uploads.nth(1).set_input_files(audio_file(50))
        submit.click()
        expect(submit).to_have_text("Coba simpan lagi")
        expect(uploads.nth(1)).to_be_disabled()
        expect(self.page.locator("#nama")).to_be_disabled()
        expect(self.page.locator("#done")).to_be_hidden()
        submit.click()
        expect(self.page.locator("#done")).to_be_visible()
        (first_key, first_form), (new_key, new_form), *_ = attempts
        self.assertNotEqual(first_key, new_key)
        self.assertNotEqual(first_form["audio_2"], new_form["audio_2"])
        self.assertEqual({k: v for k, v in first_form.items() if k != "audio_2"},
                         {k: v for k, v in new_form.items() if k != "audio_2"})
        self.assertEqual(attempts[1:], [attempts[1]] * 4)

    def watch_recordings(self):
        self.page.add_init_script("""(() => {
            window.recordings = [];
            const start = MediaRecorder.prototype.start;
            const stop = MediaRecorder.prototype.stop;
            MediaRecorder.prototype.start = function (...args) {
                const run = { tracks: this.stream.getTracks(), stopCalls: 0, events: [] };
                window.recordings.push(run);
                this.recordingProbe = run;
                this.addEventListener("dataavailable", event => run.events.push(event.data.size));
                this.addEventListener("stop", () => run.events.push("stop"));
                return start.apply(this, args);
            };
            MediaRecorder.prototype.stop = function () {
                this.recordingProbe.stopCalls++;
                return stop.call(this);
            };
        })();""")

    def assert_recording_finalized(self, index, audio):
        run = self.page.evaluate("""index => {
            const { tracks, stopCalls, events } = window.recordings[index];
            return { tracks: tracks.map(track => track.readyState), stopCalls, events };
        }""", index)
        self.assertEqual(run["stopCalls"], 1)
        self.assertEqual(run["events"][-1], "stop")
        self.assertEqual(run["events"].count("stop"), 1)
        self.assertEqual(run["tracks"], ["ended"])
        self.assertEqual(sum(run["events"][:-1]), len(audio))

    def test_enrollment_fast_stop_shows_processing_before_native_events(self):
        self.watch_recordings()
        self.page.goto(f"{self.url}/daftar-suara.html")
        self.fill_enrollment_identity()
        slot = self.page.locator(".slot").first
        slot.evaluate("""slot => {
            const button = slot.querySelector('[data-role="rec"]');
            const message = slot.querySelector('[data-role="msg"]');
            const observer = new MutationObserver(() => {
                if (button.textContent !== "Berhenti") return;
                observer.disconnect();
                button.click();
                button.click();
                const run = window.recordings[0];
                window.quickStop = { message: message.textContent, disabled: button.disabled, events: [...run.events] };
            });
            observer.observe(button, { childList: true });
            button.click();
        }""")
        immediate = self.page.wait_for_function("window.quickStop").json_value()
        self.assertEqual(immediate, {"message": "Memproses rekaman", "disabled": True, "events": []})
        expect(slot.locator('[data-role="msg"]')).to_have_text(
            re.compile("Kualitas lolos|Rekaman kosong"),
        )
        self.assert_recording_finalized(0, self.quality_requests[0] if self.quality_requests else b"")
        self.assertLessEqual(len(self.quality_requests), 1)

    def test_enrollment_automatic_stop_at_duration_limit(self):
        self.watch_recordings()
        self.page.clock.install()
        self.page.goto(f"{self.url}/daftar-suara.html")
        self.fill_enrollment_identity()
        self.page.get_by_role("button", name="Rekam", exact=True).first.click()
        expect(self.page.get_by_role("button", name="Berhenti")).to_be_visible()
        self.page.wait_for_function("window.recordings[0].events.some(size => size > 0)")
        self.page.clock.fast_forward(30_000)
        expect(self.page.locator("#done-count")).to_have_text("1")
        self.assertEqual(len(self.quality_requests), 1)
        self.assert_recording_finalized(0, self.quality_requests[0])

    def test_enrollment_rerecord_discards_old_events_and_quality(self):
        held = []
        self.quality_responses.append(held.append)
        self.watch_recordings()
        self.page.goto(f"{self.url}/daftar-suara.html")
        self.fill_enrollment_identity()
        slot = self.page.locator(".slot").first
        button = slot.locator('[data-role="rec"]')

        button.click()
        expect(button).to_have_text("Berhenti")
        self.page.wait_for_function("window.recordings[0].events.some(size => size > 0)")
        # Changing identity resets the slot before the queued final data and stop events.
        slot.evaluate("""slot => {
            slot.querySelector('[data-role="rec"]').click();
            const input = document.querySelector("#nama");
            input.value = "Nama Uji Baru";
            input.dispatchEvent(new Event("input", { bubbles: true }));
        }""")
        self.page.wait_for_function('window.recordings[0].events.includes("stop")')
        expect(slot.locator('[data-role="msg"]')).to_have_text("Belum ada rekaman")
        self.assertEqual(self.quality_requests, [])

        for index in range(1, 4):
            (button if index == 1 else slot.locator('[data-role="redo"]')).click()
            expect(button).to_have_text("Berhenti")
            self.page.wait_for_function("index => window.recordings[index].events.some(size => size > 0)", arg=index)
            with self.page.expect_request("**/audio/quality") as quality:
                button.click()
            self.assert_recording_finalized(index, multipart(quality.value)["audio"])
            if index == 1:
                expect(slot.locator('[data-role="msg"]')).to_have_text("Memeriksa kualitas…")
            else:
                expect(slot.locator('[data-role="msg"]')).to_contain_text("Kualitas lolos")
        success(held[0], {"accepted": False, "duration_ms": 900, "issues": ["CLIPPING"]})
        expect(slot.locator('[data-role="msg"]')).to_contain_text("Kualitas lolos")
        self.assertEqual(len(self.quality_requests), 3)

    def test_lecturer_history_correction_csv_and_sse_refetch(self):
        report_path = f'/admin/sessions/{SESSIONS[0]["id"]}/report'
        stream_path = "/api/v1/admin/events"
        stream_count = len(self.server.streams[stream_path])
        detail_reads = []
        row = {"student": STUDENTS[0], "attendance": {"status": "HADIR", "recorded_at": NOW, "source": "voice"}}
        attempts = [
            {"submitted_at": NOW, "state": "challenge_rejected", "code_check": "mismatch", "model_result": None},
            {"submitted_at": NOW, "state": "challenge_rejected", "code_check": "unreadable", "model_result": None},
            {"submitted_at": NOW, "state": "decided", "model_result": "TOLAK"},
        ]
        locked = False

        def report(route, path):
            nonlocal locked
            if path == "/admin/access":
                if route.request.method == "DELETE":
                    locked = True
                    return route.fulfill(status=204)
                return failure(route, 401, "ADMIN_ACCESS_REQUIRED") if locked else success(route, {"expires_at": NOW})
            if path == report_path:
                return success(route, {"session": SESSIONS[0], "items": [row], "next_offset": None, "server_now": NOW})
            if path == report_path + ".csv":
                csv = "\ufeffnim,nama,status,waktu_wib,sumber\n" + f'{STUDENTS[0]["nim"]},Peserta Demo,TIDAK_HADIR,,manual\n'
                return route.fulfill(status=200, headers={"Content-Disposition": 'attachment; filename="kehadiran.csv"'},
                                     content_type="text/csv", body=csv)
            if path.endswith("/corrections"):
                self.assertEqual(route.request.post_data_json, {"status": "TIDAK_HADIR", "reason": "Koreksi fixture"})
                UUID(route.request.headers["idempotency-key"])
                row["attendance"] = {"status": "TIDAK_HADIR", "recorded_at": NOW, "source": "manual"}
                return success(route, {"attendance": row["attendance"]}, 201)
            self.assertEqual(path, f'{report_path}/{STUDENTS[0]["id"]}')
            detail_reads.append(path)
            return success(route, {"row": row, "attempts": attempts, "corrections": []})

        self.extra_api = report
        self.page.goto(f"{self.url}/panel-dosen.html")
        self.page.get_by_role("button", name="Detail Peserta Demo").click()
        history = self.page.locator("#detail .history").first.locator("li")
        expect(history.nth(0)).to_contain_text("Kode tidak cocok · Suara tidak diperiksa")
        expect(history.nth(1)).to_contain_text("Kode tidak terbaca · Suara tidak diperiksa")
        expect(history.nth(2)).to_contain_text("Suara tidak cocok")
        expect(history.nth(2)).not_to_contain_text("Kode")
        self.page.locator("#corr-status").select_option("TIDAK_HADIR")
        self.page.locator("#corr-reason").fill("Koreksi fixture")
        self.page.locator("#corr-save").click()
        expect(self.page.locator("#corr-alert")).to_contain_text("Koreksi tersimpan")
        with self.page.expect_download() as item:
            self.page.locator("#export-csv").click()
        self.assertEqual(item.value.suggested_filename, "kehadiran.csv")
        self.assertIn("0000000001,Peserta Demo,TIDAK_HADIR", item.value.path().read_text(encoding="utf-8-sig"))

        self.assertEqual(len(self.server.streams[stream_path]), stream_count + 1)
        reads_before = len(detail_reads)
        attempts.insert(0, {"submitted_at": NOW, "state": "decided", "code_check": "matched", "model_result": "HADIR"})
        self.server.streams[stream_path][-1].put(("report.changed", {"session_id": SESSIONS[0]["id"]}))
        expect(history.first).to_contain_text("Kode cocok · Suara cocok")
        self.assertGreater(len(detail_reads), reads_before)
        self.assertEqual(len(self.server.streams[stream_path]), stream_count + 1)
        self.page.locator("#lock-panel").click()
        self.page.wait_for_url("**/akses-dosen.html**")
        self.assertTrue(locked)
