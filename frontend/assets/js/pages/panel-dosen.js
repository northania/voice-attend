// 06 · Panel dosen
// GET /admin/access, GET /sessions, GET /admin/sessions/{id}/report(/{student_id}),
// POST .../corrections, POST /admin/sessions/{id}/close, GET .../report.csv,
// GET /admin/events, DELETE /admin/access.
import { request, errorMessage, withRetry, IdempotentAction } from "../api.js";
import { COURSE, ROOM } from "../config.js";
import { connectEvents } from "../events.js";
import { requireAccess, lockPanel, adminCall, toAccessPage } from "../admin.js";
import {
  renderHeader, hydrateIcons, icon, esc, $, debounce, setAlert, setBusy, toast,
  formatCalendarDate, sessionRange, sessionBadge, attendanceBadge, formatTime, formatDateTime,
} from "../ui.js";

renderHeader({ mode: "lecturer", active: "panel" });
hydrateIcons();
$("#course-room").textContent = `${COURSE} · ${ROOM}`;

const state = {
  sessions: [],
  session: null,
  query: "",
  rows: [], // baris tabel (hasil pencarian, berpaginasi)
  next: null,
  allRows: [], // semua peserta (untuk ringkasan & pilihan koreksi)
  selectedStudentId: null,
  confirmClose: false,
};
let stopEvents = () => {};
let reportReq = 0;
const abort = new AbortController();
const closeAction = new IdempotentAction();
const corrAction = new IdempotentAction();

const api = (path, opts = {}) => adminCall(() => request(path, { admin: true, signal: abort.signal, ...opts }), cleanup);

function cleanup() {
  // Tutup stream, batalkan fetch admin, buang data rekap dari layar.
  stopEvents();
  abort.abort();
  state.rows = [];
  state.allRows = [];
  $("#panel").hidden = true;
}

$("#lock-panel").addEventListener("click", () => lockPanel(cleanup));

// ------------------------------------------------------------ sesi
async function loadSessions() {
  let items = [];
  let offset = 0;
  do {
    const data = await api(`/sessions?limit=100&offset=${offset}`);
    items = items.concat(data.items);
    offset = data.next_offset;
  } while (offset != null && items.length < 500);
  state.sessions = items;

  const wanted = new URLSearchParams(location.search).get("session");
  const keep = state.session && items.find((s) => s.id === state.session.id);
  state.session =
    keep ||
    (wanted && items.find((s) => s.id === wanted)) ||
    items.find((s) => s.status === "active") ||
    items.find((s) => s.status === "scheduled") ||
    items[0] ||
    null;
  renderSessionSelect();
  renderSessionBar();
}

function renderSessionSelect() {
  const sel = $("#session-select");
  if (!state.sessions.length) {
    sel.innerHTML = `<option value="">Belum ada sesi</option>`;
    sel.disabled = true;
    return;
  }
  sel.disabled = false;
  const label = { active: "Dibuka", scheduled: "Terjadwal", closed: "Ditutup" };
  sel.innerHTML = state.sessions
    .map((s) => `<option value="${s.id}"${s.id === state.session?.id ? " selected" : ""}>Pertemuan ${s.meeting_number} · ${esc(formatCalendarDate(s.session_date))} · ${esc(sessionRange(s))} · ${label[s.status] || s.status}</option>`)
    .join("");
}

$("#session-select").addEventListener("change", (e) => {
  state.session = state.sessions.find((s) => s.id === e.target.value) || null;
  state.selectedStudentId = null;
  state.confirmClose = false;
  history.replaceState(null, "", state.session ? `?session=${state.session.id}` : location.pathname);
  renderSessionBar();
  loadReport();
});

function counts() {
  const c = { HADIR: 0, TIDAK_HADIR: 0, BELUM_HADIR: 0 };
  for (const r of state.allRows) c[r.attendance.status] = (c[r.attendance.status] || 0) + 1;
  return c;
}

