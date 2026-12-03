# Desain database VoiceAttend

Supabase PostgreSQL menyimpan data aplikasi. **R.501** dan **Deep Learning** adalah nilai tetap pada konfigurasi aplikasi dan tampilan. Tanggal sesi diturunkan dari waktu mulai dalam WIB untuk validasi dan penyimpanan; tidak ada entitas kelas atau mata kuliah.

## ERD

```mermaid
erDiagram
    STUDENTS ||--|| VOICE_PROFILES : memiliki
    STUDENTS ||--|{ ENROLLMENT_RECORDINGS : memiliki_tiga
    STUDENTS ||--o{ VERIFICATION_ATTEMPTS : melakukan
    SESSIONS ||--o{ VERIFICATION_ATTEMPTS : menerima
    STUDENTS ||--o{ ATTENDANCE : memperoleh
    SESSIONS ||--o{ ATTENDANCE : memiliki
    ATTENDANCE ||--o{ ATTENDANCE_CORRECTIONS : dikoreksi
    ADMIN_SESSIONS ||--o{ ATTENDANCE_CORRECTIONS : mencatat
    ADMIN_SESSIONS o|--o{ SESSIONS : menutup
    API_OPERATIONS ||--o| VERIFICATION_ATTEMPTS : menduplikasi_aman
    API_OPERATIONS ||--o{ ENROLLMENT_RECORDINGS : menghasilkan
```

Peserta sesi adalah relasi turunan antara `students` dan `sessions`. Aturan penentuannya dijelaskan di bawah.

## Tabel dan constraint

Kolom wajib terisi kecuali disebut nullable. Semua PK UUID dibuat backend. Semua waktu absolut bertipe `timestamptz`. FK domain memakai `RESTRICT` saat penghapusan, karena MVP tidak memiliki alur hapus data.

| Tabel | Kolom, tipe, dan constraint |
| --- | --- |
| `students` | `id uuid PK`, `nim text UNIQUE` (tepat 10 digit ASCII, nol depan dipertahankan), `name text` (1–60 karakter setelah trim), `registered_at timestamptz`, `consent_at timestamptz`, `consent_version text` (versi naskah persetujuan), `consent_text text` (salinan naskah yang disetujui). Hanya persetujuan afirmatif menghasilkan baris. |
| `voice_profiles` | `student_id uuid PK/FK students`, `embedding real[]` (satu dimensi, 192 elemen, semua non-null dan hingga, validasi norma L2 di layanan), `model_revision text`, `pipeline_version text`, `created_at timestamptz`. Satu profil per mahasiswa. Pemindaian semua profil mencukupi untuk demo dan mempertahankan pembandingan terhadap semua profil. |
| `enrollment_recordings` | `student_id uuid FK students`, `slot smallint` (1–3), PK `(student_id, slot)`, `operation_id uuid FK api_operations`, `object_key text UNIQUE` dalam bucket privat `enrollment-audio`, `media_type text`, `byte_size int` (>0), `duration_ms int` (2000–30000), `sha256 text` (64 digit heksadesimal), `created_at timestamptz`. Transaksi final mensyaratkan satu profil dan tepat tiga slot. Batasi penulisan ke jalur finalisasi ini. |
| `sessions` | `id uuid PK`, `meeting_number integer` (>0), `session_date date`, `starts_at timestamptz`, `ends_at timestamptz`, `closed_at timestamptz nullable`, `closed_by uuid FK admin_sessions nullable`, `created_at timestamptz`. `UNIQUE(session_date, meeting_number)`. Tanggal mulai dan selesai sama dengan `session_date` dalam WIB. Syarat `starts_at < ends_at` dan bila ditutup manual, `starts_at <= closed_at < ends_at`. `closed_at` dan `closed_by` terisi berpasangan. Status aktif dihitung. |
| `verification_attempts` | `id uuid PK`, `operation_id uuid UNIQUE FK api_operations`, `session_id uuid FK sessions`, `student_id uuid FK students`, `submitted_at timestamptz`, `finished_at timestamptz nullable`, `state text` (`pending`, `quality_rejected`, `decided`, `failed`), `quality_passed boolean nullable`, `model_result text nullable` (`HADIR`, `ULANGI`, `TOLAK`), `claim_score double precision nullable`, `margin double precision nullable`, `reason_code text nullable`, `duration_ms int nullable`. Status `decided` mensyaratkan kualitas lolos, hasil model, dan waktu selesai. Status `quality_rejected` mensyaratkan kualitas gagal dan tanpa hasil model. Status `failed` menyimpan kode kegagalan tanpa hasil model yang terkonfirmasi. Tidak ada audio, lokasi audio, atau embedding absensi di tabel ini. |
| `attendance` | `session_id uuid FK sessions`, `student_id uuid FK students`, PK `(session_id, student_id)`, `status text` (`HADIR`, `TIDAK_HADIR`), `source text` (`voice`, `manual`), `recorded_at timestamptz`, `updated_at timestamptz`. Keputusan otomatis hanya menyisipkan `HADIR` bila baris belum ada. **Belum hadir** berarti belum ada baris dan ditampilkan melalui left join. |
| `attendance_corrections` | `id uuid PK`, `session_id uuid`, `student_id uuid`, FK gabungan ke `attendance`, `admin_session_id uuid FK admin_sessions`, `previous_status text nullable`, `new_status text`, `reason text` (1–500 karakter setelah trim), `created_at timestamptz`. Status sebelum/sesudah mengikuti enum kehadiran. Null untuk status sebelumnya berarti belum ada catatan. Koreksi dan audit ditulis dalam satu transaksi. |
| `admin_sessions` | `id uuid PK`, `token_hash bytea UNIQUE`, `created_at timestamptz`, `expires_at timestamptz`, `revoked_at timestamptz nullable`. `expires_at > created_at`. Cookie membawa token acak. Kode admin berasal dari konfigurasi server. |
| `api_operations` | `id uuid PK`, `scope text` (nama operasi dan kelas akses publik/admin), `key uuid`, `request_hash bytea`, `state text` (`running`, `retryable`, `done`), `lease_until timestamptz nullable`, `fence bigint` (>0), `http_status smallint nullable`, `response_body jsonb nullable`, `created_at timestamptz`, `expires_at timestamptz`, `cleanup_pending boolean`, `cleanup_keys text[]` (default kosong). `UNIQUE(scope,key)`. Baris selesai memuat respons JSON aman. Setelah 24 jam hapus cache respons atau hapus baris bila tidak direferensikan dan cleanup selesai. Baris yang masih direferensikan tetap menyimpan identitas key tanpa cache respons. Jangan menyimpan audio atau cookie di tabel ini. |

