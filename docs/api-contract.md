# Kontrak API VoiceAttend

Dokumen ini adalah acuan integrasi untuk perilaku FastAPI yang tersedia. Base URL lokal adalah `http://127.0.0.1:8000/api/v1`. Alamat loopback menunjuk ke perangkat yang membuka browser, sehingga URL ini hanya bekerja saat API berjalan di perangkat yang sama. Gunakan origin HTTPS yang ditetapkan untuk demo lintas perangkat. Semua path di bawah relatif terhadap `/api/v1`. Lihat [setup lokal](local-setup.md) dan [handoff frontend](frontend-handoff.md).

## Format umum

- Kunci JSON memakai snake_case. Sukses JSON memakai `{"data": …}`. Galat aplikasi memakai `{"error":{"error_code":"VALIDATION_ERROR","message":"Input tidak valid.","details":{"field":"nim"}}}`. `details` berupa objek, biasanya kosong jika tidak ada konteks tambahan. Gunakan `error_code` untuk menentukan tindakan UI.
- UUID wajib memakai bentuk standar ber-strip. Timestamp JSON memakai ISO 8601 UTC dengan `Z` dan bisa memuat pecahan detik. Format tampilan dengan zona `Asia/Jakarta` (UTC+7). `session_date` adalah tanggal kalender WIB (`YYYY-MM-DD`) dan masukan jam sesi adalah `HH:mm` WIB. Jangan mengonversi tanggal kalender seperti timestamp.
- Endpoint tanpa body tidak memerlukan `Content-Type`. Endpoint JSON memerlukan `Content-Type: application/json`, dengan batas body 4.096 byte. Body JSON melebihi batas atau gagal diparse menghasilkan **400** `INVALID_REQUEST`; tipe yang salah menghasilkan **415** `UNSUPPORTED_CONTENT_TYPE`. Nilai field yang gagal validasi menghasilkan **422** `VALIDATION_ERROR`.
- Respons aplikasi memakai `Cache-Control: no-store`. Untuk respons dari framework, proxy, atau CORS, bentuk body bisa berbeda. Contohnya route tak dikenal, metode tak didukung, preflight yang ditolak, dan exception yang tidak dipetakan oleh aplikasi. **500** `INTERNAL_ERROR` hanya dipakai pada cabang yang memetakannya. Setelah SSE terbuka, kegagalan stream terlihat sebagai koneksi ditutup. Untuk **204**, CSV, dan SSE, gunakan format respons masing-masing.
- Parameter otorisasi dan header di bawah berlaku bersama persyaratan tiap endpoint. Parameter path selalu wajib. Endpoint tanpa parameter yang tercantum tidak mendefinisikan query tambahan. Semua contoh memakai data sintetis. Header cookie pada contoh admin diurus browser atau diteruskan dari sesi login oleh klien CLI. Tanggal contoh pembuatan sesi harus tetap di masa depan saat dicoba.

### Tipe data respons

| Tipe | Field |
| --- | --- |
| `StudentChoice` | `id` (UUID), `nim` (string 10 digit ASCII), `name` (string 1–60 karakter setelah trim). |
| `Session` | `id` (UUID), `meeting_number` (integer), `session_date` (tanggal WIB), `starts_at`, `ends_at`, `effective_end` (timestamp), `status` (`scheduled`, `active`, atau `closed`). Sesi aktif mulai tepat pada `starts_at` dan berakhir eksklusif pada batas selesai. `effective_end` adalah waktu tutup manual bila ada, atau `ends_at`. PostgreSQL menentukan status; Deep Learning dan R.501 merupakan teks UI. |
| `Quality` | `accepted` (boolean), `duration_ms` (integer), `issues` (array kode `DURATION_OUT_OF_RANGE`, `VOLUME_TOO_LOW`, `CLIPPING`, `SPEECH_TOO_SHORT`, atau `DYNAMIC_RANGE_LOW`; kosong saat diterima). |
| `Attendance` | `status` (`HADIR`, `TIDAK_HADIR`, atau status turunan `BELUM_HADIR`), `recorded_at` (waktu pertama catatan dibuat, atau null), `source` (`voice`, `manual`, atau null). `BELUM_HADIR` berarti belum ada catatan, dengan waktu dan sumber null. |
| `ReportRow` | `student` (`StudentChoice`), `attendance` (`Attendance`). |
| `Attempt` | `id` (UUID), `submitted_at` (timestamp), `finished_at` (timestamp atau null), `state` (`pending`, `quality_rejected`, `challenge_rejected`, `decided`, `failed`), `quality_passed` (boolean atau null), `code_check` (`not_run`, `matched`, `mismatch`, `unreadable`, atau null untuk data lama), `model_result` (`HADIR`, `ULANGI`, `TOLAK`, atau null), dan `reason_code` (string atau null). Kode alasan mencakup `SPOKEN_CODE_MISMATCH`, `SPOKEN_CODE_UNREADABLE`, dan `PROCESSING_INTERRUPTED` jika pekerjaan terputus. |
| `Correction` | `id` (UUID audit), `previous_status` (`HADIR`, `TIDAK_HADIR`, atau null), `new_status` (`HADIR` atau `TIDAK_HADIR`), `reason` (string), `created_at` (timestamp). |

### Akses admin, Origin, dan CORS

