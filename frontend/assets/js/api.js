// Klien HTTP untuk API VoiceAttend (docs/api-contract.md).
// - Sukses JSON: {"data": ...}  → fungsi request() mengembalikan isi "data".
// - Galat: {"error": {"error_code", "message", "details"}} → dilempar sebagai ApiError.
// - Respons tanpa envelope (CORS, proxy, jaringan) juga dilempar sebagai ApiError.

import { API_BASE } from "./config.js";

export class ApiError extends Error {
  constructor({ status, code, message, details = {}, retryAfter = null }) {
    super(message || code);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details || {};
    this.retryAfter = retryAfter;
  }

  /** Galat sementara: hasil belum pasti, ulangi dengan Idempotency-Key yang sama. */
  get retryable() {
    return (
      this.status === 0 ||
      this.status === 502 ||
      this.status === 503 ||
      this.status === 504 ||
      this.code === "REQUEST_IN_PROGRESS"
    );
  }
}

function timeoutError() {
  return new ApiError({ status: 0, code: "REQUEST_TIMEOUT", message: "Waktu tunggu habis. Hasil permintaan belum terkonfirmasi." });
}

function parseRetryAfter(value) {
  if (!value) return null;
  const seconds = Number(value);
  if (Number.isFinite(seconds)) return Math.max(0, seconds);
  const date = Date.parse(value);
  return Number.isNaN(date) ? null : Math.max(0, (date - Date.now()) / 1000);
}

/**
 * @param {string} path  path relatif terhadap /api/v1, mis. "/students?q=budi"
 * @param {object} opts
 *   method, json (objek → body JSON), form (FormData), admin (kirim cookie),
 *   key (Idempotency-Key), signal (AbortSignal), raw (kembalikan Response bila 2xx)
 */
export async function request(path, { method = "GET", json, form, admin = false, key, signal, raw = false } = {}) {
  const headers = {};
  let body;
  if (json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(json);
  } else if (form) {
    body = form; // browser menetapkan Content-Type + boundary sendiri
  }
  if (key) headers["Idempotency-Key"] = key;

  let res;
  try {
    res = await fetch(API_BASE + path, {
      method,
      headers,
      body,
      signal,
      credentials: admin ? "include" : "same-origin",
      cache: "no-store",
    });
  } catch (err) {
    if (err?.name === "TimeoutError" || signal?.reason?.name === "TimeoutError") throw timeoutError();
    if (err?.name === "AbortError") throw err;
    throw new ApiError({
      status: 0,
      code: "NETWORK_ERROR",
      message: "Tidak dapat menghubungi server. Periksa koneksi atau pastikan backend berjalan.",
    });
  }

  if (res.ok && raw) return res;
  if (res.status === 204) return null;

  let payload = null;
  try {
    payload = await res.json();
  } catch (err) {
    if (signal?.reason?.name === "TimeoutError" || err?.name === "TimeoutError") throw timeoutError();
    if (err?.name === "AbortError") throw err;
    if (res.ok) {
      throw new ApiError({ status: 0, code: "INVALID_RESPONSE", message: "Respons server belum dapat dibaca." });
    }
    payload = null;
  }

  if (res.ok) return payload && typeof payload === "object" && "data" in payload ? payload.data : payload;

  const e = payload?.error;
  throw new ApiError({
    status: res.status,
    code: e?.error_code || `HTTP_${res.status}`,
    message: e?.message || res.statusText,
    details: e?.details || {},
    retryAfter: parseRetryAfter(res.headers.get("Retry-After")),
  });
}

/** UUID v4; crypto.randomUUID hanya ada di konteks aman (HTTPS / loopback). */
export function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

/**
 * Menyimpan Idempotency-Key per aksi. Key yang sama dipakai selama payload sama
 * (retry); payload berbeda (field diubah / klip baru) otomatis mendapat key baru.
 */
