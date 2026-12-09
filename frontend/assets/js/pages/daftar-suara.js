// 02a · Daftar suara: panduan backend, cek kualitas per slot, lalu validasi ucapan saat submit.
import { ApiError, request, errorMessage, withRetry, IdempotentAction } from "../api.js";
import { CONSENT_TEXT, CONSENT_VERSION } from "../config.js";
import { ClipRecorder, drawWave, formatClock } from "../recorder.js";
import { renderHeader, hydrateIcons, icon, esc, $, setAlert, setBusy } from "../ui.js";

renderHeader({ active: "enroll" });

const form = $("#enroll-form");
const nameInput = $("#nama");
const nimInput = $("#nim");
const consent = $("#consent");
const submitBtn = $("#submit");
const alertBox = $("#form-alert");
const promptsAlert = $("#prompts-alert");
$("#consent-text").textContent = CONSENT_TEXT;

const SLOTS = [
  { code: "K01", title: "Identitas" },
  { code: "K02", title: "Kalimat mata kuliah" },
  { code: "K03", title: "Angka" },
];

const action = new IdempotentAction();
let prompts = new Map();
let pending = null;
let submitting = false;
let slots = null;

function promptText(code) {
  const template = prompts.get(code);
  if (!template) return "Teks panduan belum tersedia.";
  const fields = { name: nameInput.value.trim() || "[nama lengkap]", nim: [...nimInput.value.trim()].join(" ") || "[NIM]" };
  return `“${template.replace(/\{(name|nim)\}/g, (_, field) => fields[field])}”`;
}

slots = SLOTS.map((def, index) => {
  const el = document.createElement("section");
  el.className = "card slot";
  el.setAttribute("aria-labelledby", `slot-${index}-title`);
  el.innerHTML = `
    <div class="slot-text">
      <div class="row" style="gap:10px">
        <span class="chip-code">${def.code}</span>
        <h3 id="slot-${index}-title">${def.title}</h3>
        <span class="badge badge-warn" data-role="pill">Menunggu</span>
      </div>
      <p class="sentence" data-role="sentence"></p>
      ${def.code === "K01" ? '<p class="small muted">Isi nama dan NIM sebelum merekam. Baca NIM digit per digit, termasuk nol awal.</p>' : ""}
    </div>
    <div class="slot-ctrl">
      <div class="rec-buttons">
        <button type="button" class="btn btn-primary btn-md" data-role="rec"></button>
        <label class="btn btn-md" data-role="upload-label">${icon("upload", 18)}<span>Unggah audio</span>
          <input type="file" class="sr-only" accept="audio/*,.wav,.webm,.ogg,.mp3,.m4a,.mp4,.aac,.flac,.3gp" data-role="file">
        </label>
        <button type="button" class="btn btn-md" data-role="play">${icon("play", 18)}<span>Putar ulang</span></button>
        <button type="button" class="btn btn-md" data-role="redo">${icon("redo", 18)}<span>Rekam ulang</span></button>
      </div>
      <div class="rec-status" data-role="status" aria-live="polite">
        <canvas class="wave-sm" data-role="wave" aria-hidden="true"></canvas>
        <span class="msg" data-role="msg"></span>
      </div>
    </div>`;
  $("#slots").appendChild(el);
  const q = (role) => el.querySelector(`[data-role="${role}"]`);
  const ui = { el, pill: q("pill"), sentence: q("sentence"), rec: q("rec"), file: q("file"), play: q("play"), redo: q("redo"), wave: q("wave"), msg: q("msg") };
  const rec = new ClipRecorder({
    name: def.code.toLowerCase(),
    onChange: () => renderSlot(def, ui, rec),
    onProgress: () => renderRecordingProgress(ui, rec),
  });

  ui.rec.addEventListener("click", () => (rec.phase === "recording" ? rec.stop() : rec.start()));
  ui.redo.addEventListener("click", () => rec.start());
  ui.play.addEventListener("click", () => rec.togglePlay());
  ui.file.addEventListener("change", () => {
    const f = ui.file.files?.[0];
    if (f) rec.setClip(f);
    ui.file.value = "";
  });
  ui.msg.addEventListener("click", (e) => {
    if (e.target.closest("[data-role=recheck]")) rec.checkQuality();
  });
  renderSlot(def, ui, rec);
  return { def, ui, rec };
});
hydrateIcons();

