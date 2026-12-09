// Perekam satu klip suara: rekam lewat mikrofon (MediaRecorder) atau unggah file,
// lalu cek kualitas ke POST /audio/quality. Dipakai oleh Daftar suara (3 slot)
// dan Rekam suara (1 klip).
//
// State (phase):
//   empty      belum ada klip
//   recording  sedang merekam
//   processing menunggu data akhir atau menyiapkan klip
//   checking   klip ada, sedang dicek server
//   accepted   lolos kualitas (quality.accepted = true)
//   rejected   tidak lolos (quality.issues berisi alasan)
//   error      gagal (izin mikrofon, file terlalu besar, server tidak terjangkau, dll.)

import { request, errorMessage, issueText } from "./api.js";
import { MAX_CLIP_BYTES, MAX_CLIP_MS } from "./config.js";

const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm"];
const PEAK_COUNT = 72;
let clipCounter = 0;

export function canRecord() {
  return Boolean(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
}

function pickMime() {
  if (!window.MediaRecorder?.isTypeSupported) return "";
  return MIME_CANDIDATES.find((t) => MediaRecorder.isTypeSupported(t)) || "";
}

function extensionFor(type) {
  if (/webm/.test(type)) return "webm";
  if (/ogg/.test(type)) return "ogg";
  if (/mp4|m4a|aac/.test(type)) return "m4a";
  if (/wav/.test(type)) return "wav";
  if (/mpeg|mp3/.test(type)) return "mp3";
  return "webm";
}

function micErrorText(err) {
  switch (err?.name) {
    case "NotAllowedError":
    case "SecurityError":
      return "Izin mikrofon ditolak. Izinkan mikrofon di browser, atau gunakan Unggah audio.";
    case "NotFoundError":
    case "OverconstrainedError":
      return "Mikrofon tidak ditemukan. Sambungkan mikrofon, atau gunakan Unggah audio.";
    case "NotReadableError":
      return "Mikrofon sedang dipakai aplikasi lain.";
    default:
      return "Mikrofon tidak dapat digunakan di browser ini. Gunakan Unggah audio.";
  }
}

async function decodePeaks(file) {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) return null;
  let ctx;
  try {
    ctx = new Ctx();
    const buf = await ctx.decodeAudioData(await file.arrayBuffer());
    const data = buf.getChannelData(0);
    const size = Math.max(1, Math.floor(data.length / PEAK_COUNT));
    const peaks = [];
    let max = 0;
    // The waveform is a preview. Bound the synchronous work on the UI thread.
    const stride = Math.ceil(size / 256);
    for (let i = 0; i < PEAK_COUNT; i++) {
      let p = 0;
      for (let j = i * size; j < Math.min(data.length, (i + 1) * size); j += stride) p = Math.max(p, Math.abs(data[j]));
      peaks.push(p);
      max = Math.max(max, p);
    }
    return { peaks: peaks.map((p) => (max ? p / max : 0)), durationMs: Math.round(buf.duration * 1000) };
  } catch {
    return null;
  } finally {
    ctx?.close().catch(() => {});
  }
}

function resample(levels, n = PEAK_COUNT) {
  if (!levels.length) return [];
  const out = [];
  for (let i = 0; i < n; i++) out.push(levels[Math.min(levels.length - 1, Math.floor((i / n) * levels.length))]);
  const max = Math.max(...out, 0.0001);
  return out.map((v) => v / max);
}

export class ClipRecorder {
  /**
   * @param {object} o  name: awalan nama file; onChange(recorder): dipanggil setiap state berubah
   * onProgress(recorder): memperbarui visual saat merekam
   */
  constructor({ name = "rekaman", onChange = () => {}, onProgress = onChange } = {}) {
    this.name = name;
    this.onChange = onChange;
    this.onProgress = onProgress;
    this.phase = "empty";
    this.clip = null; // File yang akan dikirim
    this.clipId = 0; // berubah setiap klip baru (untuk Idempotency-Key & membuang respons lama)
    this.url = null;
    this.peaks = [];
    this.liveLevels = [];
    this.durationMs = 0;
    this.elapsedMs = 0;
    this.quality = null;
    this.error = "";
    this.playing = false;
    this.starting = false;
    this.playProgress = 0;
    this.audio = new Audio();
    this.audio.addEventListener("ended", () => this._setPlaying(false));
    this.audio.addEventListener("pause", () => this._setPlaying(false));
    this.audio.addEventListener("timeupdate", () => {
      this.playProgress = this.audio.duration ? this.audio.currentTime / this.audio.duration : 0;
      this.onChange(this);
    });
  }

