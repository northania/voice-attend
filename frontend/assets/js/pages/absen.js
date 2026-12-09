// 02b → 03 → 04 dalam satu halaman, supaya identitas, sesi, klip (Blob) dan hasil
// tetap di memori selama alur (docs/frontend-handoff.md: "Gunakan respons submit di memori").
//
// Endpoint: GET /students, GET /sessions?status=active, GET /sessions/{id}, GET /events,
//           POST /sessions/{id}/spoken-challenges, POST /audio/quality, POST /sessions/{id}/verifications.
import { ApiError, request, errorMessage, withRetry, IdempotentAction, issueText } from "../api.js";
import { COURSE, ROOM } from "../config.js";
import { connectEvents } from "../events.js";
import { ClipRecorder, drawWave, formatClock } from "../recorder.js";
import {
  renderHeader, hydrateIcons, icon, esc, $, debounce, setAlert, setBusy, stepperHtml,
  formatCalendarDate, sessionRange, sessionBadge, formatDateTime, initials, toast,
} from "../ui.js";

renderHeader({ active: "" });

const state = {
  step: 1,
  students: [],
  studentsNext: null,
  studentQuery: "",
  student: null, // {id, nim, name}
  sessions: [],
  session: null, // Session
  challenge: null,
  submission: null,
  result: null,
};
const issueAction = new IdempotentAction();
const submitAction = new IdempotentAction();
const DIGITS_ID = ["nol", "satu", "dua", "tiga", "empat", "lima", "enam", "tujuh", "delapan", "sembilan"];
let choiceVersion = 0;
let issuing = false;
let challengeTimer;

function clearAttempt() {
  choiceVersion++;
  clearInterval(challengeTimer);
  state.challenge = null;
  state.submission = null;
  state.result = null;
  issueAction.reset();
  submitAction.reset();
  setBusy(submitBtn, false);
  rec.reset();
}

// ---------------------------------------------------------------- langkah
function goStep(step) {
  state.step = step;
  $("#stepper").innerHTML = stepperHtml(step);
  for (const n of [1, 2, 3]) $(`#step-${n}`).hidden = n !== step;
  window.scrollTo({ top: 0 });
  if (step === 2) renderStep2();
}

// ================================================================ LANGKAH 1
const input = $("#student-input");
const list = $("#student-list");
const select = $("#session-select");
const toRecord = $("#to-record");
let studentReq = 0;
let sessionReq = 0;
let activeIndex = -1;

async function loadStudents({ append = false } = {}) {
  const id = ++studentReq;
  const offset = append ? state.studentsNext || 0 : 0;
  const q = encodeURIComponent(state.studentQuery.slice(0, 60));
  try {
    const data = await request(`/students?q=${q}&limit=50&offset=${offset}`);
    if (id !== studentReq) return; // abaikan respons lama
    state.students = append ? [...state.students, ...data.items] : data.items;
    state.studentsNext = data.next_offset;
    // Pertahankan pilihan bila masih ada; kalau pencarian kosong, cek dengan daftar penuh.
    renderStudentList();
  } catch (err) {
    if (id !== studentReq) return;
    list.innerHTML = `<li class="combo-empty">${esc(errorMessage(err))}</li>`;
  }
}

function renderStudentList() {
  activeIndex = -1;
  if (!state.students.length) {
    list.innerHTML = `<li class="combo-empty">${state.studentQuery ? "Tidak ada mahasiswa yang cocok." : "Belum ada mahasiswa terdaftar."}</li>`;
    return;
  }
  list.innerHTML =
    state.students
      .map((s, i) => `<li role="option" id="opt-${i}" data-index="${i}" aria-selected="${state.student?.id === s.id}"><span>${esc(s.name)}</span><span class="nim">${esc(s.nim)}</span></li>`)
      .join("") + (state.studentsNext != null ? `<li class="combo-more" data-more="1">Muat lebih banyak</li>` : "");
}

function openList(open) {
  list.hidden = !open;
  input.setAttribute("aria-expanded", String(open));
}

function chooseStudent(s) {
  if (state.student?.id !== s?.id) {
    clearAttempt();
    setAlert($("#s1-alert"), "");
  }
  state.student = s;
  input.value = s ? `${s.name} — ${s.nim}` : "";
  openList(false);
  updateStep1();
}