function renderSessionBar() {
  const bar = $("#session-bar");
  const s = state.session;
  if (!s) {
    bar.hidden = true;
    return;
  }
  bar.hidden = false;
  const c = counts();
  const stats =
    s.status === "scheduled"
      ? ""
      : `<div class="stats">
          <div class="stat"><b>${c.HADIR}</b><span>Hadir</span></div>
          <div class="stat"><b>${c.TIDAK_HADIR}</b><span>Tidak hadir</span></div>
          <div class="stat"><b>${c.BELUM_HADIR}</b><span>Belum hadir</span></div>
        </div>`;
  let closeCtl = "";
  if (s.status === "active") {
    closeCtl = state.confirmClose
      ? `<span class="small" style="color:#D5DCE6">Tutup sesi sekarang?</span>
         <button type="button" class="btn btn-md btn-on-dark" id="close-yes" style="background:#fff;color:var(--ink)">Ya, tutup</button>
         <button type="button" class="btn btn-md btn-on-dark" id="close-no">Batal</button>`
      : `<button type="button" class="btn btn-md btn-on-dark" id="close-session">Tutup sesi</button>`;
  }
  bar.innerHTML = `
    <div class="left">
      <span class="ic-dark">${icon("cal", 20)}</span>
      <div><div class="sub">Pertemuan ${s.meeting_number} · ${COURSE} · ${ROOM}</div>
      <div class="main-text">${esc(formatCalendarDate(s.session_date))} · ${esc(sessionRange(s))}</div></div>
    </div>
    <div class="row" style="gap:24px">${stats}${sessionBadge(s.status, true)}${closeCtl}</div>`;
  $("#close-session")?.addEventListener("click", () => {
    state.confirmClose = true;
    renderSessionBar();
    $("#close-yes")?.focus();
  });
  $("#close-no")?.addEventListener("click", () => {
    state.confirmClose = false;
    renderSessionBar();
  });
  $("#close-yes")?.addEventListener("click", closeSession);
}

async function closeSession() {
  const s = state.session;
  const btn = $("#close-yes");
  setBusy(btn, true, "Menutup…");
  try {
    const data = await withRetry(() => api(`/admin/sessions/${s.id}/close`, { method: "POST", json: {}, key: closeAction.keyFor(s.id) }));
    closeAction.reset();
    state.confirmClose = false;
    const idx = state.sessions.findIndex((x) => x.id === s.id);
    if (idx >= 0) state.sessions[idx] = data.session;
    state.session = data.session;
    renderSessionSelect();
    renderSessionBar();
    toast("Sesi ditutup.", "ok");
    loadReport();
  } catch (err) {
    setAlert($("#panel-alert"), `Sesi gagal ditutup. ${errorMessage(err)}`, err.retryable ? "warn" : "error");
    state.confirmClose = false;
    renderSessionBar();
  }
}

// ------------------------------------------------------------ rekap
async function fetchAllRows(sessionId) {
  let items = [];
  let offset = 0;
  do {
    const data = await api(`/admin/sessions/${sessionId}/report?limit=100&offset=${offset}`);
    items = items.concat(data.items);
    offset = data.next_offset;
  } while (offset != null && items.length < 2000);
  return items;
}

async function loadReport({ append = false } = {}) {
  const s = state.session;
  const id = ++reportReq;
  if (!s) {
    state.rows = [];
    state.allRows = [];
    renderTable();
    renderCorrectionForm();
    return;
  }
  try {
    const q = encodeURIComponent(state.query);
    const offset = append ? state.next || 0 : 0;
    const [page, all] = await Promise.all([
      api(`/admin/sessions/${s.id}/report?q=${q}&limit=50&offset=${offset}`),
      append ? Promise.resolve(state.allRows) : fetchAllRows(s.id),
    ]);
    if (id !== reportReq) return; // abaikan respons lama
    state.rows = append ? [...state.rows, ...page.items] : page.items;
    state.next = page.next_offset;
    state.allRows = all;
    if (page.session) {
      state.session = page.session;
      const i = state.sessions.findIndex((x) => x.id === page.session.id);
      if (i >= 0) state.sessions[i] = page.session;
    }
    setAlert($("#panel-alert"), "");
  } catch (err) {
    if (err?.name === "AbortError" || id !== reportReq) return;
    setAlert($("#panel-alert"), `Rekap gagal dimuat. ${errorMessage(err)}`, "error");
  }
  renderSessionBar();
  renderTable();
  renderCorrectionForm();
  if (state.selectedStudentId) loadDetail(state.selectedStudentId, { quiet: true });
}