Index tambahan: `students(registered_at,id)` untuk peserta, `sessions(starts_at)` dan `sessions(ends_at)` untuk batas jadwal, `verification_attempts(session_id,student_id,submitted_at DESC)` untuk detail panel, `attendance_corrections(session_id,student_id,created_at DESC)` untuk riwayat, `admin_sessions(expires_at)`, serta index parsial `api_operations(lease_until)` untuk operasi berjalan dan `api_operations(created_at)` untuk cleanup tertunda. PK dan UNIQUE menyediakan index untuk keunikan NIM, pasangan kehadiran, dan pencarian operasi. Untuk ukuran demo, pencarian substring nama/NIM dapat memakai pemindaian dan paginasi.

## Waktu, peserta, dan konkurensi

- PostgreSQL menjadi sumber waktu. Backend membaca waktu aktual database setelah memperoleh lock transaksi (`clock_timestamp()`), menyimpan instan absolut, dan mengembalikan ISO 8601 UTC. UI menampilkan `Asia/Jakarta`. Sesi dibuka otomatis pada `starts_at` dan berakhir pada `effective_end = min(ends_at, closed_at bila ada)`. Interval aktif adalah **[mulai, akhir efektif)**. Tepat pada akhir, sesi tertutup. Penutupan manual hanya untuk sesi aktif, tanpa buka ulang. Sesi terjadwal harus dibuat sebelum waktu mulainya dan boleh memiliki jadwal beririsan karena pengguna memilih sesi secara eksplisit.
- Untuk sesi yang sudah dibuka, peserta diperoleh dari `registered_at <= waktu_snapshot AND registered_at < effective_end`. Sesi terjadwal belum memiliki peserta sesi. Rekap dan CSV memakai waktu snapshot database yang sama dengan status sesi dalam masing-masing pembacaan. Setelah sesi selesai, batas efektif tetap. Pendaftaran sesudah batas tidak dapat menambahkan baris pada rekap lama. Seluruh peserta yang memenuhi syarat muncul, termasuk yang belum memiliki catatan kehadiran.
- Gunakan satu advisory lock transaksi singkat untuk finalisasi pendaftaran, penutupan manual, dan penerimaan percobaan. Ini mengurutkan penetapan `registered_at`, `closed_at`, dan `submitted_at` pada batas yang sama. Pendaftaran dinilai pada saat seluruh objek sudah tersedia dan timestamp finalisasi diambil dalam transaksi yang berhasil. Upload, dekode dan inferensi berjalan di luar lock.
- Verifikasi diterima ketika seluruh unggahan sudah diterima dan transaksi admission melihat sesi aktif serta mahasiswa terdaftar. Percobaan yang diterima sebelum batas boleh menyelesaikan inferensi dan mencatat hasil setelah sesi ditutup. Peserta tetap sama. Rekap dan CSV mencerminkan keadaan saat dibaca, sehingga percobaan yang sah dan masih berjalan atau koreksi dosen bisa mengubah status, termasuk setelah penutupan.
- Pada hasil otomatis, finalisasi percobaan, penyisipan kehadiran, dan hasil idempotensi berhasil atomik. Jika catatan sudah ada, hasil model tetap dicatat dan status yang ada tidak ditimpa. Koreksi admin boleh membuat atau mengubah catatan peserta valid pada sesi aktif atau tertutup. Untuk koreksi dan penyimpanan otomatis, serialisasi berdasarkan pasangan sesi/mahasiswa dan baca status saat lock dipegang sebelum menulis audit. Catatan yang sudah dikoreksi manual tetap berlaku ketika hasil suara datang belakangan.