input.addEventListener("focus", () => {
  openList(true);
  if (!state.students.length) loadStudents();
});
const searchStudents = debounce(() => {
  if (!state.student && state.step === 1) loadStudents();
}, 250);
input.addEventListener("input", () => {
  if (state.student && input.value !== `${state.student.name} — ${state.student.nim}`) {
    state.student = null;
    clearAttempt();
    setAlert($("#s1-alert"), "");
  }
  studentReq++;
  state.studentQuery = input.value.trim();
  openList(true);
  searchStudents();
  updateStep1();
});
input.addEventListener("keydown", (e) => {
  const opts = [...list.querySelectorAll('[role="option"]')];
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    openList(true);
    if (!opts.length) return;
    activeIndex = (activeIndex + (e.key === "ArrowDown" ? 1 : -1) + opts.length) % opts.length;
    opts.forEach((o, i) => o.setAttribute("aria-selected", String(i === activeIndex)));
    input.setAttribute("aria-activedescendant", opts[activeIndex].id);
    opts[activeIndex].scrollIntoView({ block: "nearest" });
  } else if (e.key === "Enter" && activeIndex >= 0) {
    e.preventDefault();
    chooseStudent(state.students[activeIndex]);
  } else if (e.key === "Escape") {
    openList(false);
  }
});
list.addEventListener("mousedown", (e) => e.preventDefault()); // jangan blur input
list.addEventListener("click", (e) => {
  const li = e.target.closest("li");
  if (!li) return;
  if (li.dataset.more) return loadStudents({ append: true });
  if (li.dataset.index != null) chooseStudent(state.students[Number(li.dataset.index)]);
});
input.addEventListener("blur", () => setTimeout(() => openList(false), 100));

async function loadSessions() {
  const id = ++sessionReq;
  try {
    const data = await request("/sessions?status=active&limit=50");
    if (id !== sessionReq || state.step !== 1) return;
    state.sessions = data.items;
    const selected = state.session;
    const stillThere = selected && state.sessions.find((s) => s.id === selected.id);
    state.session = stillThere || (state.sessions.length === 1 ? state.sessions[0] : null);
    if (selected && !stillThere) {
      clearAttempt();
      setAlert($("#s1-alert"), "Sesi yang Anda pilih sudah ditutup atau berubah. Silakan pilih sesi lagi.", "warn");
    }
    renderSessions();
  } catch (err) {
    if (id !== sessionReq || state.step !== 1) return;
    select.innerHTML = `<option value="">Gagal memuat sesi</option>`;
    setAlert($("#s1-alert"), `Daftar sesi gagal dimuat. ${errorMessage(err)}`, "error", '<button type="button" class="btn btn-sm" id="retry-sessions">Coba lagi</button>');
    $("#retry-sessions")?.addEventListener("click", () => {
      setAlert($("#s1-alert"), "");
      loadSessions();
    });
  }
  updateStep1();
}

function renderSessions() {
  if (!state.sessions.length) {
    select.innerHTML = `<option value="">Tidak ada sesi yang dibuka saat ini</option>`;
    select.disabled = true;
  } else {
    select.disabled = false;
    select.innerHTML =
      (state.session ? "" : `<option value="">Pilih sesi pertemuan</option>`) +
      state.sessions
        .map((s) => `<option value="${s.id}"${state.session?.id === s.id ? " selected" : ""}>Pertemuan ${s.meeting_number} · ${esc(formatCalendarDate(s.session_date))} · ${esc(sessionRange(s))}</option>`)
        .join("");
  }
  renderSessionInfo();
}

function renderSessionInfo() {
  const s = state.session;
  const cell = (ic, k, v) => `<div class="info-cell"><span class="ic">${icon(ic, 18)}</span><div><div class="k">${k}</div><div class="v">${v}</div></div></div>`;
  $("#session-info").innerHTML =
    cell("book", "Mata kuliah", COURSE) +
    cell("pin", "Ruangan", ROOM) +
    cell("cal", "Tanggal", s ? esc(formatCalendarDate(s.session_date)) : "—") +
    cell("clock", "Waktu", s ? esc(sessionRange(s)) : "—") +
    `<div class="info-cell" style="flex-direction:column;gap:8px"><div class="k">Status sesi</div><div>${s ? sessionBadge(s.status) : state.sessions.length ? '<span class="muted">Belum dipilih</span>' : '<span class="badge badge-neutral">Tidak ada sesi dibuka</span>'}</div></div>`;
}