function renderSlot(def, ui, rec) {
  ui.sentence.textContent = promptText(def.code);
  const recording = rec.phase === "recording";
  const processing = rec.phase === "processing";
  const blocked = submitting || Boolean(pending) || !prompts.has(def.code) || (def.code === "K01" && !(validName() && validNim()));
  const mode = recording ? "stop" : processing ? "processing" : "record";
  if (ui.rec.dataset.mode !== mode) {
    ui.rec.dataset.mode = mode;
    ui.rec.innerHTML = recording ? `${icon("stop", 16)}<span>Berhenti</span>`
      : processing ? "<span>Memproses…</span>" : '<span class="rec-dot"></span><span>Rekam</span>';
  }
  ui.rec.className = recording ? "btn btn-md btn-danger-outline" : "btn btn-md btn-primary";
  ui.rec.hidden = rec.hasClip && !recording && !processing && rec.phase !== "error";
  ui.rec.disabled = !recording && (blocked || rec.starting || processing);
  ui.play.disabled = !rec.hasClip || recording || processing || submitting;
  ui.play.innerHTML = `${icon(rec.playing ? "pause" : "play", 18)}<span>${rec.playing ? "Jeda" : "Putar ulang"}</span>`;
  ui.redo.disabled = !rec.hasClip || recording || processing || blocked || rec.starting;
  ui.file.disabled = recording || processing || blocked || rec.starting;
  ui.file.closest("label").setAttribute("aria-disabled", String(ui.file.disabled));

  const pills = {
    empty: ["Menunggu", "badge-warn"],
    recording: ["Merekam", "badge-danger"],
    processing: ["Memproses", "badge-info"],
    checking: ["Memeriksa", "badge-info"],
    accepted: ["Kualitas lolos", "badge-ok"],
    rejected: ["Perlu rekam ulang", "badge-danger"],
    error: ["Perlu tindakan", "badge-danger"],
  };
  const [pillText, pillCls] = pills[rec.phase];
  ui.pill.textContent = pillText;
  ui.pill.className = `badge ${pillCls}`;

  ui.wave.hidden = !(recording || rec.hasClip);
  if (!recording && rec.hasClip) drawWave(ui.wave, rec.peaks, { progress: rec.playing ? rec.playProgress : null, bar: 3, gap: 3, minH: 3 });

  let msg = "";
  let cls = "msg";
  switch (rec.phase) {
    case "empty":
      msg = `${icon("info", 16)}Belum ada rekaman`;
      break;
    case "recording":
      cls += " live";
      msg = '<span class="rec-dot"></span><span data-role="elapsed"></span>';
      break;
    case "processing":
      msg = "Memproses rekaman";
      break;
    case "checking":
      msg = `<span class="spinner" style="width:14px;height:14px;border:2px solid currentColor;border-right-color:transparent;border-radius:999px;animation:spin .8s linear infinite"></span>Memeriksa kualitas…`;
      break;
    case "accepted":
      cls += " ok";
      msg = `${icon("check", 16, 2.5)}Kualitas lolos · ${formatClock(rec.durationMs)}`;
      break;
    case "rejected":
      cls += " bad";
      msg = `${icon("x", 16, 2.5)}${esc(rec.issuesText.join(", ") || "Kualitas belum cukup")}. Rekam ulang.`;
      break;
    case "error":
      cls += " bad";
      msg = `${icon("alert", 16)}${esc(rec.error)}${rec.hasClip && rec.errorRetryable ? ' <button type="button" class="btn btn-sm" data-role="recheck">Periksa ulang</button>' : ""}`;
      break;
  }
  ui.msg.className = cls;
  ui.msg.innerHTML = msg;
  if (recording) renderRecordingProgress(ui, rec);
  updateForm();
}

