# Handoff backend VoiceAttend

Panduan ini merangkum urutan integrasi. [Kontrak API](api-contract.md) adalah acuan untuk request, respons, dan galat. Lihat [integrasi frontend](frontend-integration.md) dan [alur halaman](page-flows.md) untuk state UI. Semua path singkat di bawah memakai prefix `/api/v1`. Base URL loopback hanya berlaku di perangkat tempat backend berjalan.

## Jalankan di Windows CMD

Dari root checkout, gunakan Python 3.12. Jalankan perintah pembuatan venv hanya jika `.venv` belum ada. Gunakan `backend\.env` lokal dan konfigurasi Supabase yang sudah tersedia, tanpa menimpa file yang telah diisi.

```bat
if not exist .venv\Scripts\python.exe py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
ffmpeg -version
.venv\Scripts\python.exe backend\run_local.py
```

Jika baru menyiapkan pengaturan backend, ikuti [panduan setup lokal](local-setup.md) dan gunakan `backend\.env.example` sebagai templat privat. Konfigurasi database dan Storage dijelaskan di [panduan setup Supabase](supabase-setup.md). Untuk enrollment dan verifikasi, siapkan Torch/Torchaudio, SpeechBrain, cache model, dan `MODEL_DEVICE` sesuai [panduan model](audio-model-testing.md). Pertahankan instalasi Torch CPU/CUDA yang dipilih. Setelah mengubah PATH FFmpeg atau pengaturan, mulai terminal/backend baru. `run_local.py` memilih SelectorEventLoop di Windows.

```bat
curl.exe -i http://127.0.0.1:8000/api/v1/health/live
curl.exe -i http://127.0.0.1:8000/api/v1/health
```

Liveness memeriksa respons proses. Readiness melaporkan `database`, `storage`, `model` (ECAPA), dan `stt` di `data.details` atau `error.details`. Untuk demo verifikasi konfirmasi keempatnya `ready` setelah mengikuti [setup spoken challenge](spoken-challenge-migration.md). Uji satu klip melalui endpoint kualitas untuk memeriksa jalur FFmpeg.

### Cutover lokal spoken challenge