select.addEventListener("change", () => {
  if (state.session?.id !== select.value) clearAttempt();
  state.session = state.sessions.find((s) => s.id === select.value) || null;
  setAlert($("#s1-alert"), "");
  renderSessions();
  updateStep1();
});

function updateStep1() {
  toRecord.disabled = issuing || !(state.student && state.session?.status === "active");
}

toRecord.addEventListener("click", issueChallenge);

function sessionUnavailable(message) {
  clearAttempt();
  state.session = null;
  goStep(1);
  setAlert($("#s1-alert"), message, "warn");
  loadSessions();
}

async function issueChallenge() {
  if (issuing || !state.student || state.session?.status !== "active" || state.submission) return;
  const { id: sessionId } = state.session;
  const json = { student_id: state.student.id };
  const version = choiceVersion;
  const key = issueAction.keyFor(`${sessionId}|${json.student_id}`);
  const alert = $(`#s${state.step}-alert`);
  const button = state.step === 1 ? toRecord : $("#new-challenge");
  issuing = true;
  setBusy(button, true, "Meminta kode…");
  setAlert(alert, "Meminta kode dari server…", "info");
  renderRecorder();

  try {
    const issued = await withRetry(() => version === choiceVersion ? request(`/sessions/${sessionId}/spoken-challenges`, {
      method: "POST", json, key, signal: AbortSignal.timeout(12_000),
    }) : null, {
      onWait: () => {
        if (version === choiceVersion) setAlert(alert, "Kode belum diterima. Mencoba lagi dengan permintaan yang sama…", "info");
      },
    });
    if (version !== choiceVersion) return;
    if (!issued?.challenge_id || !/^[0-9]{6}$/.test(issued.code) || typeof issued.code !== "string") {
      throw new Error("Invalid challenge response");
    }

    // Replay carries the original timestamp, so sample PostgreSQL's clock again.
    const sampledAt = performance.now();
    const snapshot = await request(`/sessions/${sessionId}`, { signal: AbortSignal.timeout(12_000) });
    if (version !== choiceVersion) return;
    if (snapshot.session.status !== "active") return sessionUnavailable("Sesi sudah ditutup. Pilih sesi yang sedang dibuka.");
    const now = Math.max(Date.parse(issued.server_now), Date.parse(snapshot.server_now));
    const end = Math.min(Date.parse(issued.expires_at), Date.parse(snapshot.session.effective_end));
    if (!Number.isFinite(end - now)) throw new Error("Invalid challenge time");
    state.session = snapshot.session;
    state.challenge = { id: issued.challenge_id, code: issued.code, deadline: sampledAt + end - now };
    setAlert(alert, "");
    goStep(2);
    clearInterval(challengeTimer);
    challengeTimer = setInterval(tickChallenge, 250);
  } catch (err) {
    if (version !== choiceVersion) return;
    if (["SESSION_NOT_ACTIVE", "SESSION_NOT_FOUND"].includes(err.code)) return sessionUnavailable(errorMessage(err));
    if (err.code === "STUDENT_NOT_FOUND") {
      chooseStudent(null);
      goStep(1);
      return setAlert($("#s1-alert"), errorMessage(err), "error");
    }
    if (["IDEMPOTENCY_KEY_EXPIRED", "IDEMPOTENCY_KEY_REUSED"].includes(err.code)) issueAction.reset();
    setAlert(alert, `Kode belum tersedia. ${errorMessage(err)}`, "error");
  } finally {
    issuing = false;
    setBusy(button, false);
    updateStep1();
    renderRecorder();
  }
}

// ================================================================ LANGKAH 2
const rec = new ClipRecorder({
  name: "absensi", onChange: () => renderRecorder(), onProgress: () => renderRecordingProgress(),
});
const recBtn = $("#rec-btn");
const playBtn = $("#play-btn");
const fileInput = $("#file-input");
const submitBtn = $("#submit");
const wave = $("#wave");
const countdown = $("#challenge-time");
const newChallenge = $("#new-challenge");

function remainingMs() {
  return state.challenge ? Math.max(0, state.challenge.deadline - performance.now()) : 0;
}