- Akses **Admin** memerlukan cookie sesi `va_admin` yang masih berlaku dan akses dosen yang dikonfigurasi. Cookie hilang, salah, kedaluwarsa, atau dicabut menghasilkan **401** `ADMIN_ACCESS_REQUIRED`; gangguan pengecekan sesi menghasilkan **503** `SERVICE_UNAVAILABLE`. Buka akses tidak mensyaratkan cookie. Kunci panel menerima cookie bila ada.
- Mutasi admin (termasuk buka dan kunci) memerlukan tepat satu `Origin` yang sama dengan origin API atau tercantum di `FRONTEND_ORIGINS`. Untuk HTTP, host API wajib loopback. Origin hilang atau ditolak menghasilkan **403** `ORIGIN_FORBIDDEN` jika request mencapai route. GET admin memeriksa cookie tanpa mewajibkan header `Origin` di route.
- Contoh satu laptop memakai frontend `http://127.0.0.1:5173` (port contoh) dan backend `http://127.0.0.1:8000`. Atur `FRONTEND_ORIGINS=http://127.0.0.1:5173` di `backend/.env` untuk dua origin tersebut. Gunakan hostname yang sama; jangan mencampur `localhost` dan `127.0.0.1`. Nilai pengaturan berupa origin HTTP(S) eksplisit yang dipisahkan koma, tanpa wildcard, path atau garis miring penutup. CORS mengizinkan kredensial, `GET`, `POST`, `DELETE`, header `Content-Type` dan `Idempotency-Key`, dan mengekspos `Content-Disposition` serta `Retry-After`.
- Cookie host-only memiliki `HttpOnly`, `SameSite=Strict`, `Path=/api/v1/admin`, dengan `Secure` jika backend melihat HTTPS. HTTP loopback tidak memakai `Secure`. Untuk origin berbeda dalam satu site, pakai `credentials: "include"` pada fetch admin dan `withCredentials: true` pada EventSource admin. CORS tidak membuka akses cookie pada dua site berbeda.
- Browser hanya memerlukan base URL API dan kode yang diketik dosen ketika login. Simpan `ADMIN_CODE`, `DATABASE_URL`, dan `SUPABASE_STORAGE_KEY` di backend. API tidak mengirim embedding, voiceprint, skor pencocokan, atau URL audio privat. Endpoint publik tidak mensyaratkan login mahasiswa atau kredensial Supabase.

### Pagination dan upload

- `limit` dan `offset` opsional, berbentuk digit desimal ASCII. Default `limit=50`, `offset=0`. `limit` 1–100 dan `offset` ≥0. Offset yang sangat besar dan berhasil diparse dibatasi ke maksimum integer 64-bit saat query. Respons halaman memakai `items` dan `next_offset` (integer atau null jika habis). Untuk endpoint dengan `q`, default string kosong, maksimum 60 karakter tanpa NUL. Cari substring literal pada nama tanpa membedakan kapitalisasi atau pada NIM.
- Audio membutuhkan multipart dengan boundary dan satu file per field, masing-masing maksimal **20.000.000 byte**. Maksimum total body termasuk overhead ialah **21.000.000 byte** untuk satu klip dan **61.000.000 byte** untuk tiga klip. Field teks multipart dibatasi 1.024 byte per field sebelum validasi. Pada `FormData` browser, sertakan nama file dan biarkan browser menetapkan `Content-Type` beserta boundary.
- Format yang bisa didekode oleh FFmpeg dalam allowlist mencakup WAV, Matroska/WebM, Ogg, MP3, MOV/MP4/M4A/3GP, AAC, dan FLAC. MIME dan ekstensi tidak menetapkan hasil dekode. Input diubah menjadi mono 16 kHz. Dekode dibatasi 60 detik audio dan timeout proses 30 detik. Klip yang lolos kualitas berdurasi 2–30 detik (inklusif) serta lolos pemeriksaan volume, clipping, estimasi ucapan, dan rentang energi. Pendaftaran dan verifikasi memeriksa ulang audio pada submit.
- **400** `INVALID_REQUEST` untuk multipart rusak atau boundary hilang/tidak valid; **413** `AUDIO_TOO_LARGE` untuk batas file/body; **415** `UNSUPPORTED_CONTENT_TYPE` bila tipe request bukan multipart atau `AUDIO_FORMAT_UNSUPPORTED` bila decoder menolak format di luar allowlist; **422** `VALIDATION_ERROR` untuk field salah, hilang, ganda, atau bentuk file/teks salah, dan `AUDIO_UNREADABLE` untuk audio kosong/rusak/gagal didekode termasuk timeout FFmpeg. Decoder sibuk atau tidak tersedia menghasilkan 503 dengan kode per endpoint.

### Retry dan operasi tulis

- Pendaftaran, penerbitan challenge, verifikasi, pembuatan sesi, penutupan sesi, dan koreksi memakai tepat satu `Idempotency-Key` berupa UUID. **400** `IDEMPOTENCY_KEY_REQUIRED` bila hilang atau `IDEMPOTENCY_KEY_INVALID` bila salah/ganda. Key berlaku per jenis operasi. Simpan key dan payload (termasuk `challenge_id` dan byte audio) yang sama saat retry. Boundary multipart boleh berubah. Rekaman baru menggunakan challenge dan key baru.
- **409** `REQUEST_IN_PROGRESS` berarti ada operasi yang masih berjalan atau reservasi belum tersedia; gunakan key yang sama dan hormati `Retry-After` bila ada. **409** `IDEMPOTENCY_KEY_REUSED` berarti key dipakai dengan payload berbeda. **409** `IDEMPOTENCY_KEY_EXPIRED` berlaku jika catatan key masih ada tetapi kadaluwarsa. Jangka replay dihitung 24 jam sejak reservasi awal. Setelah itu rekonsiliasi data sebelum membuat aksi baru.
- Respons yang tersimpan diulang dengan status dan body sama. Snapshot di dalam replay, termasuk `server_now`, berasal dari operasi awal. Penolakan bisnis terminal yang disimpan setelah reservasi juga dapat diulang. Kegagalan validasi sebelum reservasi tidak menyimpan replay. Otorisasi admin diperiksa sebelum replay. Key admin yang masih berlaku bisa diulang setelah login kembali. Jika catatan replay berada dalam keadaan internal yang tidak konsisten, backend dapat mengembalikan **500** `INTERNAL_ERROR`.
- Timeout jaringan atau 503 tidak selalu membuktikan transaksi gagal. Commit bisa sudah terjadi ketika klien kehilangan respons. Retry dengan key dan payload yang sama, lalu gunakan GET untuk memastikan keadaan terbaru. GET, CSV, pemeriksaan kualitas, serta buka dan kunci akses tidak memakai key. SSE tidak mempunyai replay event.

## Publik

### GET /health/live