function renderTable() {
  const tbody = $("#rows");
  const empty = $("#table-empty");
  const s = state.session;
  let emptyText = "";
  if (!state.sessions.length) emptyText = "Belum ada sesi. Buat sesi baru untuk mulai mengabsen.";
  else if (!s) emptyText = "Pilih sesi pertemuan.";
  else if (s.status === "scheduled") emptyText = "Sesi belum dimulai. Daftar peserta muncul saat sesi dibuka.";
  else if (!state.rows.length) emptyText = state.query ? "Tidak ada mahasiswa yang cocok dengan pencarian." : "Belum ada peserta pada sesi ini.";
  empty.textContent = emptyText;
  empty.hidden = !emptyText;
  tbody.innerHTML = state.rows
    .map((r) => {
      const a = r.attendance;
      const sel = r.student.id === state.selectedStudentId;
      const source = a.source === "voice" ? "Suara" : a.source === "manual" ? "Manual" : "—";
      const act = a.status === "BELUM_HADIR" ? "Tinjau" : "Detail";
      return `<tr class="${sel ? "selected" : ""}">
        <td class="num muted">${esc(r.student.nim)}</td>
        <td style="font-weight:600">${esc(r.student.name)}</td>
        <td>${attendanceBadge(a.status)}</td>
        <td class="num">${a.recorded_at ? esc(formatTime(a.recorded_at)) : "—"}</td>
        <td class="muted">${source}</td>
        <td class="actions"><button type="button" class="btn btn-sm${act === "Tinjau" ? " btn-primary" : ""}" data-student="${r.student.id}" aria-label="${act} ${esc(r.student.name)}">${act}</button></td>
      </tr>`;
    })
    .join("");
  $("#table-more").hidden = state.next == null;
  $("#export-csv").disabled = !s;
}

$("#rows").addEventListener("click", (e) => {
  const b = e.target.closest("[data-student]");
  if (!b) return;
  state.selectedStudentId = b.dataset.student;
  renderTable();
  loadDetail(b.dataset.student);
  $("#corr-student").value = b.dataset.student;
});
$("#load-more").addEventListener("click", () => loadReport({ append: true }));
$("#search").addEventListener(
  "input",
  debounce((e) => {
    state.query = e.target.value.trim().slice(0, 60);
    loadReport();
  }, 300),
);

// ------------------------------------------------------------ detail
const ATTEMPT_STATE = { pending: "Diproses", quality_rejected: "Kualitas ditolak", challenge_rejected: "Pemeriksaan kode tidak lolos", decided: "Diputuskan", failed: "Gagal diproses" };
const CODE_CHECK = { matched: "Kode cocok", mismatch: "Kode tidak cocok", unreadable: "Kode tidak terbaca", not_run: "Kode belum diperiksa" };
const MODEL = { HADIR: "Suara cocok (HADIR)", ULANGI: "Suara perlu diperiksa ulang", TOLAK: "Suara tidak cocok" };
const STATUS_TEXT = { HADIR: "Hadir", TIDAK_HADIR: "Tidak hadir", BELUM_HADIR: "Belum hadir" };

function attemptLabel(attempt) {
  const stages = [ATTEMPT_STATE[attempt.state] || attempt.state, CODE_CHECK[attempt.code_check]];
  if (attempt.model_result) stages.push(MODEL[attempt.model_result] || attempt.model_result);
  else if (attempt.state === "challenge_rejected") stages.push("Suara tidak diperiksa");
  return stages.filter(Boolean).join(" · ");
}