function tickChallenge() {
  if (state.step !== 2) return;
  if (!remainingMs()) {
    clearInterval(challengeTimer);
    renderRecorder();
  } else {
    renderCountdown();
  }
}

function renderCountdown() {
  const remaining = remainingMs();
  const text = remaining > 0
    ? `Batas kirim ${formatClock(Math.ceil(remaining / 1000) * 1000)}`
    : state.submission
      ? "Batas kirim habis. Verifikasi yang sudah dikirim masih dapat selesai."
      : state.challenge ? "Waktu kirim habis. Minta kode baru untuk melanjutkan." : "";
  if (countdown.textContent !== text) countdown.textContent = text;
}

async function refetchRecordingSession() {
  const challenge = state.challenge;
  if (!challenge) return;
  const sampledAt = performance.now();
  try {
    const { session, server_now: now } = await request(`/sessions/${state.session.id}`, { signal: AbortSignal.timeout(12_000) });
    if (challenge !== state.challenge || state.step !== 2) return;
    if (session.status !== "active") {
      challenge.deadline = 0;
      if (!state.submission) return sessionUnavailable("Sesi sudah ditutup. Pilih sesi yang sedang dibuka.");
    } else {
      const endAt = sampledAt + Date.parse(session.effective_end) - Date.parse(now);
      if (Number.isFinite(endAt)) challenge.deadline = Math.min(challenge.deadline, endAt);
    }
    tickChallenge();
  } catch {
    // Countdown remains an estimate. Admission and retries use the server decision.
  }
}

function renderStep2() {
  const s = state.session;
  const st = state.student;
  $("#summary").innerHTML = `
    <div class="row" style="gap:16px;flex:1 1 360px;min-width:0;flex-wrap:nowrap">
      <span class="icon-tile" style="width:48px;height:48px">${icon("book", 22)}</span>
      <div style="min-width:0">
        <div style="font-size:18px;font-weight:700">${COURSE} — Pertemuan ${s.meeting_number}</div>
        <div class="muted" style="font-size:14px">${ROOM} · ${esc(formatCalendarDate(s.session_date))} · ${esc(sessionRange(s))}</div>
      </div>
    </div>
    <div class="who">
      <span class="avatar">${esc(initials(st.name))}</span>
      <div><div style="font-weight:700">${esc(st.name)}</div><div class="small muted">NIM ${esc(st.nim)}</div></div>
      ${sessionBadge(s.status)}
    </div>`;
  setAlert($("#s2-alert"), "");
  renderRecorder();
}

function renderRecorder() {
  if (state.step !== 2) return;
  const challenge = state.challenge;
  $("#challenge-code").textContent = challenge?.code || "…";
  $("#challenge-reading").textContent = challenge ? [...challenge.code].map((digit) => DIGITS_ID[digit]).join(" · ") : "";
  renderCountdown();

  const recording = rec.phase === "recording";
  const processing = rec.phase === "processing";
  const beforeDeadline = remainingMs() > 0;
  const frozen = issuing || Boolean(state.submission);
  recBtn.className = recording ? "btn btn-danger-outline" : rec.hasClip ? "btn" : "btn btn-primary";
  recBtn.innerHTML = recording
    ? `${icon("stop", 16)}<span>Berhenti</span>`
    : processing ? "<span>Memproses…</span>" : rec.hasClip
      ? `${icon("redo", 18)}<span>Rekam ulang</span>`
      : `<span class="rec-dot"></span><span>Mulai rekam</span>`;
  recBtn.disabled = !recording && (processing || frozen || rec.starting || !beforeDeadline);
  playBtn.innerHTML = `${icon(rec.playing ? "pause" : "play", 18)}<span>${rec.playing ? "Jeda" : "Putar ulang"}</span>`;
  playBtn.disabled = !rec.hasClip || recording || processing || state.submission?.inFlight;
  fileInput.disabled = recording || processing || rec.starting || frozen || !beforeDeadline || rec.hasClip;
  $("#upload-label").setAttribute("aria-disabled", String(fileInput.disabled));
  newChallenge.hidden = Boolean(state.submission) || (!issuing && beforeDeadline && !rec.hasClip) || recording || processing || rec.starting;
  newChallenge.disabled = issuing;

  if (recording) renderRecordingProgress();
  else {
    $("#clock").textContent = formatClock(processing && !rec.hasClip ? rec.elapsedMs : rec.durationMs);
    drawWave(wave, rec.peaks, { progress: rec.playing ? rec.playProgress : null });
  }

  submitBtn.disabled = state.submission ? state.submission.inFlight : !rec.accepted || issuing || !beforeDeadline;
  if (!state.submission?.inFlight) {
    submitBtn.querySelector("span").textContent = state.submission ? "Kirim ulang" : "Kirim untuk verifikasi";
  }
  renderCheckPanel();
}

