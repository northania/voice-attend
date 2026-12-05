# Kontrak API VoiceAttend

Semua path relatif terhadap `/api/v1`. Gunakan origin yang sama atau origin frontend eksplisit sesuai [panduan handoff](frontend-handoff.md#origin-cookie-dan-cors). JSON memakai snake_case. UUID memakai bentuk standar. Waktu keluaran ISO 8601 UTC, tanggal `YYYY-MM-DD`, jam masukan admin `HH:mm` dalam WIB. Parameter path yang bertipe UUID dan seluruh input divalidasi server. Contoh memakai data rekaan.

## Format umum

Sukses JSON memakai `{"data":...}`. Galat memakai `{"error":{"error_code":"VALIDATION_ERROR","message":"Input tidak valid","details":{"field":"nim"}}}`. Contoh galat di bawah menunjukkan HTTP status, `error_code` dan konteks untuk `message` atau `details`. Untuk kegagalan parsing gunakan `400 INVALID_REQUEST`, format request salah `415 UNSUPPORTED_CONTENT_TYPE`, validasi field `422 VALIDATION_ERROR`, dan gangguan sementara `503 SERVICE_UNAVAILABLE` (boleh disertai `Retry-After`). Gunakan `500 INTERNAL_ERROR` untuk kegagalan internal yang tidak terklasifikasi. Galat tidak mengembalikan stack trace, secret, atau kredensial.

- `StudentChoice` = `{id,nim,name}`, dengan NIM string 10 digit ASCII, dan nama 1–60 karakter setelah trim. Inilah proyeksi publik untuk pemilih identitas.
- `Session` = `{id,meeting_number,session_date,starts_at,ends_at,effective_end,status}`. Status `scheduled|active|closed` dihitung server. Respons daftar/detail sesi dan rekap membawa `server_now` sebagai bagian dari `data`. `room:"R.501"` dan `course:"Deep Learning"` adalah konfigurasi tampilan.
- `Quality` = `{accepted,duration_ms,issues}`. `accepted` boolean, `issues` daftar kode `DURATION_OUT_OF_RANGE|VOLUME_TOO_LOW|CLIPPING|SPEECH_TOO_SHORT|DYNAMIC_RANGE_LOW`; daftar kosong bila lolos. File rusak mendapat galat dekode, tanpa keputusan model.
- `Attendance` = `{status,recorded_at,source}` dengan status tersimpan `HADIR|TIDAK_HADIR` dan sumber `voice|manual`. Dalam rekap, `BELUM_HADIR` adalah status turunan dengan waktu dan sumber null. `recorded_at` adalah waktu pertama catatan dibuat.
- `ReportRow` = `{student:StudentChoice,attendance:Attendance}`. `Attempt` pada detail admin = `{id,submitted_at,finished_at,state,quality_passed,model_result,reason_code}`. Kolom hasil yang belum tersedia bernilai null. `Correction` = `{id,previous_status,new_status,reason,created_at}`, dengan status sebelumnya nullable.
- Daftar berpaginasi menerima `limit` (1–100, default 50) dan `offset` (integer ≥0, default 0) serta memberi `{items,next_offset}`, dengan `next_offset:null` di akhir. Urutan mahasiswa `name,nim,id`, sesi `starts_at DESC,id`, rekap `name,nim,id`. `q` opsional ialah substring nama/NIM maksimal 60 karakter. Realtime mereset pencarian/halaman bila hasil perlu dibaca ulang.
- Unggahan hanya multipart untuk audio, satu file per field, maksimum **20.000.000 byte per file**. Batasi body multipart, termasuk overhead, ke 21.000.000 byte untuk satu klip dan 61.000.000 byte untuk tiga klip. Terima audio WAV, WebM, Ogg, MP3, M4A/MP4, AAC, atau FLAC yang dapat didekode, termasuk rekaman browser. Validasi format melalui decoder ber-allowlist, bukan deklarasi MIME saja. `413 AUDIO_TOO_LARGE`, `415 AUDIO_FORMAT_UNSUPPORTED`, dan `422 AUDIO_UNREADABLE` berlaku untuk endpoint audio. Validasi kualitas lengkap memakai aturan UI dalam audit (durasi 2–30 detik, RMS, clipping, estimasi ucapan, dan rentang energi). Dekode mono 16 kHz dengan batas audit. Pendaftaran dan verifikasi memeriksa ulang klip saat submit.
- Endpoint admin memerlukan cookie aktif dan mengembalikan `401 ADMIN_ACCESS_REQUIRED` bila akses hilang. `POST /admin/access` membuka akses tanpa cookie, dan `DELETE /admin/access` dapat diulang tanpa cookie. Mutasi admin memeriksa `Origin` yang cocok dengan origin API atau daftar `FRONTEND_ORIGINS`, dengan `403 ORIGIN_FORBIDDEN` untuk origin yang ditolak. Mutasi melalui HTTP hanya diterima bila host API adalah loopback. Respons data dan admin memakai `Cache-Control: no-store`.

### Retry dan operasi tulis

Pendaftaran, verifikasi, pembuatan sesi, penutupan sesi, dan koreksi wajib memakai header `Idempotency-Key` berupa UUID per aksi. Bila hilang atau salah, kembalikan `400 IDEMPOTENCY_KEY_REQUIRED` atau `400 IDEMPOTENCY_KEY_INVALID`. Retry timeout, gangguan sementara, atau `409 REQUEST_IN_PROGRESS` menggunakan key dan payload yang sama selama 24 jam. Server mencocokkan hash field kanonis dan byte audio, bukan encoding multipart. Key sama dengan payload berbeda mendapat `409 IDEMPOTENCY_KEY_REUSED`. Terapkan otorisasi sebelum replay admin. Karena kode admin mewakili satu panel yang sama, key operasi admin tetap dapat dipakai setelah membuka kembali panel. Setelah penyimpanan sukses, server mengulang status/body yang sama tanpa menulis ulang. Kegagalan bisnis terminal setelah reservasi juga stabil saat replay. Kegagalan sementara dapat dilanjutkan dengan key sama lewat lease/fence; respons 503 menyatakan keberhasilan belum terkonfirmasi. Key kedaluwarsa yang masih tercatat menghasilkan `409 IDEMPOTENCY_KEY_EXPIRED`. Jaminan replay berakhir setelah 24 jam. UI merekonsiliasi keadaan sebelum membuat aksi baru setelah periode itu. Key baru hanya untuk aksi baru, termasuk klip yang diganti.

GET, ekspor, dan pemeriksaan kualitas dapat diulang tanpa key. Pembukaan dan penguncian panel mengikuti aturan cookie pada endpoint terkait. Untuk mutasi sesi yang terhenti setelah reservasi, ulangi dengan key yang sama setelah lease singkat berakhir. Finalisasi mutasi sesi juga membersihkan operasi sesi kedaluwarsa secara bertahap.

## Publik

### GET /students

Query `q,limit,offset`, tanpa body. **200** mengembalikan daftar `StudentChoice` termasuk hasil kosong. Contoh sukses `{"data":{"items":[{"id":"10000000-0000-4000-8000-000000000001","nim":"2702000001","name":"Budi Santoso"}],"next_offset":null}}`. Contoh gagal **422 VALIDATION_ERROR** untuk `limit=0`.

### POST /audio/quality

Multipart wajib `audio`. **200** mengembalikan `Quality` baik lolos maupun tidak, tanpa inferensi atau penyimpanan permanen. Contoh sukses `{"data":{"accepted":true,"duration_ms":3600,"issues":[]}}`. Contoh kualitas gagal **200** `{"data":{"accepted":false,"duration_ms":900,"issues":["DURATION_OUT_OF_RANGE"]}}`. Contoh galat **422 AUDIO_UNREADABLE** untuk klip rusak, kosong, atau gagal didekode dalam batas waktu. Dekoder yang tidak tersedia mengembalikan **503 SERVICE_UNAVAILABLE**.

### POST /enrollments

Multipart wajib `name,nim,consent_accepted,consent_version,audio_1,audio_2,audio_3` dengan tepat satu file per slot K01–K03. `consent_accepted` adalah literal `true`, versi harus sesuai naskah aktif `demo-v1`. Tampilkan naskah aktif yang sama sebelum pengguna menyetujui. Backend menyimpan salinan naskah aktif dan waktu persetujuan. **201** setelah database commit dan Storage terkonfirmasi, misalnya `{"data":{"student":{"id":"10000000-0000-4000-8000-000000000001","nim":"2702000001","name":"Budi Santoso"},"registered_at":"2026-12-03T01:05:00Z"}}`. Galat **409 NIM_ALREADY_EXISTS**, **422 CONSENT_REQUIRED**, **409 CONSENT_VERSION_MISMATCH**, **422 AUDIO_QUALITY_FAILED** (`details.slots` memuat slot dan isu), atau **503 ENROLLMENT_UNAVAILABLE** untuk pemrosesan atau penyimpanan yang belum terkonfirmasi. Contoh gagal **409 NIM_ALREADY_EXISTS** untuk NIM yang sudah terdaftar. Gunakan aturan idempotensi umum.

> Saya setuju profil suara saya digunakan untuk verifikasi kehadiran pada demo VoiceAttend. Saya setuju tiga rekaman suara saya disimpan di penyimpanan privat selama proyek demo untuk eksperimen model.

### GET /sessions

Query `status` opsional (`scheduled|active|closed`), `limit,offset`, tanpa body. **200** mengembalikan `{items:Session[],next_offset,server_now}`. Contoh sukses `{"data":{"items":[],"next_offset":null,"server_now":"2026-12-03T00:50:00Z"}}` bila filter aktif kosong. Contoh gagal **422 VALIDATION_ERROR** untuk `status=open`.

### GET /sessions/{session_id}

Tanpa body. **200** mengembalikan `{session:Session,server_now}`. Contoh sukses `{"data":{"session":{"id":"20000000-0000-4000-8000-000000000001","meeting_number":1,"session_date":"2026-12-03","starts_at":"2026-12-03T01:00:00Z","ends_at":"2026-12-03T03:00:00Z","effective_end":"2026-12-03T03:00:00Z","status":"active"},"server_now":"2026-12-03T01:10:00Z"}}`. Contoh gagal **404 SESSION_NOT_FOUND** untuk UUID sesi yang tidak ada.

### POST /sessions/{session_id}/verifications

Multipart wajib `student_id` UUID dan `audio`. Setelah upload lengkap, backend menerima percobaan hanya bila sesi aktif dan mahasiswa terdaftar. Waktu penerimaan memakai jam PostgreSQL dan diurutkan dengan penutupan sesi serta pendaftaran mahasiswa. Percobaan yang diterima tepat waktu boleh selesai setelah penutupan. Retry dengan key dan payload yang sama dapat melanjutkan percobaan yang sudah diterima server, termasuk setelah sesi tutup. Jika percobaan awal belum melewati admission, retry tetap harus memenuhi syarat sesi aktif. Gunakan aturan idempotensi umum.

**200** mengembalikan `{attempt_id,quality,model_result,attendance_state,attendance_recorded_at}`. `model_result` adalah `HADIR|ULANGI|TOLAK|null`. `attendance_state` adalah `saved|already_recorded|not_recorded`. Waktu catatan hanya terisi untuk `saved` dan `already_recorded`.

- Contoh sukses dengan penyimpanan `{"data":{"attempt_id":"30000000-0000-4000-8000-000000000001","quality":{"accepted":true,"duration_ms":3600,"issues":[]},"model_result":"HADIR","attendance_state":"saved","attendance_recorded_at":"2026-12-03T01:10:10Z"}}`.
- Contoh kualitas gagal **200** memakai `quality.accepted:false`, `model_result:null`, `attendance_state:"not_recorded"`, dan `attendance_recorded_at:null`. Contoh model menolak **200** memakai `quality.accepted:true`, `model_result:"TOLAK"`, dan `attendance_state:"not_recorded"`. Untuk `ULANGI`, rekam klip baru.
- Jika keputusan model `HADIR` dan catatan sudah ada, laporkan `already_recorded` dengan waktu catatan yang ada, tanpa menyatakan status akhir catatan admin. Untuk kegagalan simpan atau inferensi gunakan **503 VERIFICATION_UNAVAILABLE** tanpa konfirmasi hadir. Galat domain lain **404 SESSION_NOT_FOUND**, **404 STUDENT_NOT_FOUND**, dan **409 SESSION_NOT_ACTIVE**. Contoh gagal **409 SESSION_NOT_ACTIVE** bila upload selesai setelah sesi tutup. Permintaan yang gagal sebelum admission tidak membuat catatan percobaan. Setelah admission, backend menyimpan metadata percobaan. Audio tidak disimpan di Storage dan file dekode sementara dihapus, termasuk saat pemrosesan gagal.

Cosine similarity memakai embedding ECAPA-TDNN 192 dimensi, profil ternormalisasi, dan seluruh profil terdaftar sebagai kelompok pembanding. Pakai skor presisi sebelum pembulatan. Skor klaim <0,20 menghasilkan `TOLAK`. Skor <0,30 atau margin terhadap pesaing terbaik <0,05 menghasilkan `ULANGI`. Selain itu `HADIR`. Margin bawaan 1,0 bila tanpa pesaing. API publik tidak memuat skor, nama pesaing, rekaman, atau embedding. [Baseline model](model-audit.md)

### POST /admin/access

Publik. JSON `{code}`, string 1–128 karakter. Validasi terhadap kode server. **200** mengembalikan `{"data":{"active":true,"expires_at":"2026-12-03T09:00:00Z"}}` dan `Set-Cookie` untuk `va_admin`, token sesi acak `HttpOnly; Secure; SameSite=Strict; Path=/api/v1/admin`, kedaluwarsa absolut 8 jam. Untuk HTTP loopback lokal, cookie diterbitkan tanpa atribut `Secure`. Gunakan **503 SERVICE_UNAVAILABLE** bila `ADMIN_CODE` kosong atau sesi belum dapat disimpan. Gunakan **429 TOO_MANY_ATTEMPTS** dengan `Retry-After` saat mencapai batas percobaan. `401 INVALID_ADMIN_CODE` untuk kode keliru, **422 VALIDATION_ERROR** untuk kode kosong. Dengan kode benar dan cookie masih aktif, pakai ulang sesi itu tanpa memperpanjang TTL. Jika respons hilang dan cookie belum diterima, retry dapat menerbitkan token baru. Sesi yang tidak diterima akan kedaluwarsa. Tidak ada key terpisah untuk pembukaan akses.

### GET /health

Publik, tanpa body. **200** `{"data":{"status":"ok","details":{"database":"ready","storage":"ready","model":"not_checked"}}}` hanya jika login backend lolos pemeriksaan, versi migration wajib ditemukan, dan Storage melaporkan bucket `enrollment-audio` privat. Selain itu gunakan **503 SERVICE_UNAVAILABLE** dengan status di `error.details`. Status database adalah `ready|not_configured|unavailable|invalid_role|access_denied|migration_missing`. Status Storage adalah `ready|not_configured|unavailable|bucket_missing|bucket_public`. Status model adalah `not_checked|loading|unavailable|ready`. Jika model dikonfigurasi, HTTP 200 juga memerlukan status model `ready`. Pemeriksaan kualitas audio tidak bergantung pada status model. Respons tidak mengandung kredensial atau pesan galat upstream.

### GET /health/live

Publik, tanpa body. **200** `{"data":{"status":"ok"}}` saat proses API merespons. Endpoint ini tidak menguji database, Storage, atau model.

### GET /events

Publik, tanpa body. **200** `text/event-stream` dengan contoh di bagian Realtime. Contoh gagal **503 REALTIME_UNAVAILABLE** bila kanal backend belum siap.

## Admin

### GET /admin/access

Tanpa body. **200** `{"data":{"active":true,"expires_at":"2026-12-03T09:00:00Z"}}` untuk cookie yang valid. Contoh gagal **401 ADMIN_ACCESS_REQUIRED** untuk sesi kedaluwarsa. GET tidak memperpanjang sesi.

### DELETE /admin/access

**Kunci panel**, tanpa body. Cabut sesi server saat cookie valid dan kedaluwarsakan cookie melalui `Set-Cookie` dengan nama, path dan atribut yang sama serta `Max-Age=0`. **204** tanpa body, termasuk bila sesi sudah dicabut atau cookie tidak ada. Contoh gagal **503 SERVICE_UNAVAILABLE** bila pencabutan belum terkonfirmasi. Retry dengan cookie yang sama. UI tetap menutup tampilan admin, tetapi tidak mengonfirmasi pencabutan server sampai berhasil.

Panel dosen membaca daftar dan detail sesi melalui `GET /sessions` dan `GET /sessions/{session_id}` dengan proyeksi publik.

### POST /admin/sessions

JSON `{meeting_number,session_date,start_time,end_time}`. Nomor pertemuan integer positif sesuai rentang PostgreSQL integer. Tanggal valid, jam WIB `HH:mm`, selesai setelah mulai pada hari yang sama, mulai di masa depan. Nomor pertemuan unik per tanggal. **201** mengembalikan `{session:Session,server_now}` dengan status `scheduled`. Misalnya pertemuan 1, tanggal `2026-12-03` jam `08:00` sampai `10:00` menghasilkan `starts_at:"2026-12-03T01:00:00Z"` dan `ends_at:"2026-12-03T03:00:00Z"`. Contoh gagal **409 SESSION_ALREADY_EXISTS** untuk tanggal dan nomor yang sama. Jam tidak sah atau mulai pada/sebelum waktu server mendapat **422 VALIDATION_ERROR**. Gunakan aturan idempotensi umum.

### POST /admin/sessions/{session_id}/close

JSON `{}`. Tutup hanya sesi aktif dengan waktu database. **200** mengembalikan `{session:Session,server_now}` dengan status `closed` dan `effective_end` waktu penutupan. Contoh gagal **409 SESSION_NOT_STARTED** untuk sesi terjadwal. UUID asing mendapat **404 SESSION_NOT_FOUND**. Sesi yang sudah selesai mengembalikan keadaan tertutup yang ada tanpa mengubah batas. Gunakan aturan idempotensi umum.

### GET /admin/sessions/{session_id}/report

Query `q,limit,offset`, tanpa body. **200** mengembalikan `{session:Session,items:ReportRow[],next_offset,server_now}`. Contoh baris sukses `{"student":{"id":"10000000-0000-4000-8000-000000000001","nim":"2702000001","name":"Budi Santoso"},"attendance":{"status":"BELUM_HADIR","recorded_at":null,"source":null}}`. Sesi terjadwal mengembalikan daftar kosong. Rekap tidak menyertakan jumlah ringkasan atau filter status. Contoh gagal **404 SESSION_NOT_FOUND**.

### GET /admin/sessions/{session_id}/report/{student_id}

Tanpa body. **200** mengembalikan `{row:ReportRow,attempts:Attempt[],corrections:Correction[]}` dengan maksimal 20 entri terakhir di masing-masing daftar terbaru dahulu (seri diputuskan oleh ID). Contoh sukses untuk peserta yang belum pernah mencoba `{"data":{"row":{"student":{"id":"10000000-0000-4000-8000-000000000001","nim":"2702000001","name":"Budi Santoso"},"attendance":{"status":"BELUM_HADIR","recorded_at":null,"source":null}},"attempts":[],"corrections":[]}}`. Contoh gagal **404 PARTICIPANT_NOT_FOUND** bila mahasiswa tidak termasuk peserta sesi. Sesi asing mendapatkan **404 SESSION_NOT_FOUND**.

### POST /admin/sessions/{session_id}/report/{student_id}/corrections

JSON `{status,reason}`. `status` adalah `HADIR|TIDAK_HADIR`, alasan 1–500 karakter setelah trim. Hanya untuk peserta sesi aktif atau tertutup. Sesi terjadwal ditolak dengan **409 SESSION_NOT_STARTED**. Bisa membuat catatan untuk peserta **Belum hadir**. Koreksi eksplisit ke status yang sama tetap menyimpan alasan dan audit dengan nilai sebelum/sesudah yang sama serta menetapkan sumber `manual`. Replay dengan key dan payload yang sama mengembalikan respons dan ID audit identik. **201** `{attendance:Attendance,correction:Correction}`, misalnya `attendance.status:"HADIR"`, `attendance.source:"manual"`, `correction.previous_status:null`, `correction.new_status:"HADIR"` setelah kehadiran dikonfirmasi dosen. Contoh gagal **422 VALIDATION_ERROR** dengan `details.field:"reason"` untuk alasan kosong. Sesi atau peserta asing mendapat **404 SESSION_NOT_FOUND** atau **404 PARTICIPANT_NOT_FOUND**. Gunakan aturan idempotensi umum.

### GET /admin/sessions/{session_id}/report.csv

Tanpa query atau body. **200** `text/csv; charset=utf-8` dan `Content-Disposition: attachment`. Seluruh peserta sesi, urutan sama dengan rekap, tanpa filter/paginasi. Kolom `nim,nama,status,waktu_wib,sumber`; waktu/sumber kosong bila belum ada catatan. CSV memakai UTF-8 dengan BOM, quoting CSV standar, dan waktu ISO 8601 dengan offset WIB. Nama yang berpotensi dibaca sebagai formula diberi awalan apostrof untuk ekspor. NIM tetap berisi digit asli termasuk nol awal. Untuk Excel, impor kolom NIM dengan tipe **Text**. Contoh sukses memiliki baris `2702000001,Budi Santoso,BELUM_HADIR,,`; sesi terjadwal menghasilkan header saja. Contoh gagal **404 SESSION_NOT_FOUND** dalam JSON.

### GET /admin/events

Tanpa body. **200** `text/event-stream`, contoh di bawah. Contoh gagal **401 ADMIN_ACCESS_REQUIRED** bila cookie telah kedaluwarsa. Gunakan **503 REALTIME_UNAVAILABLE** saat kanal backend belum siap.

## Realtime dengan Server-Sent Events (SSE)

Stream publik mengirim `students.changed`, `sessions.changed`, dan `sync`. Stream admin mengirim `sessions.changed`, `report.changed`, `sync`, dan `admin.locked`. Setiap event berupa JSON minimal. `report.changed` membawa hanya `session_id` yang perlu di-refetch. Contoh frame sukses publik dan admin:

```text
event: students.changed
data: {}

event: report.changed
data: {"session_id":"20000000-0000-4000-8000-000000000001"}
```

Kirim `retry: 2000` dan `sync` dengan `{server_now}` saat sambungan siap. Kirim `sync` setiap 30 detik sebagai heartbeat dan fallback refetch. `students.changed` dan `sessions.changed` membawa `{}`. Backend memeriksa batas mulai dan selesai dengan jam PostgreSQL sekitar setiap 2 detik dan mengirim `sessions.changed` ketika batas terlewati. Beberapa perubahan dapat digabung menjadi satu sinyal. Payload tidak memuat isi rekap, data pribadi, atau data biometrik.

Mutasi mengantrekan `NOTIFY` dalam transaksi yang sama. PostgreSQL merilisnya setelah commit. Bila listener terputus, backend menutup stream dan sambungan baru menerima `sync` untuk refetch. Setiap proses menerima hingga 32 stream. Server menutup stream saat antrean lokal 16 frame penuh. Event tidak disimpan untuk replay dan tidak memakai `Last-Event-ID`. Sesi admin diperiksa sebelum event dan heartbeat. Jika sesi kedaluwarsa atau dicabut, backend mengirim `admin.locked` dengan `{}` sebelum menutup stream apabila sambungan masih dapat ditulis. [Integrasi frontend](frontend-integration.md)