Memeriksa liveness proses tanpa mengakses PostgreSQL, Storage, atau model. Tanpa parameter, header autentikasi, atau body. Ulangi GET untuk memeriksa kembali.

```http
GET /api/v1/health/live
```

**200**

```json
{"data":{"status":"ok"}}
```

### GET /health

Memeriksa readiness tanpa mutasi. Tanpa parameter, header autentikasi, atau body. Backend memeriksa identitas login dan migration `20261209000100`, metadata bucket Storage privat, serta status inisialisasi ECAPA dan STT. Ulangi GET untuk hasil saat ini.

- Database: `ready|not_configured|unavailable|invalid_role|access_denied|migration_missing`.
- Storage: `ready|not_configured|unavailable|bucket_missing|bucket_public`.
- Model: `not_checked|loading|unavailable|ready`.
- STT: `not_configured|loading|unavailable|ready`. Memerlukan konfigurasi perangkat Whisper dan `SPOKEN_CHALLENGE_KEY`.

```http
GET /api/v1/health
```

**200** jika database, Storage, dan STT siap, serta ECAPA siap bila dikonfigurasi. Verifikasi suara penuh juga memerlukan ECAPA siap.

```json
{"data":{"status":"ok","details":{"database":"ready","storage":"ready","model":"ready","stt":"ready"}}}
```

**503** `SERVICE_UNAVAILABLE` jika syarat readiness belum terpenuhi.

```json
{"error":{"error_code":"SERVICE_UNAVAILABLE","message":"Kesiapan dependensi belum terkonfirmasi.","details":{"database":"ready","storage":"ready","model":"ready","stt":"loading"}}}
```

### POST /audio/quality