export class IdempotentAction {
  constructor() {
    this.key = null;
    this.signature = null;
  }
  keyFor(signature) {
    if (!this.key || this.signature !== signature) {
      this.key = uuid();
      this.signature = signature;
    }
    return this.key;
  }
  reset() {
    this.key = null;
    this.signature = null;
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Ulangi fn() untuk galat sementara, menghormati Retry-After. */
export async function withRetry(fn, { attempts = 3, onWait } = {}) {
  for (let i = 0; ; i++) {
    try {
      return await fn();
    } catch (err) {
      if (!(err instanceof ApiError) || !err.retryable || i >= attempts - 1) throw err;
      const waitMs = Math.min(10_000, ((err.retryAfter ?? 2 * (i + 1)) || 1) * 1000);
      onWait?.(waitMs, i + 1);
      await sleep(waitMs);
    }
  }
}

const MESSAGES = {
  NETWORK_ERROR: "Tidak dapat menghubungi server. Periksa koneksi atau pastikan backend berjalan.",
  VALIDATION_ERROR: "Ada isian yang belum valid.",
  INVALID_REQUEST: "Permintaan tidak valid.",
  NIM_ALREADY_EXISTS: "NIM ini sudah terdaftar.",
  CONSENT_REQUIRED: "Persetujuan wajib diberikan sebelum menyimpan.",
  CONSENT_VERSION_MISMATCH: "Naskah persetujuan sudah diperbarui. Muat ulang halaman lalu setujui kembali.",
  AUDIO_QUALITY_FAILED: "Ada rekaman yang belum lolos pemeriksaan kualitas.",
  AUDIO_SPEECH_MISMATCH: "Ucapan belum sesuai teks panduan.",
  AUDIO_UNREADABLE: "Audio tidak dapat dibaca. Coba rekam ulang atau unggah file lain.",
  AUDIO_TOO_LARGE: "Ukuran audio melebihi 20 MB.",
  AUDIO_FORMAT_UNSUPPORTED: "Format audio tidak didukung. Gunakan WAV, WebM, OGG, MP3, M4A, AAC, atau FLAC.",
  UNSUPPORTED_CONTENT_TYPE: "Jenis data yang dikirim tidak didukung.",
  SESSION_NOT_FOUND: "Sesi tidak ditemukan.",
  STUDENT_NOT_FOUND: "Mahasiswa tidak ditemukan atau belum terdaftar.",
  CHALLENGE_NOT_FOUND: "Kode ini tidak berlaku untuk pilihan tersebut.",
  CHALLENGE_EXPIRED: "Waktu kirim untuk kode ini sudah habis.",
  CHALLENGE_SUPERSEDED: "Kode ini sudah diganti.",
  CHALLENGE_ALREADY_CLAIMED: "Kode ini sudah dipakai pada percobaan lain.",
  PARTICIPANT_NOT_FOUND: "Mahasiswa bukan peserta sesi ini.",
  SESSION_NOT_ACTIVE: "Sesi ini sudah tidak dibuka. Pilih sesi lain.",
  SESSION_NOT_STARTED: "Sesi belum dimulai.",
  SESSION_ALREADY_EXISTS: "Sesi dengan nomor pertemuan ini sudah ada pada tanggal tersebut.",
  INVALID_ADMIN_CODE: "Kode admin salah.",
  ADMIN_ACCESS_REQUIRED: "Akses dosen berakhir. Masukkan kode admin kembali.",
  ORIGIN_FORBIDDEN: "Origin frontend belum diizinkan backend. Tambahkan alamat ini ke FRONTEND_ORIGINS.",
  TOO_MANY_ATTEMPTS: "Terlalu banyak percobaan.",
  REQUEST_IN_PROGRESS: "Permintaan sebelumnya masih diproses.",
  IDEMPOTENCY_KEY_REUSED: "Permintaan bentrok dengan permintaan sebelumnya. Coba kirim ulang.",
  IDEMPOTENCY_KEY_EXPIRED: "Permintaan lama sudah kedaluwarsa. Muat ulang data lalu coba lagi.",
  SERVICE_UNAVAILABLE: "Layanan sedang tidak tersedia. Coba lagi sebentar.",
  ENROLLMENT_UNAVAILABLE: "Pendaftaran belum dapat diproses. Data Anda masih tersimpan di halaman ini, coba lagi.",
  VERIFICATION_UNAVAILABLE: "Verifikasi belum terkonfirmasi. Coba kirim ulang rekaman yang sama.",
  STT_BUSY: "Pemeriksaan ucapan sedang sibuk.",
  STT_UNAVAILABLE: "Pemeriksaan ucapan belum tersedia.",
  REALTIME_UNAVAILABLE: "Pembaruan langsung belum tersedia.",
  INTERNAL_ERROR: "Terjadi kesalahan di server.",
};

export function errorMessage(err) {
  if (!(err instanceof ApiError)) return "Terjadi kesalahan tak terduga.";
  let msg = MESSAGES[err.code] || err.message || "Terjadi kesalahan.";
  if (err.code === "TOO_MANY_ATTEMPTS" && err.retryAfter) {
    msg += ` Coba lagi dalam ${Math.ceil(err.retryAfter)} detik.`;
  }
  return msg;
}

export const QUALITY_ISSUES = {
  DURATION_OUT_OF_RANGE: "Durasi harus 2–30 detik",
  VOLUME_TOO_LOW: "Suara terlalu pelan",
  CLIPPING: "Suara terlalu keras (pecah)",
  SPEECH_TOO_SHORT: "Ucapan terlalu singkat",
  DYNAMIC_RANGE_LOW: "Suara kurang jelas / terlalu datar",
  AUDIO_UNREADABLE: "Audio tidak dapat dibaca",
  AUDIO_FORMAT_UNSUPPORTED: "Format audio tidak didukung",
};

const SPEECH_ISSUES = {
  SPEECH_EMPTY: "Ucapan tidak terbaca",
  SPEECH_TEXT_MISMATCH: "Ucapan belum sesuai teks panduan",
  SPEECH_NUMBERS_MISMATCH: "Baca angka satu sampai sepuluh secara berurutan",
};

export function issueText(code) {
  return QUALITY_ISSUES[code] || SPEECH_ISSUES[code] || code;
}