function renderRecordingProgress(ui, rec) {
  const elapsed = ui.msg.querySelector('[data-role="elapsed"]');
  const text = `Merekam ${formatClock(rec.elapsedMs)} / 00:30`;
  if (elapsed && elapsed.textContent !== text) elapsed.textContent = text;
  drawWave(ui.wave, rec.liveLevels, { live: true, color: "#B42318", bar: 3, gap: 3, minH: 3 });
}

function validName() {
  const v = nameInput.value.trim();
  return v.length <= 60 && /[\p{L}\p{N}]/u.test(v.normalize("NFKC"));
}
function validNim() {
  return /^[0-9]{10}$/.test(nimInput.value.trim());
}

function showFieldError(input, id, message) {
  const el = $(id);
  input.setAttribute("aria-invalid", message ? "true" : "false");
  el.textContent = message || "";
  el.hidden = !message;
}

function updateForm() {
  if (!slots) return;
  const accepted = slots.filter((s) => s.rec.accepted).length;
  $("#done-count").textContent = accepted;
  $("#progress-bar").style.width = `${(accepted / 3) * 100}%`;
  const missing = [];
  if (!validName()) missing.push("nama");
  if (!validNim()) missing.push("NIM 10 digit");
  if (accepted < 3) missing.push(`${3 - accepted} rekaman`);
  if (!consent.checked) missing.push("persetujuan");
  for (const input of [nameInput, nimInput, consent]) input.disabled = submitting || Boolean(pending);
  submitBtn.disabled = submitting || (!pending && (missing.length > 0 || prompts.size !== SLOTS.length));
  if (!submitting) submitBtn.querySelector("span").textContent = pending ? "Coba simpan lagi" : "Simpan profil";
  $("#submit-hint").textContent = missing.length && !submitting && !pending ? `Lengkapi: ${missing.join(", ")}` : "";
}

let identity = JSON.stringify([nameInput.value.trim(), nimInput.value.trim()]);

function updateIdentityClip() {
  const nextIdentity = JSON.stringify([nameInput.value.trim(), nimInput.value.trim()]);
  const { def, ui, rec } = slots[0];
  if (identity !== nextIdentity) {
    identity = nextIdentity;
    rec.reset({ silent: true });
  }
  renderSlot(def, ui, rec);
}

nameInput.addEventListener("input", () => {
  showFieldError(nameInput, "#nama-error", "");
  updateIdentityClip();
});
nameInput.addEventListener("blur", () => nameInput.value && !validName() && showFieldError(nameInput, "#nama-error", "Nama maksimal 60 karakter dan harus memuat huruf atau angka."));
nimInput.addEventListener("input", () => {
  nimInput.value = nimInput.value.replace(/\D/g, "").slice(0, 10);
  showFieldError(nimInput, "#nim-error", "");
  updateIdentityClip();
});
nimInput.addEventListener("blur", () => nimInput.value && !validNim() && showFieldError(nimInput, "#nim-error", "NIM harus tepat 10 digit angka."));
consent.addEventListener("change", updateForm);

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (submitBtn.disabled || submitting) return;
  setAlert(alertBox, "");
  if (!pending) {
    const name = nameInput.value.trim();
    const nim = nimInput.value.trim();
    const key = action.keyFor(JSON.stringify([name, nim, ...slots.map((s) => s.rec.clipId)]));
    const body = new FormData();
    body.set("name", name);
    body.set("nim", nim);
    body.set("consent_accepted", "true");
    body.set("consent_version", CONSENT_VERSION);
    slots.forEach((s, i) => body.set(`audio_${i + 1}`, s.rec.clip, s.rec.clip.name));
    pending = { key, body };
  }
  const { key, body } = pending;

  submitting = true;
  setBusy(submitBtn, true, "Memeriksa ucapan dan menyimpan…");
  slots.forEach((s) => renderSlot(s.def, s.ui, s.rec));
  try {
    const data = await withRetry(() => request("/enrollments", {
      method: "POST", form: body, key, signal: AbortSignal.timeout(210_000),
    }), {
      onWait: (ms) => setAlert(alertBox, `Server sibuk, mencoba lagi dalam ${Math.ceil(ms / 1000)} detik…`, "info"),
    });
    if (!data?.student?.id || typeof data.student.name !== "string" || typeof data.student.nim !== "string") {
      throw new ApiError({ status: 0, code: "INVALID_RESPONSE", message: "Konfirmasi pendaftaran belum dapat dibaca." });
    }
    pending = null;
    action.reset();
    slots.forEach((s) => s.rec.reset({ silent: true }));
    form.hidden = true;
    $("#done-text").textContent = `${data.student.name} (${data.student.nim}) sudah terdaftar. Sekarang Anda bisa melakukan absensi dengan suara.`;
    $("#done").hidden = false;
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (err) {
    if (!err?.retryable && !(err?.status >= 500)) pending = null;
    handleError(err);
  } finally {
    submitting = false;
    setBusy(submitBtn, false);
    slots.forEach((s) => renderSlot(s.def, s.ui, s.rec));
  }
});