function renderRecordingProgress() {
  if (state.step !== 2) return;
  $("#clock").textContent = formatClock(rec.elapsedMs);
  drawWave(wave, rec.liveLevels, { live: true, color: "#B42318" });
}

function renderCheckPanel() {
  const panel = $("#check-panel");
  const big = (cls, ic, title, text) =>
    `<div class="check-panel"><span class="big-icon ${cls}">${ic}</span><span style="font-size:20px;font-weight:800">${title}</span><span class="muted" style="font-size:14px">${text}</span></div>`;
  const spinner = `<span class="spinner" style="width:32px;height:32px;border:3px solid var(--primary);border-right-color:transparent;border-radius:999px;animation:spin .8s linear infinite"></span>`;
  switch (rec.phase) {
    case "empty":
      panel.innerHTML = big("idle", icon("mic", 36), "Belum ada rekaman", "Tekan Mulai rekam, ucapkan kalimat, lalu tekan Berhenti.");
      break;
    case "recording":
      panel.innerHTML = big("bad", `<span class="rec-dot" style="width:20px;height:20px;animation:pulse 1s infinite"></span>`, "Merekam…", "Tekan Berhenti setelah selesai berbicara.");
      break;
    case "processing":
      panel.innerHTML = big("idle", spinner, "Memproses rekaman", "Menyiapkan audio sebelum pemeriksaan kualitas.");
      break;
    case "checking":
      panel.innerHTML = big("idle", spinner, "Memeriksa rekaman…", "Server sedang memeriksa kualitas audio.");
      break;
    case "accepted":
      panel.innerHTML =
        big("ok", icon("check", 40, 2.75), "Kualitas audio lolos", "Kode dan kecocokan suara diperiksa setelah pengiriman.") +
        `<ul class="check-list" style="margin-top:20px">
          <li><span class="tick ok">${icon("check", 13, 3)}</span>Durasi sesuai (${formatClock(rec.durationMs)})</li>
          <li><span class="tick ok">${icon("check", 13, 3)}</span>Volume dan kejelasan suara cukup</li>
        </ul>`;
      break;
    case "rejected":
      panel.innerHTML =
        big("bad", icon("x", 40, 2.75), "Rekaman perlu diulang", "Perbaiki hal berikut lalu rekam ulang.") +
        `<ul class="check-list" style="margin-top:20px">${rec.issuesText.map((t) => `<li><span class="tick bad">${icon("x", 13, 3)}</span>${esc(t)}</li>`).join("")}</ul>`;
      break;
    case "error":
      panel.innerHTML =
        big("warn", icon("alert", 36), "Belum dapat diperiksa", esc(rec.error)) +
        (rec.hasClip && rec.errorRetryable ? `<div class="center" style="margin-top:16px"><button type="button" class="btn btn-sm" id="recheck">Periksa ulang</button></div>` : "");
      $("#recheck")?.addEventListener("click", () => rec.checkQuality());
      break;
  }
}

function beginAnotherChallenge() {
  if (issuing || state.submission || rec.phase === "recording" || rec.phase === "processing" || rec.starting) return;
  if (state.challenge || state.result) clearAttempt();
  if (state.step !== 2) goStep(2);
  issueChallenge();
}

newChallenge.addEventListener("click", beginAnotherChallenge);
recBtn.addEventListener("click", () => {
  if (rec.phase === "recording") return rec.stop();
  if (!remainingMs() || state.submission || issuing) return;
  return rec.hasClip ? beginAnotherChallenge() : rec.start();
});
playBtn.addEventListener("click", () => rec.togglePlay());
fileInput.addEventListener("change", () => {
  const f = fileInput.files?.[0];
  if (f && !fileInput.disabled && remainingMs()) rec.setClip(f);
  fileInput.value = "";
});
$("#back-1").addEventListener("click", () => {
  if (state.submission && !window.confirm("Hasil belum terkonfirmasi dan permintaan masih bisa selesai. Tinggalkan rekaman dan opsi kirim ulang?")) return;
  clearAttempt();
  goStep(1);
  loadSessions();
});
window.addEventListener("resize", () => state.step === 2 && renderRecorder());