async function loadDetail(studentId, { quiet = false } = {}) {
  const box = $("#detail");
  const s = state.session;
  if (!s) return;
  box.hidden = false;
  if (!quiet) box.innerHTML = `<div class="detail muted">Memuat detail…</div>`;
  try {
    const d = await api(`/admin/sessions/${s.id}/report/${studentId}`);
    if (studentId !== state.selectedStudentId) return;
    const st = d.row.student;
    const a = d.row.attendance;
    const attempts = d.attempts.length
      ? d.attempts
          .map((t) => `<li><span>${esc(formatDateTime(t.submitted_at))}</span><span>${esc(attemptLabel(t))}${t.reason_code ? ` <span class="muted">(${esc(t.reason_code)})</span>` : ""}</span></li>`)
          .join("")
      : `<li class="muted">Belum ada percobaan verifikasi.</li>`;
    const corrections = d.corrections.length
      ? d.corrections
          .map((c) => `<li><span>${esc(formatDateTime(c.created_at))}</span><span>${esc(STATUS_TEXT[c.previous_status] || "Belum ada catatan")} → <strong>${esc(STATUS_TEXT[c.new_status] || c.new_status)}</strong> · ${esc(c.reason)}</span></li>`)
          .join("")
      : `<li class="muted">Belum ada koreksi.</li>`;
    box.innerHTML = `
      <div class="detail">
        <div class="spread">
          <div class="row" style="gap:14px">
            <h2 id="detail-title" style="font-size:18px;font-weight:700">${esc(st.name)}</h2>
            <span class="muted num">${esc(st.nim)}</span>
            ${attendanceBadge(a.status)}
          </div>
          <button type="button" class="btn btn-sm btn-ghost" id="close-detail">${icon("x", 16)}<span>Tutup</span></button>
        </div>
        <div class="grid-auto">
          <div><div class="eyebrow" style="margin-bottom:8px">Percobaan verifikasi</div><ul class="history">${attempts}</ul></div>
          <div><div class="eyebrow" style="margin-bottom:8px">Riwayat koreksi</div><ul class="history">${corrections}</ul></div>
        </div>
      </div>`;
    $("#close-detail").addEventListener("click", () => {
      state.selectedStudentId = null;
      box.hidden = true;
      renderTable();
    });
  } catch (err) {
    if (err?.name === "AbortError") return;
    box.innerHTML = `<div class="detail"><div class="alert alert-error">${icon("alert", 18)}<div>${esc(errorMessage(err))}</div></div></div>`;
  }
}

// ------------------------------------------------------------ koreksi
function renderCorrectionForm() {
  const sel = $("#corr-student");
  const current = sel.value || state.selectedStudentId;
  const s = state.session;
  const blocked = !s || s.status === "scheduled" || !state.allRows.length;
  sel.innerHTML = state.allRows.length
    ? state.allRows.map((r) => `<option value="${r.student.id}"${r.student.id === current ? " selected" : ""}>${esc(r.student.name)} — ${esc(r.student.nim)}</option>`).join("")
    : `<option value="">Tidak ada peserta</option>`;
  for (const el of ["#corr-student", "#corr-status", "#corr-reason", "#corr-save"]) $(el).disabled = blocked;
  if (s?.status === "scheduled") setAlert($("#corr-alert"), "Koreksi tersedia setelah sesi dimulai.", "info");
  else if ($("#corr-alert").classList.contains("alert-info")) setAlert($("#corr-alert"), "");
}

function corrFieldError(id, msg) {
  const el = $(id);
  el.textContent = msg || "";
  el.hidden = !msg;
}
$("#corr-status").addEventListener("change", () => corrFieldError("#corr-status-error", ""));
$("#corr-reason").addEventListener("input", () => corrFieldError("#corr-reason-error", ""));
$("#corr-cancel").addEventListener("click", () => {
  $("#corr-status").value = "";
  $("#corr-reason").value = "";
  corrFieldError("#corr-status-error", "");
  corrFieldError("#corr-reason-error", "");
  setAlert($("#corr-alert"), "");
  corrAction.reset();
});