Memeriksa satu klip sebelum submit. Tidak ada parameter atau autentikasi. Kirim multipart wajib dengan satu file `audio`; gunakan batas dan galat [upload](#pagination-dan-upload). **503** `SERVICE_UNAVAILABLE` jika FFmpeg sibuk atau tidak tersedia. Tidak menulis database atau Storage dan tidak menjalankan inferensi. Boleh diulang tanpa key.

```bash
curl -F "audio=@contoh.wav" http://127.0.0.1:8000/api/v1/audio/quality
```

**200** dengan `Quality` untuk klip yang dapat didekode, termasuk yang gagal pemeriksaan.

```json
{"data":{"accepted":false,"duration_ms":900,"issues":["DURATION_OUT_OF_RANGE","VOLUME_TOO_LOW","SPEECH_TOO_SHORT","DYNAMIC_RANGE_LOW"]}}
```

### GET /enrollments/prompts

Mengembalikan teks panduan dari backend tanpa autentikasi atau parameter. Frontend mengganti `{name}` dan `{nim}` pada K01 dari formulir. NIM ditampilkan per digit agar nol awal tetap terlihat. Endpoint tidak memerlukan kesiapan database, Storage, atau STT.

**200** dengan `Cache-Control: no-store`.

```json
{"data":{"slots":[{"code":"K01","template":"Nama saya {name}, nomor induk mahasiswa saya {nim}."},{"code":"K02","template":"Saya mengikuti perkuliahan dan hadir di kelas hari ini."},{"code":"K03","template":"Satu, dua, tiga, empat, lima, enam, tujuh, delapan, sembilan, sepuluh."}]}}
```

### POST /enrollments

Mendaftarkan profil suara baru. Tanpa parameter atau autentikasi. Wajib multipart dan `Idempotency-Key`.

| Field wajib | Nilai |
| --- | --- |
| `name` | String UTF-8 1–60 karakter setelah trim, tanpa NUL dan memuat setidaknya satu huruf atau angka setelah normalisasi. |
| `nim` | String tepat 10 digit ASCII, tanpa spasi. |
| `consent_accepted` | Teks literal `true`. |
| `consent_version` | Teks `demo-v1`. |
| `audio_1`, `audio_2`, `audio_3` | Satu file pada tiap slot K01, K02, K03. |

Tampilkan teks persetujuan aktif sebelum pengguna menyetujui. Backend menyimpan naskah dan waktu persetujuan. Versi yang diminta pada galat dapat diketahui dari `details.consent_version`.

> Saya setuju profil suara saya digunakan untuk verifikasi kehadiran pada demo VoiceAttend. Saya setuju tiga rekaman suara saya disimpan di penyimpanan privat selama proyek demo untuk eksperimen model.

```bash
curl -H "Idempotency-Key: 40000000-0000-4000-8000-000000000001" -F "name=Peserta Demo" -F "nim=0123456789" -F "consent_accepted=true" -F "consent_version=demo-v1" -F "audio_1=@contoh-k01.wav" -F "audio_2=@contoh-k02.wav" -F "audio_3=@contoh-k03.wav" http://127.0.0.1:8000/api/v1/enrollments
```

**201** setelah Storage terkonfirmasi dan transaksi PostgreSQL sukses.

```json
{"data":{"student":{"id":"10000000-0000-4000-8000-000000000001","nim":"0123456789","name":"Peserta Demo"},"registered_at":"2099-04-01T00:45:00Z"}}
```

Galat mengikuti aturan [upload](#pagination-dan-upload) dan [idempotensi](#retry-dan-operasi-tulis), ditambah **409** `NIM_ALREADY_EXISTS` atau `CONSENT_VERSION_MISMATCH`, dan **422** `CONSENT_REQUIRED` untuk consent yang hilang atau ditolak. `AUDIO_QUALITY_FAILED` (422), `AUDIO_UNREADABLE` (422), `AUDIO_FORMAT_UNSUPPORTED` (415), dan `AUDIO_SPEECH_MISMATCH` (422) memakai `details.slots`, dengan nama `K01`, `K02`, atau `K03` dan daftar alasan. Pada format tidak didukung atau audio tidak terbaca, respons menunjuk klip pertama yang gagal didekode. **503** `STT_BUSY` atau `STT_UNAVAILABLE` mengindikasikan gangguan sementara STT dan membawa `Retry-After`. **503** `ENROLLMENT_UNAVAILABLE` melaporkan decoder, ECAPA, database, atau Storage yang belum dapat menyelesaikan atau mengonfirmasi operasi.

```json
{"error":{"error_code":"AUDIO_SPEECH_MISMATCH","message":"Ucapan pada satu atau lebih rekaman belum sesuai panduan.","details":{"slots":{"K02":["SPEECH_TEXT_MISMATCH"]}}}}
```

Alasan isi ucapan yang mungkin adalah `SPEECH_EMPTY`, `SPEECH_TEXT_MISMATCH`, dan `SPEECH_NUMBERS_MISMATCH`. K01 memeriksa urutan **Nama saya** lalu **nomor induk mahasiswa saya**, dengan isian ucapan di antara keduanya dan setelah frasa kedua. Bagian isian bebas dari pembandingan dengan data formulir. Pemeriksaan ini memastikan adanya isian ucapan dan tidak memverifikasi identitas. K02 mencocokkan kalimat **Saya mengikuti perkuliahan dan hadir di kelas hari ini.** K03 mengharuskan urutan satu sampai sepuluh. [Aturan pencocokan](enrollment-testing.md#cara-backend-mencocokkan-ucapan)

Backend menjalankan seluruh pemeriksaan kualitas sebelum Whisper. Ketiga ucapan harus cocok sebelum pembentukan voiceprint, staging Storage, atau finalisasi mahasiswa. Backend membandingkan teks ekspektasi setelah transkripsi. Klien tidak mengirim teks ekspektasi atau transkrip. Transkrip tidak masuk respons, database, atau log. Database menyimpan mahasiswa, consent, profil, dan metadata. Storage menyimpan tiga klip WAV PCM16 mono 16 kHz di bucket privat. Jurnal Storage dan keunikan NIM tetap berlaku. Hasil terminal dapat diputar ulang dengan payload dan key yang sama. Gunakan key baru jika mengganti klip. Setelah commit, backend mengirim invalidasi mahasiswa dan rekap sesi yang aktif.

### GET /students

Membaca proyeksi publik mahasiswa terdaftar dari PostgreSQL untuk pemilih identitas. Query opsional `q`, `limit`, `offset` mengikuti aturan [pagination](#pagination-dan-upload). Urutan `name,nim,id`. Tanpa autentikasi atau body. Tidak menulis data dan dapat diulang.

```http
GET /api/v1/students?q=0123&limit=50&offset=0
```

**200** termasuk saat `items` kosong.

```json
{"data":{"items":[{"id":"10000000-0000-4000-8000-000000000001","nim":"0123456789","name":"Peserta Demo"}],"next_offset":null}}
```

Galat **422** `VALIDATION_ERROR` untuk query yang tidak valid, **503** `SERVICE_UNAVAILABLE` jika data tidak dapat dibaca.

### GET /sessions

Membaca jadwal dan status publik dari PostgreSQL. Query opsional `status` (`scheduled|active|closed`; default semua), `limit`, `offset`. Urutan `starts_at DESC,id`. Tanpa autentikasi atau body. Tidak menulis data dan dapat diulang.

```http
GET /api/v1/sessions?status=active&limit=50
```

**200** dengan halaman `Session` dan `server_now`, termasuk saat tidak ada sesi yang cocok.

```json
{"data":{"items":[],"next_offset":null,"server_now":"2099-04-01T00:50:00Z"}}
```

Galat **422** `VALIDATION_ERROR`, **503** `SERVICE_UNAVAILABLE`, atau **500** `INTERNAL_ERROR` bila PostgreSQL mengalami galat yang dipetakan sebagai internal.

### GET /sessions/{session_id}

Membaca detail satu sesi dengan UUID `session_id`. Tanpa query, autentikasi, atau body. Membaca PostgreSQL dan dapat diulang.

```http
GET /api/v1/sessions/20000000-0000-4000-8000-000000000001
```

**200**

```json
{"data":{"session":{"id":"20000000-0000-4000-8000-000000000001","meeting_number":1,"session_date":"2099-04-01","starts_at":"2099-04-01T01:00:00Z","ends_at":"2099-04-01T03:00:00Z","effective_end":"2099-04-01T03:00:00Z","status":"active"},"server_now":"2099-04-01T01:10:00Z"}}
```

Galat **404** `SESSION_NOT_FOUND`, **422** `VALIDATION_ERROR` untuk UUID tidak valid, **503** `SERVICE_UNAVAILABLE`, atau **500** `INTERNAL_ERROR`.

### POST /sessions/{session_id}/spoken-challenges

Menerbitkan challenge untuk peserta sesi aktif. Path `session_id` UUID, tanpa query, cookie, atau Origin wajib. Kirim `Idempotency-Key` UUID dan `Content-Type: application/json`. Gunakan `student_id` UUID dari daftar. Field tambahan ditolak.

```json
{"student_id":"10000000-0000-4000-8000-000000000001"}
```

**201** dengan `Cache-Control: no-store`. Perlakukan `code` sebagai string enam digit agar nol awal tetap tampil. Gunakan `server_now` untuk perkiraan countdown. PostgreSQL menetapkan batas eksklusif pada yang lebih awal antara dua menit sejak terbit dan akhir efektif sesi. Tutup manual dapat mempersingkat batas.

```json
{"data":{"challenge_id":"40000000-0000-4000-8000-000000000001","code":"012345","expires_at":"2099-04-01T01:12:00Z","server_now":"2099-04-01T01:10:00Z"}}
```

Penerbitan baru menggantikan challenge sebelumnya yang belum diklaim untuk pasangan mahasiswa dan sesi itu. Penerbitan dan klaim diserialisasi bersama penutupan sesi, sehingga challenge yang sudah diklaim tetap berlaku bagi operasi yang memakainya. Replay dengan key dan body sama mengembalikan challenge, kode, dan waktu awal yang sama dalam 24 jam, termasuk setelah diganti, kedaluwarsa, diklaim atau sesi ditutup. Replay tidak menerbitkan ulang. Respons awal dan data challenge yang terenkripsi ditulis konsisten dalam PostgreSQL. Endpoint tidak memakai Storage. Kode hanya keluar lewat respons penerbitan dan replay-nya.

Galat mengikuti [idempotensi](#retry-dan-operasi-tulis). Tambahan **400** `INVALID_REQUEST` untuk JSON rusak/terlalu besar (4.096 byte), **404** `SESSION_NOT_FOUND` atau `STUDENT_NOT_FOUND` (termasuk belum memenuhi syarat), **409** `SESSION_NOT_ACTIVE`, **415** `UNSUPPORTED_CONTENT_TYPE`, **422** `VALIDATION_ERROR`, **503** `STT_UNAVAILABLE` (STT atau enkripsi belum siap) atau `SERVICE_UNAVAILABLE` (DB), dan **500** `INTERNAL_ERROR` pada kegagalan internal. Penerbitan baru dengan STT belum siap dapat membuat reservasi sementara hingga 15 detik. Gunakan key yang sama jika retry mendapat `REQUEST_IN_PROGRESS`.

### POST /sessions/{session_id}/verifications

Mencoba verifikasi mahasiswa pada sesi. Path `session_id` UUID, tanpa query, cookie atau Origin wajib. Wajib `Idempotency-Key` dan multipart dengan `student_id` serta `challenge_id` (keduanya teks UUID) dan satu file `audio`. Server membaca kode dari challenge yang disimpan. Body dengan field kode atau transkrip ditolak. Jam PostgreSQL menentukan waktu admission setelah upload lengkap. Admission pertama memerlukan sesi aktif, peserta yang memenuhi syarat, dan challenge milik pasangan itu yang belum diklaim dan belum kedaluwarsa. Satu challenge hanya dapat diklaim oleh satu operasi. Operasi yang sudah melalui admission boleh selesai atau dipulihkan dengan key, challenge dan byte audio yang sama setelah kedaluwarsa maupun sesi tutup, selama jendela operasi 24 jam masih berlaku.

```bash
curl -H "Idempotency-Key: 40000000-0000-4000-8000-000000000002" -F "student_id=10000000-0000-4000-8000-000000000001" -F "challenge_id=40000000-0000-4000-8000-000000000001" -F "audio=@contoh.wav" http://127.0.0.1:8000/api/v1/sessions/20000000-0000-4000-8000-000000000001/verifications
```

**200** untuk hasil yang difinalisasi, termasuk kualitas gagal, kode gagal, atau model menolak.

```json
{"data":{"attempt_id":"30000000-0000-4000-8000-000000000001","quality":{"accepted":true,"duration_ms":3600,"issues":[]},"code_check":"matched","model_result":"HADIR","attendance_state":"saved","attendance_recorded_at":"2099-04-01T01:10:10Z"}}
```

| Field | Arti |
| --- | --- |
| `quality.accepted` | Klip lolos kualitas. Jika false, `code_check=not_run` dan `model_result` null. |
| `code_check` | `not_run` bila kualitas gagal, `matched` bila enam digit cocok, `mismatch` bila enam digit berbeda, atau `unreadable` bila extractor tidak menemukan satu kode enam digit berurutan yang valid. |
| `model_result` | `HADIR`, `ULANGI`, `TOLAK`, atau null ketika speaker tidak dijalankan. Pemeriksaan speaker hanya berjalan setelah `matched`. `ULANGI`, `TOLAK` dan null menghasilkan `not_recorded`. |
| `attendance_state` | `saved` berarti satu catatan baru `HADIR` dengan sumber `voice` sudah tersimpan. `already_recorded` berarti catatan sudah ada, termasuk catatan manual `TIDAK_HADIR`; status akhir harus dibaca dari rekap admin. `not_recorded` berarti percobaan ini tidak menulis catatan kehadiran. |
| `attendance_recorded_at` | Timestamp hanya untuk `saved` dan `already_recorded`; null untuk `not_recorded`. |

Galat mengikuti aturan [upload](#pagination-dan-upload) dan [idempotensi](#retry-dan-operasi-tulis). Tambahan **404** `SESSION_NOT_FOUND`, `STUDENT_NOT_FOUND` atau `CHALLENGE_NOT_FOUND` (challenge tidak dikenal atau bukan milik pasangan itu), serta **409** `SESSION_NOT_ACTIVE`, `CHALLENGE_EXPIRED`, `CHALLENGE_SUPERSEDED` atau `CHALLENGE_ALREADY_CLAIMED`. `SESSION_NOT_ACTIVE` diperiksa sebelum state challenge pada admission pertama. **503** `STT_BUSY` dan `STT_UNAVAILABLE` menandakan kegagalan sementara pada tahap kode. **503** `VERIFICATION_UNAVAILABLE` menandakan kegagalan lain atau hasil simpan belum terkonfirmasi. Pada 503, retry tetap memakai key, challenge, dan byte audio yang sama. `Retry-After` pada galat STT berisi 2 detik.

Setelah admission, metadata percobaan tersimpan walaupun kualitas gagal, kode gagal, model menolak atau pemrosesan kemudian gagal. Gagal sebelum admission tidak membuat catatan percobaan, meskipun key dapat sudah direservasi. File sementara dibersihkan dan audio tidak disimpan ke Storage. Transkrip serta kode ekstraksi tidak disimpan. Finalisasi yang bersamaan dengan koreksi mempertahankan catatan manual yang sudah ada. Replay key yang sama tidak menambah percobaan atau menggandakan catatan kehadiran.

Implementasi memakai cosine similarity ECAPA-TDNN atas seluruh profil terdaftar. Dengan presisi sebelum pembulatan, skor klaim <0,20 menghasilkan `TOLAK`; skor <0,30 atau margin <0,05 menghasilkan `ULANGI`; selebihnya `HADIR`. Margin adalah selisih terhadap pesaing terbaik, dengan nilai 1,0 jika tidak ada pesaing. Skor dan margin tidak dikirim ke klien. [Baseline model](model-audit.md)

### POST /admin/access

Membuka panel dosen. Tanpa path/query atau cookie wajib. Wajib `Origin` sesuai aturan mutasi admin, `Content-Type: application/json`, dan field `code` berupa string UTF-8 1–128 karakter, bukan spasi saja. Kode dibandingkan persis, tanpa trim.

```http
POST /api/v1/admin/access
Origin: http://127.0.0.1:5173
Content-Type: application/json
```

```json
{"code":"<masukkan kode demo secara lokal>"}
```

**200** dengan header `Set-Cookie` untuk sesi admin.

```json
{"data":{"active":true,"expires_at":"2099-04-01T09:00:00Z"}}
```

Galat **400** `INVALID_REQUEST`, **401** `INVALID_ADMIN_CODE`, **403** `ORIGIN_FORBIDDEN`, **415** `UNSUPPORTED_CONTENT_TYPE`, **422** `VALIDATION_ERROR`, **429** `TOO_MANY_ATTEMPTS` (setelah lima kode salah dalam 60 detik per proses, dengan `Retry-After`), atau **503** `SERVICE_UNAVAILABLE` bila kode belum dikonfigurasi atau sesi tidak dapat dikonfirmasi.

PostgreSQL menyimpan hash token dan kedaluwarsa absolut delapan jam. Cookie aktif digunakan ulang setelah kode benar tanpa perpanjangan. Percobaan ulang tanpa cookie akibat respons hilang dapat membuat sesi baru, sementara sesi sebelumnya kedaluwarsa sendiri. Tidak mengakses Storage atau memakai key.

### GET /events

Membuka stream invalidasi publik. Tanpa parameter, autentikasi atau body. Browser dapat memakai EventSource. Hanya membaca jam database dan menerima notifikasi; tidak menulis data.

```http
GET /api/v1/events
Accept: text/event-stream
```

**200** `text/event-stream; charset=utf-8`, dengan frame [SSE](#realtime-dengan-server-sent-events-sse).

```text
retry: 2000

event: sync
data: {"server_now":"2099-04-01T01:10:00Z"}

event: students.changed
data: {}
```

**503** `REALTIME_UNAVAILABLE` dengan `Retry-After: 2` jika listener belum siap atau kapasitas stream penuh. Untuk reconnect, gunakan sambungan baru dan refetch saat `sync`.

## Admin

### GET /admin/access

Memeriksa sesi panel dan waktu kedaluwarsa. Cookie admin wajib. Tanpa query atau body. Membaca PostgreSQL, tidak memperpanjang sesi. Ulangi GET untuk pemeriksaan terbaru.

```http
GET /api/v1/admin/access
```

**200**

```json
{"data":{"active":true,"expires_at":"2099-04-01T09:00:00Z"}}
```

Galat **401** `ADMIN_ACCESS_REQUIRED` atau **503** `SERVICE_UNAVAILABLE`.

### DELETE /admin/access

Mengunci panel. Wajib `Origin` mutasi admin; cookie bila ada. Tanpa query atau body. Jika sesi masih aktif, cabut di PostgreSQL dan beri tahu stream. Kirim `Set-Cookie` dengan atribut cookie yang sama dan `Max-Age=0` untuk menghapusnya di browser.

```http
DELETE /api/v1/admin/access
Origin: http://127.0.0.1:5173
```

**204** tanpa body, termasuk tanpa cookie atau bila sesi sudah dicabut. Galat **403** `ORIGIN_FORBIDDEN` atau **503** `SERVICE_UNAVAILABLE` bila pencabutan belum terkonfirmasi. UI tetap menutup panel lokal setelah pengguna memilih kunci, dan baru menyatakan sesi server dicabut ketika menerima 204. Retry dengan cookie yang sama bila masih ada. Tidak memakai key.

### POST /admin/sessions

Membuat sesi terjadwal. Tanpa parameter. Wajib cookie admin, `Origin` mutasi admin, `Idempotency-Key`, dan `Content-Type: application/json`. Body berisi tepat empat field. `meeting_number` integer 1–2.147.483.647; `session_date` tanggal WIB valid; `start_time` dan `end_time` string `HH:mm`. Mulai harus lebih lambat dari jam PostgreSQL saat penulisan. Selesai harus setelah mulai pada tanggal yang sama.

```http
POST /api/v1/admin/sessions
Origin: http://127.0.0.1:5173
Idempotency-Key: 40000000-0000-4000-8000-000000000003
Content-Type: application/json
```

```json
{"meeting_number":1,"session_date":"2099-04-01","start_time":"08:00","end_time":"10:00"}
```

**201**

```json
{"data":{"session":{"id":"20000000-0000-4000-8000-000000000001","meeting_number":1,"session_date":"2099-04-01","starts_at":"2099-04-01T01:00:00Z","ends_at":"2099-04-01T03:00:00Z","effective_end":"2099-04-01T03:00:00Z","status":"scheduled"},"server_now":"2099-04-01T00:50:00Z"}}
```

Galat mengikuti format [JSON](#format-umum), [admin](#akses-admin-origin-dan-cors), dan [idempotensi](#retry-dan-operasi-tulis), ditambah **409** `SESSION_ALREADY_EXISTS` untuk nomor yang sama pada tanggal yang sama dan **500** `INTERNAL_ERROR` untuk galat database internal. Penulisan diserialkan untuk pasangan tanggal/nomor. Transaksi menyimpan sesi dan hasil replay serta mengantrekan invalidasi sesi setelah commit. Tidak mengakses Storage.

### POST /admin/sessions/{session_id}/close

Menutup sesi aktif. Path `session_id` UUID, tanpa query. Wajib cookie admin, `Origin`, `Idempotency-Key`, dan `Content-Type: application/json`. Body wajib berupa objek kosong `{}`.

```http
POST /api/v1/admin/sessions/20000000-0000-4000-8000-000000000001/close
Origin: http://127.0.0.1:5173
Idempotency-Key: 40000000-0000-4000-8000-000000000004
Content-Type: application/json
```

```json
{}
```

**200** dengan `Session` berstatus `closed` dan `server_now`.

```json
{"data":{"session":{"id":"20000000-0000-4000-8000-000000000001","meeting_number":1,"session_date":"2099-04-01","starts_at":"2099-04-01T01:00:00Z","ends_at":"2099-04-01T03:00:00Z","effective_end":"2099-04-01T01:15:00Z","status":"closed"},"server_now":"2099-04-01T01:15:00Z"}}
```

Galat mengikuti format [JSON](#format-umum), [admin](#akses-admin-origin-dan-cors), dan [idempotensi](#retry-dan-operasi-tulis), ditambah **404** `SESSION_NOT_FOUND`, **409** `SESSION_NOT_STARTED` jika masih terjadwal, atau **500** `INTERNAL_ERROR`. UUID tidak valid mendapat **422** `VALIDATION_ERROR`.

Tutup manual menulis waktu tutup dan admin yang menutup, lalu mengantrekan `sessions.changed` di transaksi yang sama. Bila sudah tertutup, aksi baru mengembalikan 200 dengan batas yang ada dan tanpa perubahan sesi. Replay key lama mengembalikan hasil awal. Penutupan berjalan berurutan terhadap penutupan lain, penerimaan verifikasi dan pendaftaran yang memakai kunci timeline yang sama. Tidak mengakses Storage.

### GET /admin/sessions/{session_id}/report

Membaca rekap satu sesi. Path `session_id` UUID. Query opsional `q`, `limit`, `offset` seperti [pagination](#pagination-dan-upload). Urutan `name,nim,id`. Wajib cookie admin. Tanpa body.

```http
GET /api/v1/admin/sessions/20000000-0000-4000-8000-000000000001/report?limit=50
```

**200** dengan `session`, `items: ReportRow[]`, `next_offset`, dan `server_now`. Sesi terjadwal atau pencarian tanpa hasil menghasilkan `items: []`. Tidak ada total atau filter status.

```json
{"data":{"session":{"id":"20000000-0000-4000-8000-000000000001","meeting_number":1,"session_date":"2099-04-01","starts_at":"2099-04-01T01:00:00Z","ends_at":"2099-04-01T03:00:00Z","effective_end":"2099-04-01T03:00:00Z","status":"active"},"items":[{"student":{"id":"10000000-0000-4000-8000-000000000001","nim":"0123456789","name":"Peserta Demo"},"attendance":{"status":"BELUM_HADIR","recorded_at":null,"source":null}}],"next_offset":null,"server_now":"2099-04-01T01:05:00Z"}}
```

Galat **401** `ADMIN_ACCESS_REQUIRED`, **404** `SESSION_NOT_FOUND`, **422** `VALIDATION_ERROR`, **503** `SERVICE_UNAVAILABLE`, atau **500** `INTERNAL_ERROR`. Membaca snapshot PostgreSQL tanpa menulis data. Untuk sesi yang sudah mulai, peserta adalah mahasiswa dengan `registered_at <= server_now` dan `registered_at < effective_end`. CSV dan detail memakai batas peserta yang sama. GET yang diulang membaca snapshot baru.

### GET /admin/sessions/{session_id}/report/{student_id}

Membaca satu peserta dan riwayatnya. Path `session_id` dan `student_id` UUID. Wajib cookie admin. Tanpa query atau body.

```http
GET /api/v1/admin/sessions/20000000-0000-4000-8000-000000000001/report/10000000-0000-4000-8000-000000000001
```

**200** dengan `row`, `attempts` (maksimum 20, urutan `submitted_at DESC,id DESC`), dan `corrections` (maksimum 20, urutan `created_at DESC,id DESC`).

```json
{"data":{"row":{"student":{"id":"10000000-0000-4000-8000-000000000001","nim":"0123456789","name":"Peserta Demo"},"attendance":{"status":"BELUM_HADIR","recorded_at":null,"source":null}},"attempts":[],"corrections":[]}}
```

Galat **401** `ADMIN_ACCESS_REQUIRED`, **404** `SESSION_NOT_FOUND` atau `PARTICIPANT_NOT_FOUND` (termasuk detail peserta pada sesi terjadwal), **422** `VALIDATION_ERROR`, **503** `SERVICE_UNAVAILABLE`, atau **500** `INTERNAL_ERROR`. Hanya membaca snapshot PostgreSQL dan dapat diulang.

### POST /admin/sessions/{session_id}/report/{student_id}/corrections

Mencatat koreksi untuk peserta sesi aktif atau tertutup. Path `session_id` dan `student_id` UUID; tanpa query. Wajib cookie admin, `Origin`, `Idempotency-Key`, dan `Content-Type: application/json`. Body tepat dua field. `status` adalah `HADIR` atau `TIDAK_HADIR`; `reason` string 1–500 karakter setelah trim, tanpa NUL atau karakter surrogate.

```http
POST /api/v1/admin/sessions/20000000-0000-4000-8000-000000000001/report/10000000-0000-4000-8000-000000000001/corrections
Origin: http://127.0.0.1:5173
Idempotency-Key: 40000000-0000-4000-8000-000000000005
Content-Type: application/json
```

```json
{"status":"TIDAK_HADIR","reason":"Koreksi data demo"}
```

**201**

```json
{"data":{"attendance":{"status":"TIDAK_HADIR","recorded_at":"2099-04-01T01:10:10Z","source":"manual"},"correction":{"id":"50000000-0000-4000-8000-000000000001","previous_status":"HADIR","new_status":"TIDAK_HADIR","reason":"Koreksi data demo","created_at":"2099-04-01T01:12:00Z"}}}
```

Galat mengikuti format [JSON](#format-umum), [admin](#akses-admin-origin-dan-cors), dan [idempotensi](#retry-dan-operasi-tulis), ditambah **404** `SESSION_NOT_FOUND` atau `PARTICIPANT_NOT_FOUND`, **409** `SESSION_NOT_STARTED`, atau **500** `INTERNAL_ERROR`. UUID atau field yang tidak valid menghasilkan **422** `VALIDATION_ERROR`.

Menulis atau memperbarui kehadiran dengan sumber `manual` dan mencatat audit di PostgreSQL. Koreksi tidak mengganti `recorded_at` catatan yang sudah ada. Aksi baru dengan status yang sama tetap mencatat audit baru. Request bersamaan untuk peserta/sesi yang sama diserialkan dengan verifikasi. Hasil operasi dan `report.changed` ikut transaksi yang sama. Replay mengembalikan respons dan ID audit awal. Tidak mengakses Storage.

### GET /admin/sessions/{session_id}/report.csv

Mengunduh seluruh rekap sesi. Path `session_id` UUID. Wajib cookie admin. Tanpa body, filter atau paginasi. Membaca snapshot PostgreSQL yang sama jenisnya dengan rekap dan tidak menulis file ke Storage. Ulangi GET untuk ekspor terbaru.

```http
GET /api/v1/admin/sessions/20000000-0000-4000-8000-000000000001/report.csv
```

**200** `Content-Type: text/csv; charset=utf-8`, dengan UTF-8 BOM dan `Content-Disposition: attachment; filename="attendance-20000000-0000-4000-8000-000000000001.csv"`.

```csv
nim,nama,status,waktu_wib,sumber
0123456789,Peserta Demo,BELUM_HADIR,,
```

Waktu memakai ISO 8601 dengan offset WIB dan presisi detik. Waktu dan sumber kosong untuk peserta tanpa kehadiran. CSV memakai quoting standar dan awalan apostrof pada nama yang berpotensi menjadi formula. Sesi terjadwal hanya menghasilkan header kolom. Impor NIM sebagai teks di Excel agar nol awal terjaga. Galat JSON **401** `ADMIN_ACCESS_REQUIRED`, **404** `SESSION_NOT_FOUND`, **422** `VALIDATION_ERROR`, **503** `SERVICE_UNAVAILABLE`, atau **500** `INTERNAL_ERROR`. Periksa status sebelum mengunduh body.

### GET /admin/events

Membuka stream invalidasi admin. Wajib cookie admin; tanpa parameter atau body. Membaca sesi admin dan clock PostgreSQL secara berkala, tanpa menulis data atau membuka Storage.

```http
GET /api/v1/admin/events
Accept: text/event-stream
```

**200** `text/event-stream; charset=utf-8`, dengan `retry`, `sync`, dan event admin di bawah.

```text
event: report.changed
data: {"session_id":"20000000-0000-4000-8000-000000000001"}

event: admin.locked
data: {}
```

Galat sebelum stream terbuka **401** `ADMIN_ACCESS_REQUIRED`, **503** `SERVICE_UNAVAILABLE` jika pengecekan akses/database gagal, atau **503** `REALTIME_UNAVAILABLE` dengan `Retry-After: 2` jika kanal belum siap atau kapasitas stream penuh. Setelah terbuka, server memeriksa sesi sebelum event dan heartbeat. Jika kedaluwarsa atau dicabut, kirim `admin.locked` jika sambungan masih bisa ditulis, lalu tutup. Untuk koneksi ulang admin setelah akses berakhir, buka akses kembali.

## Realtime dengan Server-Sent Events (SSE)

| Event | Stream | Payload dan tindakan |
| --- | --- | --- |
| `sync` | Publik dan admin | `{server_now}`. Refetch snapshot ketika pertama tersambung, tersambung ulang, dan saat heartbeat. |
| `students.changed` | Publik | `{}`. Ambil ulang daftar mahasiswa setelah enrollment. |
| `sessions.changed` | Publik dan admin | `{}`. Ambil ulang daftar/detail sesi setelah buat/tutup atau batas jadwal terlewati. Panel dapat mengambil ulang rekap yang sedang dibuka. |
| `report.changed` | Admin | `{session_id}`. Ambil ulang rekap dan detail terpilih jika sesi cocok. |
| `admin.locked` | Admin | `{}`. Tutup stream, bersihkan state dan batalkan fetch admin. |

Server mengirim `retry: 2000`, `sync` awal, dan heartbeat `sync` sekitar 30 detik. Jam database diperiksa setiap sekitar dua detik untuk batas jadwal. Event memberi sinyal invalidasi setelah commit; rollback dan replay operasi tidak menerbitkan ulang perubahannya. Koneksi PostgreSQL khusus per worker diperlukan untuk `LISTEN`. Demo memakai satu worker, maksimum 32 stream per proses dan 16 frame antrean per stream.

Pengiriman bersifat best effort, tanpa histori, resume dengan `Last-Event-ID`, atau replay event. Jika listener putus atau antrean penuh, stream ditutup. Buka ulang dan refetch snapshot sesudah `sync`. Gabungkan sinyal beruntun agar refetch tidak menumpuk. HTTP 503 sebelum handshake bisa membutuhkan pembukaan ulang EventSource oleh klien. Gunakan backoff saat membukanya kembali. Akses yang berakhir memerlukan login lagi sebelum buka stream admin. [Contoh EventSource](frontend-integration.md#realtime)

## Cakupan OpenAPI

`/openapi.json` memuat skema multipart untuk tiga upload, body JSON untuk penerbitan challenge, header `Idempotency-Key` untuk enam operasi, status sukses utama termasuk 204, dan media sukses CSV/SSE. OpenAPI masih parsial untuk body JSON admin, parameter query yang dibaca manual, format UUID path, schema respons JSON, status dan envelope galat runtime, cookie admin sebagai security scheme, serta payload tiap event SSE. Beberapa route menampilkan 422 bawaan FastAPI yang skemanya berbeda dari galat validator aplikasi. Gunakan dokumen ini untuk integrasi.

## Catatan audit perilaku

- [Alur halaman hasil verifikasi](page-flows.md#04-hasil-verifikasi) menyebut tampilan status kehadiran yang sudah ada. Respons publik hanya memberi `already_recorded` dan waktu catatan pada kasus itu. Tampilkan **Kehadiran sudah tercatat**; status akhir, termasuk hasil koreksi dosen, tersedia di rekap admin.
- 503 dapat mengakhiri request tanpa konfirmasi meski commit terjadi. Untuk SSE, 503 berlaku sebelum stream terbuka; kegagalan setelah itu dapat hanya menutup stream.
- Verifikasi memerlukan `challenge_id` sejak cutover backend ini. Klien lama yang hanya mengirim `student_id` dan `audio` akan menerima **422**. Rekap masih dapat membaca percobaan lama.