submitBtn.addEventListener("click", submitVerification);

async function submitVerification() {
  if (state.step !== 2 || state.submission?.inFlight || issuing) return;
  if (!state.submission) {
    if (!rec.accepted || !remainingMs()) return tickChallenge();
    const session = state.session.id;
    const student = state.student.id;
    const challenge = state.challenge.id;
    const key = submitAction.keyFor(`${session}|${student}|${challenge}|${rec.clipId}`);
    const form = new FormData();
    form.set("student_id", student);
    form.set("challenge_id", challenge);
    form.set("audio", rec.clip, rec.clip.name);
    state.submission = { path: `/sessions/${session}/verifications`, key, form };
  }
  const operation = state.submission;
  operation.inFlight = true;
  setBusy(submitBtn, true, "Memverifikasi suara…");
  renderRecorder();
  setAlert($("#s2-alert"), "");
  try {
    const data = await withRetry(() => state.submission === operation ? request(operation.path, {
      method: "POST", form: operation.form, key: operation.key, signal: AbortSignal.timeout(90_000),
    }) : null, {
      onWait: (ms) => {
        if (state.submission === operation) setAlert($("#s2-alert"), `Hasil belum terkonfirmasi. Mencoba lagi dalam ${Math.ceil(ms / 1000)} detik…`, "info");
      },
    });
    if (state.submission !== operation) return;
    if (typeof data?.quality?.accepted !== "boolean" || !["saved", "already_recorded", "not_recorded"].includes(data.attendance_state)) {
      throw new ApiError({ status: 0, code: "INVALID_RESPONSE", message: "Respons verifikasi belum dapat dibaca." });
    }
    clearAttempt();
    state.result = data;
    setAlert($("#s2-alert"), "");
    showResult();
  } catch (err) {
    if (state.submission === operation) handleVerifyError(err);
  } finally {
    operation.inFlight = false;
    if (!state.submission || state.submission === operation) {
      setBusy(submitBtn, false);
      renderRecorder();
    }
  }
}

function handleVerifyError(err) {
  const code = err?.code;
  if (err?.retryable || err?.status >= 500) {
    return setAlert(
      $("#s2-alert"),
      `${errorMessage(err)} Kehadiran belum terkonfirmasi. Gunakan Kirim ulang untuk mengirim rekaman yang sama.`,
      "warn",
    );
  }
  clearAttempt();
  if (code === "SESSION_NOT_ACTIVE" || code === "SESSION_NOT_FOUND") {
    return sessionUnavailable("Sesi sudah ditutup sebelum rekaman diterima. Pilih sesi yang sedang dibuka.");
  }
  if (code === "STUDENT_NOT_FOUND") {
    chooseStudent(null);
    goStep(1);
    return setAlert($("#s1-alert"), errorMessage(err), "error");
  }
  const next = code === "IDEMPOTENCY_KEY_EXPIRED" ? " Periksa kehadiran bersama dosen sebelum memulai percobaan baru." : " Minta kode baru dan rekam kembali.";
  setAlert($("#s2-alert"), errorMessage(err) + next, "warn");
}