$("#corr-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const s = state.session;
  const studentId = $("#corr-student").value;
  const status = $("#corr-status").value;
  const reason = $("#corr-reason").value.trim();
  let bad = false;
  if (!status) {
    corrFieldError("#corr-status-error", "Pilih status baru.");
    bad = true;
  }
  if (!reason) {
    corrFieldError("#corr-reason-error", "Alasan koreksi wajib diisi.");
    bad = true;
  }
  if (bad || !s || !studentId) return;
  const btn = $("#corr-save");
  setBusy(btn, true, "Menyimpan…");
  setAlert($("#corr-alert"), "");
  try {
    const key = corrAction.keyFor([s.id, studentId, status, reason].join("|"));
    const data = await withRetry(() =>
      api(`/admin/sessions/${s.id}/report/${studentId}/corrections`, { method: "POST", json: { status, reason }, key }),
    );
    corrAction.reset();
    $("#corr-status").value = "";
    $("#corr-reason").value = "";
    const name = state.allRows.find((r) => r.student.id === studentId)?.student.name || "Mahasiswa";
    setAlert($("#corr-alert"), `Koreksi tersimpan: ${name} → ${data.attendance.status === "HADIR" ? "Hadir" : "Tidak hadir"}.`, "ok");
    state.selectedStudentId = studentId;
    loadReport();
  } catch (err) {
    if (err.code === "VALIDATION_ERROR" && err.details?.field === "reason") corrFieldError("#corr-reason-error", "Alasan 1–500 karakter.");
    if (err.code === "SESSION_NOT_STARTED") loadSessions().then(loadReport);
    if (err.code === "PARTICIPANT_NOT_FOUND") loadReport();
    // Input dipertahankan; untuk galat sementara, Simpan lagi memakai key yang sama.
    setAlert($("#corr-alert"), errorMessage(err), err.retryable ? "warn" : "error");
  } finally {
    setBusy(btn, false);
  }
});

// ------------------------------------------------------------ CSV
$("#export-csv").addEventListener("click", async () => {
  const s = state.session;
  if (!s) return;
  const btn = $("#export-csv");
  setBusy(btn, true, "Menyiapkan…");
  try {
    const res = await adminCall(() => request(`/admin/sessions/${s.id}/report.csv`, { admin: true, raw: true }), cleanup);
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") || "";
    const name = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd)?.[1] || `kehadiran-pertemuan-${s.meeting_number}.csv`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = decodeURIComponent(name);
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast("CSV diunduh. Saat membuka di Excel, impor kolom NIM sebagai Teks.", "ok", 6000);
  } catch (err) {
    setAlert($("#panel-alert"), `Ekspor gagal. ${errorMessage(err)}`, "error");
  } finally {
    setBusy(btn, false);
  }
});

// ------------------------------------------------------------ init
(async function init() {
  try {
    if (!(await requireAccess())) return;
  } catch (err) {
    $("#panel-loading").textContent = errorMessage(err);
    return;
  }
  $("#panel-loading").hidden = true;
  $("#panel").hidden = false;
  try {
    await loadSessions();
  } catch (err) {
    setAlert($("#panel-alert"), `Daftar sesi gagal dimuat. ${errorMessage(err)}`, "error");
  }
  await loadReport();

  stopEvents = connectEvents({
    admin: true,
    selectedSessionId: () => state.session?.id,
    onLocked: () => {
      cleanup();
      toAccessPage("expired");
    },
    refetch: async (kinds) => {
      try {
        if (kinds.has("sessions")) await loadSessions();
        if (kinds.has("report") || kinds.has("sessions")) await loadReport();
      } catch {
        /* galat ditampilkan oleh loadReport */
      }
    },
  });

  // Kembali dari tab yang lama tidak aktif: cek akses lagi.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") requireAccess().catch(() => {});
  });
})();