  get hasClip() {
    return Boolean(this.clip);
  }
  get accepted() {
    return this.phase === "accepted";
  }
  get busy() {
    return this.starting || ["recording", "processing", "checking"].includes(this.phase);
  }
  get issuesText() {
    return (this.quality?.issues || []).map(issueText);
  }

  _emit() {
    this.onChange(this);
  }
  _setPlaying(v) {
    this.playing = v;
    if (!v) this.playProgress = 0;
    this._emit();
  }

  async start() {
    if (this.phase === "recording" || this.phase === "processing" || this.starting) return;
    if (!canRecord()) {
      this.phase = "error";
      this.error = "Browser ini tidak mendukung perekaman. Gunakan Unggah audio.";
      return this._emit();
    }
    this.reset({ silent: true });
    const id = this.clipId;
    this.starting = true;
    this._emit();
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (err) {
      if (this.clipId !== id) return;
      this.starting = false;
      this.phase = "error";
      this.error = micErrorText(err);
      return this._emit();
    }
    if (this.clipId !== id) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    this.starting = false;
    const mime = pickMime();
    const capture = { stream, listeners: new AbortController(), chunks: [] };
    this.capture = capture;
    try {
      try {
        capture.recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      } catch {
        capture.recorder = new MediaRecorder(stream);
      }
      const recorder = capture.recorder;
      const { signal } = capture.listeners;
      recorder.addEventListener("dataavailable", (event) => {
        if (event.data?.size) capture.chunks.push(event.data);
      }, { signal });
      recorder.addEventListener("stop", () => this.finishRecording(capture), { once: true, signal });
      recorder.addEventListener("error", () => this.failRecording(capture), { once: true, signal });
      recorder.start(250);
    } catch {
      this.failRecording(capture);
      return;
    }
    capture.startedAt = performance.now();
    this.phase = "recording";
    capture.deadline = setTimeout(() => {
      if (this.capture === capture) this.stop();
    }, MAX_CLIP_MS);
    capture.timer = setInterval(() => {
      if (this.capture !== capture || this.phase !== "recording") return;
      this.elapsedMs = performance.now() - capture.startedAt;
      this.onProgress(this);
    }, 200);
    this.monitorRecording(capture);
    this._emit();
  }