// ================================================================ LANGKAH 3
function showResult() {
  const r = state.result;
  const s = state.session;
  const st = state.student;
  const iconEl = $("#r-icon");
  let title;
  let text;
  let badge = "";
  let tone;
  let actions;
  const next = `<button type="button" class="btn" id="next-person">${icon("redo", 18)}<span>Absen peserta berikutnya</span></button>`;
  const home = `<a class="btn btn-primary" href="index.html">Kembali ke beranda</a>`;
  const retry = `<button type="button" class="btn btn-primary" id="retry-record">${icon("mic", 18)}<span>Rekam ulang</span></button>`;

  if (!r.quality?.accepted) {
    tone = ["warn", "alert"];
    title = "Rekaman perlu diulang";
    const issues = (r.quality?.issues || []).map(issueText);
    text = issues.length ? `Kualitas rekaman belum cukup: ${issues.join(", ")}.` : "Kualitas rekaman belum cukup.";
    badge = `<span class="badge badge-warn">BELUM TERCATAT</span>`;
    actions = retry + next;
  } else if (r.attendance_state === "saved") {
    tone = ["ok", "check"];
    title = "Kehadiran tersimpan";
    badge = `<span class="badge badge-ok" style="font-size:14px">HADIR</span>`;
    text = "Verifikasi suara berhasil dan kehadiran telah dicatat.";
    actions = home + next;
  } else if (r.attendance_state === "already_recorded") {
    tone = ["ok", "check"];
    title = "Kehadiran sudah tercatat";
    badge = `<span class="badge badge-info">SUDAH TERCATAT</span>`;
    text = "Catatan kehadiran Anda untuk sesi ini sudah ada sebelumnya. Status akhir dapat dilihat oleh dosen.";
    actions = home + next;
  } else if (r.code_check === "mismatch" || r.code_check === "unreadable") {
    const mismatch = r.code_check === "mismatch";
    tone = ["warn", "alert"];
    title = mismatch ? "Kode tidak cocok" : "Kode tidak terbaca";
    badge = `<span class="badge badge-warn">BELUM TERCATAT</span>`;
    text = mismatch
      ? "Kode dari rekaman berbeda. Minta kode baru, lalu baca tiap digit sesuai yang tampil."
      : "Enam digit belum terbaca dengan jelas. Minta kode baru dan rekam kembali.";
    actions = retry + next;
  } else if (r.model_result === "ULANGI") {
    tone = ["warn", "alert"];
    title = "Verifikasi perlu diulang";
    badge = `<span class="badge badge-warn">BELUM TERCATAT</span>`;
    text = "Suara belum dapat dipastikan. Rekam ulang dengan suara yang jelas di tempat yang lebih tenang.";
    actions = retry + next;
  } else if (r.model_result === "TOLAK") {
    tone = ["bad", "x"];
    title = "Suara tidak cocok";
    badge = `<span class="badge badge-danger">DITOLAK</span>`;
    text = `Suara tidak cocok dengan profil ${st.name}. Pastikan identitas yang dipilih sudah benar.`;
    actions = retry + `<button type="button" class="btn" id="change-id">${icon("user", 18)}<span>Ganti identitas</span></button>`;
  } else {
    tone = ["warn", "alert"];
    title = "Kehadiran belum tercatat";
    badge = `<span class="badge badge-warn">BELUM TERCATAT</span>`;
    text = "Percobaan ini tidak menyimpan kehadiran. Silakan rekam ulang.";
    actions = retry + next;
  }

  iconEl.className = `big-icon lg ${tone[0]}`;
  iconEl.innerHTML = icon(tone[1], 44, 2.75);
  $("#r-title").textContent = title;
  $("#r-badge").innerHTML = badge;
  $("#r-text").textContent = text;
  const rows = [
    ["Nama", st.name],
    ["NIM", st.nim],
    ["Mata kuliah", COURSE],
    ["Ruangan", ROOM],
    ["Pertemuan", String(s.meeting_number)],
    ["Waktu", r.attendance_recorded_at ? formatDateTime(r.attendance_recorded_at) : "—"],
  ];
  $("#r-details").innerHTML = rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join("");
  $("#r-actions").innerHTML = actions;
  goStep(3);

  $("#next-person")?.addEventListener("click", nextPerson);
  $("#retry-record")?.addEventListener("click", beginAnotherChallenge);
  $("#change-id")?.addEventListener("click", () => {
    chooseStudent(null);
    goStep(1);
  });
}

/** Absen peserta berikutnya: kosongkan identitas, klip, dan hasil sebelumnya. */
function nextPerson() {
  state.studentQuery = "";
  chooseStudent(null);
  setAlert($("#s1-alert"), "");
  goStep(1);
  loadStudents();
  loadSessions();
  toast("Silakan pilih identitas peserta berikutnya.", "info", 3000);
}

// ================================================================ init
hydrateIcons();
goStep(1);
renderSessionInfo();
loadSessions();
connectEvents({
  admin: false,
  refetch: (kinds) => {
    if (kinds.has("sessions") && state.step === 1) loadSessions();
    if (kinds.has("sessions") && state.step === 2) refetchRecordingSession();
    if (kinds.has("students") && state.step === 1) loadStudents();
  },
});