function handleError(err) {
  const code = err?.code;
  if (code === "NIM_ALREADY_EXISTS") {
    showFieldError(nimInput, "#nim-error", "NIM ini sudah terdaftar. Gunakan Absen sekarang, atau periksa kembali NIM Anda.");
    nimInput.focus();
    return setAlert(alertBox, errorMessage(err), "error");
  }
  if (code === "VALIDATION_ERROR" && err.details?.field) {
    const f = err.details.field;
    if (f === "nim") showFieldError(nimInput, "#nim-error", "NIM harus tepat 10 digit angka.");
    if (f === "name") showFieldError(nameInput, "#nama-error", "Nama maksimal 60 karakter dan harus memuat huruf atau angka.");
  }
  const failedSlots = err.details?.slots;
  if (["AUDIO_QUALITY_FAILED", "AUDIO_SPEECH_MISMATCH", "AUDIO_UNREADABLE", "AUDIO_FORMAT_UNSUPPORTED"].includes(code) && failedSlots) {
    const failed = slots.filter(({ def }) => Object.hasOwn(failedSlots, def.code));
    for (const { rec, def, ui } of failed) {
      const issues = failedSlots[def.code];
      rec.phase = "rejected";
      rec.quality = { accepted: false, issues: Array.isArray(issues) ? issues : [] };
      renderSlot(def, ui, rec);
    }
    if (failed.length) {
      const names = failed.map(({ def }) => def.code).join(", ");
      return setAlert(alertBox, `${errorMessage(err)} Rekam ulang ${names} sesuai teks panduan.`, "error");
    }
  }
  if (pending) {
    return setAlert(alertBox, `${errorMessage(err)} Tekan Coba simpan lagi untuk mengirim pendaftaran yang sama.`, "warn");
  }
  setAlert(alertBox, errorMessage(err), "error");
}

async function loadPrompts() {
  setAlert(promptsAlert, "Memuat teks panduan…", "info");
  try {
    const data = await request("/enrollments/prompts", { signal: AbortSignal.timeout(12_000) });
    const templates = new Map(data.slots.map(({ code, template }) => [code, template]));
    if (templates.size !== SLOTS.length || !SLOTS.every(({ code }) => typeof templates.get(code) === "string" && templates.get(code).length)) {
      throw new Error("Enrollment prompts incomplete");
    }
    prompts = templates;
    setAlert(promptsAlert, "");
  } catch {
    setAlert(promptsAlert, "Teks panduan belum tersedia.", "error", '<button type="button" class="btn btn-sm" id="retry-prompts">Muat ulang panduan</button>');
    $("#retry-prompts").addEventListener("click", loadPrompts);
  }
  slots.forEach(({ def, ui, rec }) => renderSlot(def, ui, rec));
}

window.addEventListener("resize", () => slots.forEach((s) => renderSlot(s.def, s.ui, s.rec)));
updateForm();
loadPrompts();