## Pendaftaran dan siklus hidup audio

1. Reservasi operasi idempoten, cek NIM, validasi persetujuan dan ketiga klip, lalu bentuk voiceprint sesuai [baseline audit](model-audit.md). Kunci model `speechbrain/spkrec-ecapa-voxceleb` ke revisi audit `0f99f2d0ebe89ac095bcc5903c4dd8f72b367286` dan catat versi pipeline. Gunakan prefix acak per percobaan pemrosesan (`operation_id/fence/`), tanpa nama atau NIM, dan catat ketiga calon key sebelum mengunggah. Unggah objek secara privat dan verifikasi hasil setiap upload.
2. Setelah semua objek tersedia, satu transaksi PostgreSQL menulis mahasiswa, consent, voiceprint, tepat tiga metadata, dan respons sukses operasi. Konflik NIM ditentukan oleh UNIQUE. Hanya transaksi yang masih memegang fence terbaru boleh finalisasi. Notifikasi perubahan daftar dikirim setelah commit.
3. Storage dan PostgreSQL punya batas transaksi terpisah. Pada kegagalan, bersihkan hanya key dari percobaan gagal yang tidak direferensikan. Bila hasil commit belum diketahui, baca status operasi dan referensi objek lebih dulu. Jangan menghapus file operasi yang sudah sukses. Jika penghapusan gagal atau worker berhenti, gunakan daftar cleanup yang sudah tercatat dan ulangi. Cleanup worker memeriksa lease/fence, menandai eksekusi kedaluwarsa, dan menyapu kembali objek tak direferensikan setelah upload yang terlambat selesai. Simpan penanda cleanup sampai konfirmasi penghapusan. Rekaman pendaftaran sukses dipertahankan selama proyek.
4. Upload pemeriksaan kualitas dan absensi tinggal di area sementara privat server. Hapus pada semua jalur selesai, gagal, atau dibatalkan, termasuk hasil replay dan penolakan validasi. Gunakan cleanup startup/berkala untuk file proses yang terputus, dengan lease agar tidak menghapus file aktif. Jika crash meninggalkan attempt pending, tandai gagal saat lease kedaluwarsa dan izinkan payload yang sama melanjutkan sebagai satu percobaan jika masih dalam jendela retry. Gunakan timestamp penerimaan awal, jangan membuat attempt kedua, dan jangan lanjutkan bila sudah ada respons terminal.

## Akses

- Browser mengakses API server. Tabel aplikasi tidak memberi akses langsung ke role publik/anon Supabase. Jalankan query dengan peran backend terpisah, batasi grant pada tabel yang diperlukan, dan gunakan RLS deny-by-default bila skema terekspos melalui Data API.
- Publik mendapat proyeksi pilihan mahasiswa dan metadata sesi, serta hasil permintaan verifikasinya sendiri. Rekap, koreksi, riwayat percobaan, CSV, dan data admin hanya lewat API yang memvalidasi cookie aktif. Tidak ada endpoint browser untuk embedding, persetujuan tersimpan, file pendaftaran, atau kredensial Storage.
- Bucket `enrollment-audio` privat dengan baca/tulis untuk backend, tanpa listing publik atau URL audio di API MVP. Audio absensi tidak disimpan di bucket.