  monitorRecording(capture) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return;
    try {
      capture.context = new Ctx();
      const analyser = capture.context.createAnalyser();
      analyser.fftSize = 1024;
      capture.context.createMediaStreamSource(capture.stream).connect(analyser);
      const buf = new Float32Array(analyser.fftSize);
      let last = 0;
      const tick = (t) => {
        if (this.capture !== capture || this.phase !== "recording") return;
        if (t - last > 60) {
          last = t;
          analyser.getFloatTimeDomainData(buf);
          let sum = 0;
          for (const v of buf) sum += v * v;
          this.liveLevels.push(Math.min(1, Math.sqrt(sum / buf.length) * 4));
          this.onProgress(this);
        }
        capture.raf = requestAnimationFrame(tick);
      };
      capture.raf = requestAnimationFrame(tick);
    } catch {
      // A failed waveform preview must not interrupt audio capture.
      capture.context?.close().catch(() => {});
      capture.context = null;
    }
  }

  stop() {
    const capture = this.capture;
    if (!capture || this.phase !== "recording") return;
    this.phase = "processing";
    this.elapsedMs = performance.now() - capture.startedAt;
    this.stopProgress(capture);
    try {
      // An inactive recorder may already have its final events queued.
      if (capture.recorder.state !== "inactive") capture.recorder.stop();
    } catch {
      this.failRecording(capture);
      return;
    }
    this._emit();
  }

  finishRecording(capture) {
    if (this.capture !== capture) return;
    const fallbackMs = this.phase === "recording" ? performance.now() - capture.startedAt : this.elapsedMs;
    this.releaseRecording(capture);
    // MediaRecorder dispatches the final dataavailable before stop.
    const type = capture.recorder.mimeType || capture.chunks[0]?.type || "audio/webm";
    const file = new File(capture.chunks, `${this.name}-${Date.now()}.${extensionFor(type)}`, { type });
    this.setClip(file, { fallbackLevels: this.liveLevels, fallbackMs });
  }

  stopProgress(capture) {
    clearTimeout(capture.deadline);
    clearInterval(capture.timer);
    cancelAnimationFrame(capture.raf);
  }

  releaseRecording(capture) {
    this.capture = null;
    capture.listeners.abort();
    this.stopProgress(capture);
    capture.stream.getTracks().forEach((track) => track.stop());
    capture.context?.close().catch(() => {});
  }

  failRecording(capture) {
    if (this.capture !== capture) return;
    this.releaseRecording(capture);
    this.phase = "error";
    this.error = "Rekaman tidak dapat diselesaikan. Coba rekam ulang.";
    this._emit();
  }

  discardRecording() {
    const capture = this.capture;
    if (!capture) return;
    capture.listeners.abort();
    try {
      if (capture.recorder && capture.recorder.state !== "inactive") capture.recorder.stop();
    } catch {
      // Releasing the microphone below also ends an abandoned capture.
    } finally {
      this.releaseRecording(capture);
    }
  }

  /** Klip dari rekaman atau file unggahan. */
  async setClip(file, { fallbackLevels = [], fallbackMs = 0 } = {}) {
    this.discardRecording();
    const id = ++clipCounter;
    this.clipId = id;
    this.starting = false;
    this.audio.pause();
    if (this.url) URL.revokeObjectURL(this.url);
    this.clip = null;
    this.url = null;
    this.quality = null;
    this.error = "";
    if (!file || !file.size) {
      this.phase = "error";
      this.error = "Rekaman kosong. Coba rekam ulang.";
      return this._emit();
    }
    if (file.size > MAX_CLIP_BYTES) {
      this.phase = "error";
      this.error = "Ukuran file melebihi 20 MB.";
      return this._emit();
    }
    this.clip = file;
    this.url = URL.createObjectURL(file);
    this.audio.src = this.url;
    this.peaks = resample(fallbackLevels);
    this.durationMs = Math.round(fallbackMs);
    this.phase = "processing";
    this._emit();

    const decoded = await decodePeaks(file);
    if (this.clipId !== id) return;
    if (decoded) {
      this.peaks = decoded.peaks;
      this.durationMs = decoded.durationMs || this.durationMs;
    }
    await this.checkQuality();
  }

  /** POST /audio/quality. Respons untuk klip lama diabaikan. */
  async checkQuality() {
    if (!this.clip) return;
    const id = this.clipId;
    this.phase = "checking";
    this.error = "";
    this._emit();
    const form = new FormData();
    form.set("audio", this.clip, this.clip.name);
    try {
      const q = await request("/audio/quality", { method: "POST", form });
      if (this.clipId !== id) return;
      this.quality = q;
      if (q.duration_ms) this.durationMs = q.duration_ms;
      this.phase = q.accepted ? "accepted" : "rejected";
    } catch (err) {
      if (this.clipId !== id) return;
      this.phase = "error";
      this.error = errorMessage(err);
      this.errorRetryable = Boolean(err.retryable);
    }
    this._emit();
  }

  togglePlay() {
    if (!this.url) return;
    if (this.playing) {
      this.audio.pause();
    } else {
      const id = this.clipId;
      this.audio.currentTime = 0;
      this.audio.play().then(() => {
        if (this.clipId === id) this._setPlaying(true);
      }).catch(() => {});
    }
  }

  reset({ silent = false } = {}) {
    this.discardRecording();
    this.starting = false;
    this.audio.pause();
    if (this.url) URL.revokeObjectURL(this.url);
    this.clip = null;
    this.url = null;
    this.clipId = ++clipCounter;
    this.peaks = [];
    this.liveLevels = [];
    this.durationMs = 0;
    this.elapsedMs = 0;
    this.quality = null;
    this.error = "";
    this.phase = "empty";
    if (!silent) this._emit();
  }
}

/** Gambar gelombang batang di <canvas>. progress 0–1 mewarnai bagian yang sudah diputar. */
export function drawWave(canvas, levels, { live = false, progress = null, color = "#0E9F8E", rest = "#CBD3DF", bar = 4, gap = 4, minH = 4 } = {}) {
  if (!canvas) return;
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth || 300;
  const h = canvas.clientHeight || 60;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const count = Math.max(1, Math.floor((w + gap) / (bar + gap)));
  const liveData = live && levels.length > count ? levels.slice(-count) : levels;
  for (let i = 0; i < count; i++) {
    let v = 0;
    let filled = false;
    if (live) {
      // Rekaman berjalan: batang terisi dari kiri, bergeser bila sudah penuh.
      if (i < liveData.length) {
        v = liveData[i];
        filled = true;
      }
    } else if (levels.length) {
      // Klip jadi: regangkan puncak ke seluruh lebar.
      v = levels[Math.min(levels.length - 1, Math.floor((i / count) * levels.length))] ?? 0;
      filled = progress == null || i / count <= progress;
    }
    const bh = Math.max(minH, v * h);
    const x = i * (bar + gap);
    const y = (h - bh) / 2;
    ctx.fillStyle = filled ? color : rest;
    const r = Math.min(bar / 2, bh / 2);
    ctx.beginPath();
    ctx.roundRect ? ctx.roundRect(x, y, bar, bh, r) : ctx.rect(x, y, bar, bh);
    ctx.fill();
  }
}

export function formatClock(ms) {
  const s = Math.max(0, Math.floor((ms || 0) / 1000));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}
