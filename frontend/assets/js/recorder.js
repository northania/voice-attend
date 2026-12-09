// Perekam satu klip suara: rekam lewat mikrofon (MediaRecorder) atau unggah file,
// lalu cek kualitas ke POST /audio/quality. Dipakai oleh Daftar suara (3 slot)
// dan Rekam suara (1 klip).
//
// State (phase):
//   empty      belum ada klip
//   recording  sedang merekam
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
  const ctx = new Ctx();
  try {
    const buf = await ctx.decodeAudioData(await file.arrayBuffer());
    const data = buf.getChannelData(0);
    const size = Math.max(1, Math.floor(data.length / PEAK_COUNT));
    const peaks = [];
    let max = 0;
    for (let i = 0; i < PEAK_COUNT; i++) {
      let p = 0;
      for (let j = i * size; j < Math.min(data.length, (i + 1) * size); j++) p = Math.max(p, Math.abs(data[j]));
      peaks.push(p);
      max = Math.max(max, p);
    }
    return { peaks: peaks.map((p) => (max ? p / max : 0)), durationMs: Math.round(buf.duration * 1000) };
  } catch {
    return null;
  } finally {
    ctx.close?.();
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
   */
  constructor({ name = "rekaman", onChange = () => {} } = {}) {
    this.name = name;
    this.onChange = onChange;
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
    return this.phase === "recording" || this.phase === "checking";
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
    if (this.phase === "recording" || this.starting) return;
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
    let mr;
    try {
      mr = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    } catch {
      mr = new MediaRecorder(stream);
    }
    const chunks = [];
    this.mr = mr;
    this.stream = stream;
    this.liveLevels = [];
    this.elapsedMs = 0;
    this.phase = "recording";
    this.error = "";

    // Level suara langsung untuk animasi gelombang.
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (Ctx) {
      this.ctx = new Ctx();
      const analyser = this.ctx.createAnalyser();
      analyser.fftSize = 1024;
      this.ctx.createMediaStreamSource(stream).connect(analyser);
      const buf = new Float32Array(analyser.fftSize);
      let last = 0;
      const tick = (t) => {
        if (this.phase !== "recording") return;
        if (t - last > 60) {
          last = t;
          analyser.getFloatTimeDomainData(buf);
          let sum = 0;
          for (const v of buf) sum += v * v;
          this.liveLevels.push(Math.min(1, Math.sqrt(sum / buf.length) * 4));
          this._emit();
        }
        this.raf = requestAnimationFrame(tick);
      };
      this.raf = requestAnimationFrame(tick);
    }

    const startedAt = performance.now();
    this.timer = setInterval(() => {
      this.elapsedMs = performance.now() - startedAt;
      if (this.elapsedMs >= MAX_CLIP_MS) this.stop();
      this._emit();
    }, 200);

    mr.addEventListener("dataavailable", (e) => e.data?.size && chunks.push(e.data));
    mr.addEventListener("stop", () => {
      if (this.mr !== mr) return;
      this.releaseRecording();
      const type = mr.mimeType || mime || "audio/webm";
      const blob = new Blob(chunks, { type });
      const file = new File([blob], `${this.name}-${Date.now()}.${extensionFor(type)}`, { type });
      this.setClip(file, { fallbackLevels: this.liveLevels, fallbackMs: this.elapsedMs });
    });
    mr.start(250);
    this._emit();
  }

  stop() {
    if (this.mr && this.mr.state !== "inactive") this.mr.stop();
  }

  releaseRecording() {
    clearInterval(this.timer);
    cancelAnimationFrame(this.raf);
    this.stream?.getTracks().forEach((track) => track.stop());
    this.ctx?.close?.();
    this.ctx = null;
    this.mr = null;
    this.stream = null;
  }

  /** Klip dari rekaman atau file unggahan. */
  async setClip(file, { fallbackLevels = [], fallbackMs = 0 } = {}) {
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
    this.phase = "checking";
    this._emit();

    const decoded = await decodePeaks(file);
    if (this.clipId !== id) return;
    if (decoded) {
      this.peaks = decoded.peaks;
      this.durationMs = decoded.durationMs || this.durationMs;
    }
    this._emit();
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
      this.audio.currentTime = 0;
      this.audio.play().then(() => this._setPlaying(true)).catch(() => {});
    }
  }

  reset({ silent = false } = {}) {
    this.stop();
    this.releaseRecording();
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
  for (let i = 0; i < count; i++) {
    let v = 0;
    let filled = false;
    if (live) {
      // Rekaman berjalan: batang terisi dari kiri, bergeser bila sudah penuh.
      const data = levels.length > count ? levels.slice(-count) : levels;
      if (i < data.length) {
        v = data[i];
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