1. Tutup frontend lama. Hentikan backend lama setelah operasi yang sedang diproses selesai. Pastikan tidak ada worker lama yang masih menerima submit absensi.
2. Pada proyek demo yang sudah terpasang, terapkan hanya migration `20261209000100_spoken_challenge.sql` dan jalankan query verifikasi baca-saja dari [panduan migration](spoken-challenge-migration.md). Data dan migration awal tetap dipakai.
3. Siapkan dependency Whisper, verifikasi cache bobot `small.pt`, dan atur `STT_DEVICE`, `STT_CACHE_DIR`, dan `SPOKEN_CHALLENGE_KEY` di sisi backend. Gunakan [panduan konfigurasi](spoken-challenge-migration.md#persiapan-windows-cmd). Isi `FRONTEND_ORIGINS=http://127.0.0.1:5173` untuk contoh satu laptop ini.
4. Mulai backend baru dengan `.venv\Scripts\python.exe backend\run_local.py`. Tunggu `database`, `storage`, `model`, dan `stt` berstatus `ready`.
5. Di CMD lain dari root repo, jalankan `.venv\Scripts\python.exe -m http.server 5173 --bind 127.0.0.1 --directory frontend`. Buka kembali frontend dari `http://127.0.0.1:5173` dan muat ulang tab lama bila perlu. `127.0.0.1` harus konsisten di kedua origin.
6. Jalankan [uji browser di laptop](verification-testing.md#uji-frontend-di-laptop). Pilih sesi dan profil demo karena percobaan dan kehadiran yang berhasil akan tercatat.

UI sebelum challenge mendapat 422 pada submit karena `challenge_id` sekarang wajib. Jika runtime demo belum siap, jeda penerimaan absensi otomatis sampai backend challenge pulih.

## Origin, cookie, dan CORS

| Topologi | Pengaturan |
| --- | --- |
| Origin sama | Gunakan base URL relatif `/api/v1`, misalnya lewat dev proxy atau proxy HTTPS. `FRONTEND_ORIGINS` dapat kosong jika origin yang dilihat backend sama dengan origin browser. Jika dev proxy mengganti Host/skema upstream, pastikan origin yang dilihat backend benar atau masukkan origin browser ke daftar. |
| Dua origin lokal satu site | Jalankan frontend dan backend pada laptop yang sama seperti contoh di bawah. |
| HTTPS | Satu origin HTTPS adalah pilihan paling sederhana. Dua origin HTTPS dalam satu site dapat memakai daftar CORS eksplisit dan kredensial. Pastikan backend melihat skema HTTPS di balik proxy tepercaya. Cookie `SameSite=Strict` tidak mendukung alur admin lintas site. |

`FRONTEND_ORIGINS` menerima daftar dipisahkan koma, tanpa wildcard, path, atau garis miring penutup. Untuk origin yang diizinkan, CORS mengizinkan kredensial, metode GET/POST/DELETE serta header `Content-Type` dan `Idempotency-Key`. JavaScript dapat membaca `Retry-After` dan `Content-Disposition`. Browser mengirim `Origin` sendiri. Mutasi admin, termasuk buka dan kunci panel, membutuhkan origin yang valid. HTTP untuk mutasi admin dibatasi pada host API loopback.

### Contoh development satu laptop

Buka frontend di `http://127.0.0.1:5173` dan jalankan backend di `http://127.0.0.1:8000`. Port 5173 hanya contoh dan dapat diganti sesuai dev server kelompok, apa pun tooling yang dipakai. Gunakan hostname `127.0.0.1` di kedua sisi. `localhost` dan `127.0.0.1` adalah host berbeda.

Isi satu baris berikut di `backend\.env`, lalu restart backend.

```dotenv
FRONTEND_ORIGINS=http://127.0.0.1:5173
```

Gunakan kode dari input dosen untuk membuka panel, lalu sambungkan stream jika login berhasil. Gunakan kredensial browser juga untuk pemeriksaan akses, mutasi, unduh CSV, dan logout admin. Gabungkan refetch dan tangani reconnect sesuai [contoh lengkap](frontend-integration.md#realtime).

```javascript
const apiBase = "http://127.0.0.1:8000/api/v1";
async function openPanel(codeFromInput) {
  return fetch(apiBase + "/admin/access", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: codeFromInput }),
  });
}
function connectAdminEvents(refetch, clearPanel) {
  const stream = new EventSource(apiBase + "/admin/events", { withCredentials: true });
  stream.addEventListener("sync", refetch);
  stream.addEventListener("admin.locked", () => {
    stream.close();
    clearPanel();
  });
  return () => stream.close();
}
function connectPublicEvents(refetch) {
  const stream = new EventSource(apiBase + "/events");
  for (const type of ["sync", "students.changed", "sessions.changed"]) {
    stream.addEventListener(type, refetch);
  }
  return () => stream.close();
}
```

Cookie `va_admin` bersifat host-only, `HttpOnly`, `SameSite=Strict`, ber-path `/api/v1/admin`, dan `Secure` ketika API melihat HTTPS. HTTP loopback tidak memakai atribut `Secure`. Sesi berlangsung hingga 8 jam tanpa perpanjangan dari GET atau pemakaian ulang cookie. Dosen mengetik kode di UI. Kirim kode melalui POST akses, lalu kosongkan input. Source code dan konfigurasi publik frontend tidak memerlukan `ADMIN_CODE`, `DATABASE_URL`, atau `SUPABASE_STORAGE_KEY`. Ketiganya tetap di backend. Browser cukup mengetahui base URL API. Enrollment dan verifikasi bersifat publik, tanpa login mahasiswa atau kredensial Supabase.

## Halaman dan endpoint

Urutan integrasi yang disarankan.

1. Tetapkan origin dan base URL, lalu cek health. Hubungkan pemilih mahasiswa/sesi dan baca detail.
2. Sambungkan recorder atau unggah file, cek kualitas, lalu integrasikan enrollment dan verifikasi. Untuk verifikasi, minta challenge sebelum rekam dan simpan challenge, key, dan Blob untuk retry. Ikuti [cutover tahap backend](spoken-challenge-design.md#rencana-frontend-dan-rollout).
3. Uji cookie akses dosen sebelum menghubungkan pembuatan/penutupan sesi, rekap, koreksi, dan CSV.
4. Hubungkan SSE setelah snapshot GET berfungsi. Gunakan `sync` dan event invalidasi untuk refetch, lalu jalankan checklist browser.

| Halaman | Endpoint dan hasil |
| --- | --- |
| 01 Beranda | Opsional `GET /health` atau `GET /health/live`. Deep Learning dan R.501 adalah teks tetap. |
| 02a Daftar suara | `GET /enrollments/prompts`, `POST /audio/quality` per slot K01–K03, lalu `POST /enrollments`. Tampilkan kualitas dan alasan kegagalan ucapan per slot. Setelah 503, retry payload dan key yang sama. Konfirmasi profil hanya setelah 201. |
| 02b Mulai absensi | `GET /students?q=…&limit=50&offset=0`, `GET /sessions?status=active`, `GET /sessions/{session_id}` (masing-masing 200) dan `GET /events`. Simpan UUID dari hasil pilihan. Pertahankan pilihan yang masih valid setelah refetch. |
| 03 Rekam suara | Baca detail sesi, panggil `POST /sessions/{session_id}/spoken-challenges` (201), tampilkan enam digit dan countdown, rekam, cek `POST /audio/quality` bila perlu, lalu `POST /sessions/{session_id}/verifications` (200 setelah hasil difinalisasi). |
| 04 Hasil verifikasi | Gunakan respons submit di memori bersama identitas dan sesi yang sudah dipilih. Aksi peserta berikutnya menghapus pilihan, Blob dan hasil sebelumnya. |
| 05 Akses dosen | `GET /admin/access` memeriksa sesi. `POST /admin/access` mengirim JSON `{"code":"<input dosen>"}` (200 dan cookie). |
| 06 Panel dosen | Pilih sesi via GET publik. `GET /admin/sessions/{session_id}/report` dan `GET /admin/sessions/{session_id}/report/{student_id}` (200). Koreksi via POST pada path detail + `/corrections` (201). Tutup sesi via POST `/admin/sessions/{session_id}/close` (200). CSV via GET `/admin/sessions/{session_id}/report.csv` (200). SSE admin via `GET /admin/events`. Kunci panel via `DELETE /admin/access` (204 tanpa body). |
| 07 Buat sesi | `POST /admin/sessions` (201). Kirim nomor pertemuan, tanggal WIB, jam mulai dan selesai. |

Daftar memakai `items` dan `next_offset` (null pada halaman terakhir). Pencarian `q` berlaku pada mahasiswa dan rekap, dengan maksimal 60 karakter. Daftar sesi memakai filter `scheduled`, `active`, atau `closed`. Rekap tidak memiliki filter status atau total ringkasan. Detail baris membawa `row`, `attempts`, dan `corrections` dengan maksimal 20 entri pada tiap riwayat. Rekap terjadwal kosong; peserta tanpa catatan pada sesi yang sudah dimulai tampil sebagai `BELUM_HADIR`, dengan waktu dan sumber null.

## Upload, consent, dan hasil

| Endpoint multipart | Field |
| --- | --- |
| `POST /audio/quality` | File `audio`. |
| `POST /enrollments` | Teks `name` (1–60 karakter setelah trim), `nim` (string 10 digit ASCII), `consent_accepted` (literal `true`), `consent_version` (`demo-v1`), serta file `audio_1`, `audio_2`, `audio_3` untuk K01, K02, K03. |
| `POST /sessions/{session_id}/spoken-challenges` | JSON `student_id` UUID dari daftar, dengan key penerbitan. Respons berisi `challenge_id`, `code` sebagai string, `expires_at`, dan `server_now`. |
| `POST /sessions/{session_id}/verifications` | Teks `student_id` berupa UUID dari daftar, `challenge_id` UUID dari respons penerbitan, serta file `audio`. Gunakan key submit sendiri. |

Kirim semua field tepat satu kali. Gunakan `FormData` dengan nama file pada tiap Blob. Browser menetapkan `Content-Type` dan boundary sendiri. Batas 20.000.000 byte per file, 21.000.000 byte total untuk satu klip dan 61.000.000 byte total untuk tiga klip, termasuk overhead. Klip harus lolos kualitas berdurasi 2–30 detik. Server memeriksa ulang saat submit. Pemeriksaan kualitas juga menilai volume, clipping, estimasi ucapan dan rentang energi. Prompt ucapan berfungsi sebagai panduan pengguna.

Tampilkan naskah aktif sebelum persetujuan berikut.

> Saya setuju profil suara saya digunakan untuk verifikasi kehadiran pada demo VoiceAttend. Saya setuju tiga rekaman suara saya disimpan di penyimpanan privat selama proyek demo untuk eksperimen model.

Jika `CONSENT_VERSION_MISMATCH`, pakai `error.details.consent_version` untuk mendeteksi versi terbaru. Sinkronkan naskah frontend dengan kontrak backend, tampilkan naskah, dan minta persetujuan lagi. Backend tidak menyediakan endpoint pengambilan naskah.

Akses mikrofon lewat HTTPS atau origin loopback tepercaya. Tangani izin ditolak, perangkat tidak tersedia, dan browser tanpa MediaRecorder. Periksa `MediaRecorder.isTypeSupported` untuk kandidat seperti `audio/webm;codecs=opus`, `audio/ogg;codecs=opus`, atau `audio/mp4`. Gunakan tipe aktual hasil perekam dan beri ekstensi yang sesuai. FFmpeg menerima kontainer WAV, Matroska/WebM, Ogg, MP3, MOV/MP4/M4A/3GP, AAC dan FLAC bila isi dapat didekode. MIME atau ekstensi saja tidak menentukan keberhasilan. Coba Blob aktual lewat endpoint kualitas, dan sediakan unggah file sebagai alternatif. WAV PCM16 mono 16 kHz berhasil pada uji manual terdahulu. Kombinasi browser, kontainer dan codec MediaRecorder masih perlu diuji.

Bedakan empat hasil pada verifikasi.

| Field | Arti untuk UI |
| --- | --- |
| `quality.accepted` | Lolos kualitas audio. Jika false, tampilkan `issues`, izinkan rekam ulang, dan `model_result` null. |
| `code_check` | `not_run`, `matched`, `mismatch`, atau `unreadable`. Speaker hanya dijalankan bila kode cocok. |
| `model_result` | `HADIR`, `ULANGI`, `TOLAK`, atau null. Skor, margin, dan embedding tidak ada pada respons publik. |
| `attendance_state` | `saved` mengonfirmasi catatan baru. `already_recorded` mengonfirmasi catatan sebelumnya ada tanpa menyatakan status akhir setelah koreksi dosen. `not_recorded` tidak menambah catatan. 503 berarti keberhasilan belum terkonfirmasi. |

## Contoh sintetis

Pemeriksaan satu file via `POST /audio/quality`. `file` berasal dari input atau rekaman lokal dan memiliki nama file. Browser membuat boundary. Respons 200 tetap memakai bentuk yang sama bila kualitas gagal.

```javascript
async function checkQuality(file) {
  const form = new FormData();
  form.set("audio", file, file.name);
  return fetch(apiBase + "/audio/quality", { method: "POST", body: form });
}
```

```json
{"data":{"accepted":true,"duration_ms":3600,"issues":[]}}
```

Untuk submit enrollment, susun `FormData` seperti di bawah dan kirim dengan `Idempotency-Key`. `clip1` hingga `clip3` adalah objek File dari input atau dari hasil rekaman lokal, masing-masing dengan nama file.

```javascript
const form = new FormData();
form.set("name", "Peserta Demo");
form.set("nim", "0123456789");
form.set("consent_accepted", "true");
form.set("consent_version", "demo-v1");
for (const [index, clip] of [clip1, clip2, clip3].entries()) {
  form.set("audio_" + (index + 1), clip, clip.name);
}
const key = crypto.randomUUID();
const send = () => fetch(apiBase + "/enrollments", {
  method: "POST", headers: { "Idempotency-Key": key }, body: form,
});
```

Contoh respons 201 enrollment. `GET /students` mengembalikan objek mahasiswa yang sama di `data.items` dengan `data.next_offset`.

```json
{"data":{"student":{"id":"10000000-0000-4000-8000-000000000001","nim":"0123456789","name":"Peserta Demo"},"registered_at":"2099-04-01T00:45:00Z"}}
```

Contoh respons 200 verifikasi. Request menggunakan multipart `student_id`, `challenge_id`, dan `audio` dengan key submit yang berbeda dari aksi penerbitan.

```json
{"data":{"attempt_id":"30000000-0000-4000-8000-000000000001","quality":{"accepted":true,"duration_ms":3600,"issues":[]},"code_check":"matched","model_result":"HADIR","attendance_state":"saved","attendance_recorded_at":"2099-04-01T01:10:10Z"}}
```

Contoh JSON request untuk pembuatan sesi. Respons 201 berisi `data.session` dan `data.server_now`. Jam `08:00` WIB menjadi `2099-04-01T01:00:00Z` di `starts_at`. Gunakan JSON `{}` untuk menutup sesi.

```json
{"meeting_number":1,"session_date":"2099-04-01","start_time":"08:00","end_time":"10:00"}
```

Contoh respons 201 pembuatan sesi.

```json
{"data":{"session":{"id":"20000000-0000-4000-8000-000000000001","meeting_number":1,"session_date":"2099-04-01","starts_at":"2099-04-01T01:00:00Z","ends_at":"2099-04-01T03:00:00Z","effective_end":"2099-04-01T03:00:00Z","status":"scheduled"},"server_now":"2099-04-01T00:50:00Z"}}
```

Contoh JSON request koreksi pada baris peserta. Respons 201 berisi `data.attendance` dan `data.correction`, termasuk ID audit. Koreksi hanya untuk peserta sesi aktif atau tertutup. Koreksi dengan status yang sama tetap mencatat audit baru bila merupakan aksi baru.

```json
{"status":"TIDAK_HADIR","reason":"Koreksi data demo"}
```

## Retry, pemuatan, dan galat

Saat loading, tahan tombol submit untuk aksi yang sama dan abaikan respons lama bila pilihan berubah. Bedakan hasil kosong 200 dari kegagalan jaringan. Jika ada `next_offset`, muat halaman berikutnya sesuai pencarian aktif. Untuk error JSON, baca `error.error_code` dan `error.details` (misalnya `field` atau `slots`). Tangani juga respons tanpa envelope, seperti kegagalan CORS, proxy, atau route framework.

Contoh HTTP 422 untuk NIM yang gagal validasi.

```json
{"error":{"error_code":"VALIDATION_ERROR","message":"Input tidak valid.","details":{"field":"nim"}}}
```

Buat `Idempotency-Key` UUID per aksi enrollment, penerbitan challenge, verifikasi, buat/tutup sesi, atau koreksi. Simpan key, field, dan Blob yang sama di memori selama retry. Pada timeout, 503, atau `REQUEST_IN_PROGRESS`, pertahankan key serta payload dan gunakan `Retry-After` bila ada. Masa replay 24 jam dihitung sejak reservasi awal. Untuk rekaman baru, minta challenge baru dan pakai key submit baru. Setelah jangka retry habis, rekonsiliasi snapshot sebelum memulai aksi baru. Pemeriksaan kualitas, GET, buka dan kunci panel tidak memakai key. Retry verifikasi yang sudah melewati admission dapat selesai setelah expiry maupun sesi tutup.

| HTTP | Penanganan |
| --- | --- |
| 400 | `INVALID_REQUEST`, `IDEMPOTENCY_KEY_REQUIRED`, atau `IDEMPOTENCY_KEY_INVALID`. Periksa format request atau UUID yang dikirim. |
| 401 | `INVALID_ADMIN_CODE` pada login meminta input ulang. `ADMIN_ACCESS_REQUIRED` pada akses terlindungi menutup stream, membersihkan data admin, dan mengarahkan ke akses dosen. |
| 403 | `ORIGIN_FORBIDDEN` pada mutasi admin. Periksa skema, host, port, proxy, dan allowlist. Jika browser memblokir CORS, JavaScript mungkin hanya melihat galat jaringan. |
| 404 | `SESSION_NOT_FOUND`, `STUDENT_NOT_FOUND`, atau `PARTICIPANT_NOT_FOUND`. Refetch pilihan atau rekap yang relevan. |
| 409 | `CHALLENGE_EXPIRED`, `CHALLENGE_SUPERSEDED`, dan `CHALLENGE_ALREADY_CLAIMED` meminta tindakan baru dengan kode serta rekaman baru. `REQUEST_IN_PROGRESS` memakai retry identik. Kode lain mengikuti [kontrak](api-contract.md), termasuk `SESSION_NOT_ACTIVE`, `NIM_ALREADY_EXISTS`, dan galat idempotensi. |
| 413 / 415 | `AUDIO_TOO_LARGE`, `AUDIO_FORMAT_UNSUPPORTED`, atau `UNSUPPORTED_CONTENT_TYPE`. Periksa ukuran, jenis body, dan dekode. |
| 422 | `VALIDATION_ERROR`, `CONSENT_REQUIRED`, `AUDIO_UNREADABLE`, atau `AUDIO_QUALITY_FAILED`. Tampilkan alasan field, persetujuan, atau klip; untuk enrollment, `details.slots` memuat isu per slot saat kualitas gagal. |
| 429 | `TOO_MANY_ATTEMPTS` saat akses dosen. Hormati `Retry-After`. |
| 503 | `SERVICE_UNAVAILABLE`, `ENROLLMENT_UNAVAILABLE`, `VERIFICATION_UNAVAILABLE`, `STT_BUSY`, `STT_UNAVAILABLE` atau `REALTIME_UNAVAILABLE`. Pertahankan masukan saat pemrosesan belum terkonfirmasi. Jangan menampilkan kehadiran tersimpan. Untuk SSE, jadwalkan sambungan ulang. |

## SSE, waktu, dan unduh CSV

- Gunakan `EventSource` publik untuk `students.changed` dan `sessions.changed`. Gunakan `new EventSource(apiBase + "/admin/events", { withCredentials: true })` untuk `sessions.changed`, `report.changed` dan `admin.locked`. `report.changed` membawa `session_id` saja. Refetch rekap/detail lewat GET admin jika menyangkut sesi yang sedang dipilih.
- `sync` datang pada koneksi awal dan sekitar setiap 30 detik; lakukan refetch awal dan sesudah reconnect. Gabungkan sinyal beruntun dan jaga satu stream per konteks aktif. SSE *best effort*, tanpa replay. Ketika stream tertutup karena gangguan, sambungkan kembali dengan backoff. Cek akses admin sebelum membuka ulang stream admin yang tertutup.
- Pada **Kunci panel**, tutup stream dan buang data serta request admin lokal, lalu cabut sesi lewat DELETE. Konfirmasi pencabutan server ketika menerima 204. Pada `admin.locked` atau `401 ADMIN_ACCESS_REQUIRED`, tutup stream dan minta akses ulang. Jangan buka stream admin lama dengan cookie kedaluwarsa.
- API memakai timestamp UTC dengan `Z`, kecuali tanggal kalender `session_date` dan masukan jam jadwal yang berbasis WIB. Format timestamp UI dengan zona `Asia/Jakarta`, misalnya lewat `Intl.DateTimeFormat`. Tampilkan `session_date` sebagai tanggal kalender dari server. `effective_end` berlaku bila sesi ditutup manual. Status sesi dari server tetap menjadi acuan.
- Untuk CSV, pakai GET admin dengan kredensial, cek 200 sebelum membaca Blob, ambil nama dari `Content-Disposition` (fallback misalnya `attendance.csv`), lalu lepaskan object URL. Jika gagal, tangani galat dan jangan unduh body JSON sebagai CSV. File mencakup seluruh peserta sesi, memakai UTF-8 BOM dan kolom `nim,nama,status,waktu_wib,sumber`. `waktu_wib` sudah ber-offset WIB. Impor NIM sebagai Text agar nol awal tidak hilang.

## OpenAPI dan status uji

Gunakan [cakupan OpenAPI di kontrak](api-contract.md#cakupan-openapi) untuk membedakan metadata yang tersedia dari validator runtime. Swagger dapat memperlihatkan upload multipart, header idempotensi, CSV dan SSE. Body JSON admin, parameter query, respons galat dan autentikasi cookie masih memerlukan acuan kontrak.

| Alur backend tersedia | Uji manual yang dilaporkan pengguna |
| --- | --- |
| Kualitas dan model, enrollment tiga klip, daftar mahasiswa | Windows dan Supabase. Kualitas diterima, enrollment dan replay 201, duplikasi NIM ditolak, profil ditemukan di daftar. [Uji audio](audio-model-testing.md), [uji enrollment](enrollment-testing.md) |
| Sesi, verifikasi dan status simpan | Windows dan Supabase pada alur sebelum challenge. Buat, replay, detail dan tutup sesi; verifikasi baru tersimpan, replay identik, percobaan berikutnya sudah tercatat, dan satu suara berbeda ditolak. Backend challenge masih perlu uji Windows menyeluruh. [Uji sesi](session-testing.md), [uji verifikasi](verification-testing.md) |
| Akses dosen, rekap, detail, koreksi, CSV | Windows dan Supabase. Akses dikunci dan tidak dapat dipakai kembali; koreksi dan audit replay sesuai, serta isi ekspor sesuai koreksi. Impor kolom dan NIM nol awal di Excel belum diverifikasi manual. [Uji akses](admin-access-testing.md), [uji rekap](reports-testing.md) |
| SSE publik dan admin | Windows CMD dengan Session pooler. Pergantian jadwal, heartbeat, pemisahan rekap dalam pengamatan, penguncian stream admin, dan sync/refetch setelah menjalankan ulang klien CMD dilaporkan berhasil. [Uji realtime](realtime-testing.md) |

## Checklist integrasi browser bersama frontend

- Pilih origin nyata dev server dan topologi HTTPS demo. Uji preflight dari origin yang diizinkan dan satu yang ditolak, login, cookie terkirim saat GET/POST/DELETE, pembatasan origin, kedaluwarsa, dan penguncian panel.
- Uji izin mikrofon, tipe MediaRecorder dan Blob aktual pada browser target. Uji pemutaran lokal, rekam ulang per slot, pengecekan audio, dan unggah alternatif. Gunakan rekaman dan identitas demo dengan persetujuan.
- Uji pendaftaran tiga klip, versi consent, duplikasi NIM, pencarian/paginasi pemilih, dan refetch setelah perubahan. Simulasikan timeout untuk memeriksa retry key dan Blob yang sama, lalu kirim aksi baru dengan key baru.
- Uji verifikasi dengan status kualitas gagal, keputusan model dan catatan hadir yang berbeda, termasuk sesi yang tutup saat upload atau setelah admission. Uji pembersihan data lokal pada tombol peserta berikutnya.
- Uji pembuatan/penutupan sesi dengan WIB dan status dari backend. Uji rekap kosong, detail percobaan, koreksi beralasan, replay tanpa audit tambahan, unduh CSV dan impor Excel dengan nol awal.
- Buka dua konteks browser. Uji stream publik/admin, perubahan jadwal, rekap privat, heartbeat, refetch gabungan, putus jaringan dan reconnect otomatis, serta berakhirnya akses admin. Uji proxy agar SSE tidak dibuffer. Restart backend dan pemulihan koneksi database belum diuji manual.

Integrasi UI diuji di Chromium headless dengan respons API sintetis dan stream SSE loopback. Uji browser bersama FastAPI, mikrofon perangkat, model, dan Supabase demo masih perlu dilakukan. Gunakan origin yang disepakati dan ikuti [cutover lokal](#cutover-lokal-spoken-challenge).
