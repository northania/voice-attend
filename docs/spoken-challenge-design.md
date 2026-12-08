# Desain spoken challenge VoiceAttend

Status **rancangan tahap 2**. Endpoint, field, status, dan tabel baru di bawah adalah usulan untuk tahap implementasi. Kontrak yang aktif tetap mengacu ke [API saat ini](api-contract.md), [database saat ini](database.md), dan [integrasi frontend](frontend-integration.md).

Rancangan berangkat dari eksperimen STT pada commit `b9f51a0f7f93a34b0d6c1669b7fc9a2a1d77384c` dan [hasil manual pengguna](stt-experiment.md#hasil-manual-yang-dilaporkan-pengguna). Saat ini verifikasi sudah menerima `student_id` dan `audio`, mencatat penerimaan setelah upload, dan memakai operasi idempoten yang dapat dilanjutkan. Form absensi masih meminta enam angka bebas. Jalur ECAPA yang aktif tetap mengikuti [audit model baseline](model-audit.md).

## Invarian

- Identitas tetap berasal dari daftar mahasiswa terdaftar. Backend menerbitkan kode acak kriptografis sebagai string enam digit, termasuk kemungkinan nol awal, dan mengikatnya pada `student_id` dan `session_id`. Nilai kode boleh kebetulan sama di dua issuance. Identitas challenge ditentukan oleh ID dan pasangan terikatnya.
- Penerbitan dan admission hanya untuk sesi aktif dan peserta yang memenuhi aturan yang sudah ada. Gunakan jam PostgreSQL. Waktu submit berakhir pada batas eksklusif yang lebih awal dari dua menit sejak terbit dan akhir efektif sesi. Tutup manual dapat memajukan batas itu. Admission terjadi setelah upload lengkap; mulai upload sebelum batas belum cukup.
- Penyimpanan kehadiran otomatis mensyaratkan kualitas lolos, enam digit hasil ekstraksi sama persis dengan kode terbitan, dan hasil speaker verification `HADIR`. Kalimat pembuka hanya panduan. Kode yang diharapkan hanya masuk pembanding setelah transkripsi dan ekstraksi. Tidak ada prompt berdasarkan jawaban, fuzzy match, koreksi atau pemotongan digit, maupun fallback speaker-only.
- Enrollment, voiceprint lama, threshold ECAPA, aturan satu kehadiran per peserta/sesi, dan prioritas koreksi dosen tetap. Audio absensi hanya sementara dan tidak diunggah ke Storage. Transkrip utuh tidak disimpan secara default.

## Rencana kontrak HTTP

### Penerbitan

Usulan `POST /api/v1/sessions/{session_id}/spoken-challenges`. Gunakan JSON dengan `student_id` (UUID dari pemilih peserta), path `session_id` (UUID), dan `Idempotency-Key` untuk aksi penerbitan. Tetap publik seperti pemilih identitas. Contoh respons **201** sintetis:

```json
{
  "data": {
    "challenge_id": "40000000-0000-4000-8000-000000000001",
    "code": "012345",
    "expires_at": "2099-04-01T01:12:00Z",
    "server_now": "2099-04-01T01:10:00Z"
  }
}
```

Gunakan `Cache-Control: no-store`. Kode hanya dikirim pada respons penerbitan dan replay penerbitan. `server_now` pada replay berasal dari penerbitan awal. UI memperbarui selisih jam dari respons GET sesi yang segar bila diperlukan. Batas yang ditampilkan juga mengikuti `effective_end` terbaru bila sesi ditutup.

Jika hasil penerbitan belum diketahui, ulangi key dan JSON yang sama. Replay mengembalikan **challenge, kode, dan timestamp awal yang sama**, meski sudah diklaim, diganti, atau kedaluwarsa. Replay tidak menghidupkan ulang challenge tersebut. Respons yang sudah kedaluwarsa berarti pengguna perlu memilih aksi penerbitan baru dengan key baru. Jendela replay yang diusulkan tetap 24 jam sejak reservasi seperti operasi saat ini.

Gunakan validasi JSON/UUID dan keluarga galat idempotensi yang berlaku. Sesi tidak ditemukan tetap `404 SESSION_NOT_FOUND`, peserta tidak memenuhi syarat tetap `404 STUDENT_NOT_FOUND` sesuai admission sekarang, dan sesi tidak aktif mendapat `409 SESSION_NOT_ACTIVE`. Penerbitan baru ketika STT belum tersedia mendapat usulan `503 STT_UNAVAILABLE`. Cari replay penerbitan yang sudah commit sebelum menerapkan gate readiness pada penerbitan baru.

### Submit verifikasi

Perluas endpoint `POST /api/v1/sessions/{session_id}/verifications` yang sama. Tetap multipart wajib dengan `student_id` dan file `audio`, ditambah `challenge_id` UUID sebagai field teks wajib. Jangan minta klien mengirim kode yang ditampilkan atau transkrip. Gunakan key submit yang berbeda dari key penerbitan. Fingerprint submit mencakup `session_id`, `student_id`, `challenge_id`, dan byte audio, terlepas dari boundary multipart.

| Situasi | Respons usulan dan tindakan klien |
| --- | --- |
| Challenge hilang dari multipart, UUID atau field salah | `422 VALIDATION_ERROR`, termasuk detail field `challenge_id` bila sesuai. Tidak ada admission. |
| Challenge tidak dikenal atau terikat ke pasangan lain | `404 CHALLENGE_NOT_FOUND` dengan respons yang sama untuk kedua kasus. Tidak ada admission. |
| Challenge belum diklaim dan waktu sudah habis | `409 CHALLENGE_EXPIRED`. Pilih challenge baru dan rekam ulang. Sesi yang sudah tidak aktif tetap dapat ditolak sebagai `SESSION_NOT_ACTIVE`. |
| Challenge sudah diganti atau diklaim operasi lain | `409 CHALLENGE_SUPERSEDED` atau `409 CHALLENGE_ALREADY_CLAIMED`. Jangan mencoba kembali dengan key baru untuk challenge itu. |
| Operasi yang sama masih berjalan | `409 REQUEST_IN_PROGRESS` dengan `Retry-After` bila ada. Ulangi key, challenge, dan byte audio yang sama. |
| STT sibuk atau tidak bisa dipakai | `503 STT_BUSY` atau `503 STT_UNAVAILABLE`. Gunakan retry identik, termasuk setelah batas submit jika sudah diadmit. Tidak ditampilkan sebagai kode salah atau speaker ditolak. |
| Evaluasi selesai, termasuk kualitas, kode atau speaker gagal | `200` dengan hasil tahap dan status penyimpanan. Evaluasi selesai adalah hasil terminal. Jika perlu rekam ulang, buat challenge dan key baru. |

Shape usulan memperluas `quality`, `model_result`, `attendance_state`, dan `attendance_recorded_at` yang sudah dikenal dengan `code_check` (`not_run|matched|mismatch|unreadable`). `mismatch` berarti ekstraksi valid persis enam digit dengan nilai berbeda. `unreadable` berarti tidak ada satu kode enam digit yang dapat diekstrak. `model_result` hanya berisi keputusan ECAPA yang benar-benar dijalankan, atau `null` bila belum dijalankan. Galat infrastruktur tetap respons galat retryable. Contoh sintetis untuk urutan pemeriksaan yang dipilih (kualitas → STT/kode → speaker):

```json
{
  "data": {
    "attempt_id": "30000000-0000-4000-8000-000000000001",
    "quality": {"accepted": true, "duration_ms": 3000, "issues": []},
    "code_check": "mismatch",
    "model_result": null,
    "attendance_state": "not_recorded",
    "attendance_recorded_at": null
  }
}
```

Hasil `saved` hanya setelah commit catatan baru. `already_recorded` tetap hanya mengonfirmasi catatan yang sudah ada dan waktunya. Status terakhir catatan tersebut tersedia di rekap admin.

## State, idempotensi, dan transaksi

| State | Arti dan transisi |
| --- | --- |
| `issued` | Tersedia untuk satu admission selama sesi aktif dan sebelum batas waktu. |
| `superseded` | Penerbitan baru untuk pasangan yang sama mengganti challenge terdahulu yang belum diklaim. |
| `expired` | State efektif berdasarkan jam database atau tutup sesi untuk challenge yang belum diklaim. Dapat diturunkan dari waktu tanpa menunggu job. |
| `claimed` | Terikat permanen pada satu operasi submit saat admission commit. Hasil pemrosesan berada pada attempt dan operasi. Gagal kualitas, mismatch, atau masalah layanan tidak melepaskan claim untuk aksi lain. |

- **Penerbitan atomik.** Scope idempotensi khusus penerbitan mengikat key pada pasangan UUID. Dalam transaksi singkat, kunci operasi lalu kunci timeline sesi yang sudah dipakai oleh tutup sesi. Periksa status dan kelayakan dengan jam database, tandai issuance lama yang belum diklaim sebagai `superseded`, tulis challenge baru, dan simpan hasil penerbitan untuk replay dalam commit yang sama. Replay tidak menyentuh challenge lain. Dua penerbitan dengan key berbeda diurutkan menurut transaksi database. Penerbitan kedua tidak mengubah challenge yang sudah `claimed`.
- **Admission atomik.** Scope submit challenge terpisah dari penerbitan dan jalur verifikasi lama. Dengan lock operasi → timeline sesi → baris challenge, periksa fingerprint dan pasangan, jam serta state, lalu klaim challenge dan tulis attempt dengan timestamp admission dalam satu transaksi. Gunakan keunikan relasi challenge–attempt dan write bersyarat pada state `issued`. Dua key berbeda yang bersaing tidak bisa mengklaim challenge yang sama. Jika tutup sesi atau penerbitan pengganti menang dulu, submit yang belum diadmit ditolak. Jika admission menang dulu, operasi tetap jalan.
- **Retry terikat pada admission.** Replay selesai atau pemulihan attempt yang sudah ada diperiksa sebelum syarat admission baru. Pada timeout, respons hilang, atau 503, UI mempertahankan key submit, `challenge_id`, pasangan, dan byte audio. Pekerja yang mengulang setelah lease habis mengambil fence baru pada operasi yang sama. Tenggat dua menit berlaku untuk admission pertama. Retry yang sudah diadmit tidak ditolak hanya karena challenge kedaluwarsa, sesi tutup, atau challenge lain terbit. Gunakan jendela operasi yang terpisah, dengan retensi/replay 24 jam yang diusulkan. Batasi tiap eksekusi dan perpanjang lease secara fenced bila perlu berdasarkan hasil benchmark. Setelah jendela operasi habis, rekonsiliasi hasil sebelum memulai aksi baru.
- **Pemrosesan dan finalisasi.** Lepas transaksi sebelum dekode, STT, atau ECAPA. Setelah pemrosesan, kunci operasi dan periksa fence. Untuk kehadiran, gunakan lock pasangan dan aturan konflik yang sudah dipakai bersama koreksi dosen. Commit hasil attempt, status kehadiran (jika memenuhi syarat), dan status/body replay dalam satu transaksi. Publikasikan invalidasi admin `report.changed` melalui notifikasi transaksional setelah perubahan. Pemroses yang kehilangan fence tidak boleh finalisasi. Jika respons commit hilang, retry key yang sama membaca hasil tersimpan dan tidak menambah kehadiran, attempt, atau event perubahan baru.
- **Galat teknis.** Jika STT gagal sementara setelah admission, catat hasil teknis seperlunya dan buat operasi yang sama retryable dengan fence yang sah. Claim tetap milik operasi itu. Bila server belum sempat admission, retry tetap tunduk pada batas waktu submit. UI tidak boleh menyimpulkan dari timeout di sisi klien bahwa admission gagal.

## Rencana database dan data minimum

Tambahkan satu migration baru setelah gate desain terpenuhi. Usulan tabel `spoken_challenges` berisi ID, pasangan UUID dan foreign key, waktu terbit dan batas awal, state tersimpan (`issued|superseded|claimed`), referensi operasi penerbitan unik, serta referensi operasi submit yang nullable dan unik setelah claim. `expired` dapat dihitung dari jam dan sesi. Tambahkan indeks unik parsial untuk satu row `issued` per pasangan. Dalam transaksi penerbitan, keluarkan `issued` yang lama dari indeks lewat transisi state sebelum insert, termasuk bila sudah kedaluwarsa secara efektif. Tambahkan constraint dan FK untuk relasi attempt–challenge, termasuk memastikan pasangan dan operasi pada attempt sesuai dengan claim. Constraint tidak bergantung pada `now()` untuk menentukan validitas timestamp saat admission.

Usulan penyimpanan kode adalah ciphertext terautentikasi dengan key aplikasi di luar database dan ID versi kunci, dengan konteks challenge/pasangan sebagai associated data. Ini memungkinkan kode yang sama dibaca untuk pemeriksaan dan replay penerbitan. Enam digit memiliki ruang tebak kecil sehingga hash biasa tanpa kunci tidak cukup. Simpan referensi replay dan timestamp awal, hindari menulis kode plaintext ke `api_operations.response_body`. Helper yang sekarang menyimpan body langsung perlu adaptasi khusus untuk penerbitan. Tetapkan rotasi dan retensi kunci sebelum rollout. Pertahankan bahan terenkripsi selama jendela replay penerbitan dan selama operasi admitted masih dapat dipulihkan; cleanup tidak boleh menghapus atau mematikan operasi aktif. Pisahkan cleanup dari helper sesi yang menghapus row operasi tanpa referensi.

Attempt baru menyimpan ID challenge internal, outcome ringkas per tahap, alasan terminal/teknis yang terkendali, versi pipeline STT serta timestamp dan durasi yang diperlukan. Rekap admin bisa menampilkan apakah kode cocok dan apakah speaker dijalankan, tanpa kode yang diharapkan, digit hasil ekstraksi, atau transkrip. Tidak perlu menambah payload SSE. Event admin tetap `report.changed` berisi ID sesi. Stream publik tetap tidak memuat aktivitas percobaan atau data challenge. Jangan log body issuance, kode, atau transkrip; kode hanya ada sementara di UI dan di dalam pemrosesan yang membutuhkannya.

Ikuti pola RLS aktif dan dipaksa. Revoke akses publik, `anon`, `authenticated`, dan `service_role` seperti tabel privat existing. Beri `voiceattend_backend` grant minimum untuk baca/tulis dan cleanup yang diperlukan, tanpa akses langsung dari browser. Uji operasi sebagai `voiceattend_app`. Tambah relasi challenge dan outcome dengan kolom nullable untuk baris lama; pertahankan histori tanpa membangkitkan challenge palsu. Status terminal baru seperti `challenge_rejected` mungkin diperlukan karena constraint `decided` sekarang mensyaratkan hasil speaker. Perubahan constraint harus menerima baris lama dan menolak record baru yang melanggar urutan tahap yang disepakati. Uji jalur cleanup operasi yang direferensikan serta grant tabel ledger yang diperlukan untuk readiness.

## Readiness runtime dan salinan audio

- Muat Whisper sekali per proses dengan bobot lokal yang telah diverifikasi dan warm-up terukur di luar event loop. Gunakan executor/worker dan pembatas konkurensi terpisah atau anggaran perangkat yang disepakati bersama ECAPA. Jangan download pada startup. Ungkap status STT tersanitasi `not_configured|loading|ready|unavailable` pada readiness. Kegagalan STT tidak mematikan liveness, kualitas audio, atau panel dosen. Saat challenge wajib, readiness verifikasi gagal tertutup jika STT belum siap; jangan gunakan keputusan speaker saja.
- Warning array non-writable pada uji pengguna ditangani di adapter eksperimen dengan `numpy.array(samples, dtype=numpy.float32, order="C", copy=True)`. Tes memeriksa input yang diterima Whisper melalui mock dan memastikan mutasi salinan tidak mengubah array awal. Jalankan ulang smoke test bobot nyata di laptop untuk mengonfirmasi bahwa warning hilang. Terapkan batas salinan yang sama saat STT diintegrasikan; preprocessing ECAPA tetap.

## Rencana frontend dan rollout

| State UI | Perilaku yang direncanakan |
| --- | --- |
| Memilih identitas/sesi dan memuat challenge | Setelah pilihan valid, buat satu key penerbitan dan tahan tombol selama request. Klik ganda memakai aksi yang sama. Abaikan respons terlambat bila pasangan/generasi pilihan berubah. |
| Countdown, rekaman, pemeriksaan kualitas | Tampilkan enam digit sebagai string. Hitung dari `expires_at` dan perkiraan jam server, dengan batas sesi terbaru. Kalimat pembuka hanya panduan. Precheck kualitas tetap opsional terhadap admission di server. |
| Mengirim dan memproses | Bekukan Blob, key submit, challenge, dan pasangan hingga hasil jelas. Countdown habis atau sesi tutup saat request berlangsung tidak membatalkan operasi yang mungkin sudah diterima. |
| Retry transport atau STT sibuk | Simpan input in-memory. Hormati `Retry-After`; tampilkan hasil belum pasti dan gunakan tuple yang sama. Jangan memperoleh challenge baru diam-diam. |
| Kode salah, tidak terbaca, kualitas gagal, atau speaker meminta rekam ulang | Tampilkan tahap yang benar. Aksi baru memperoleh challenge baru, rekaman baru, dan key baru; jangan kirim ulang audio lama sebagai percobaan baru. |
| Expired/diganti sebelum admission | Beri tahu pengguna sebelum rekam ulang. Penerbitan ulang memakai key terbit baru dan mengganti challenge lama yang belum diklaim untuk pasangan itu. |
| Berganti mahasiswa atau sesi | Lepas challenge dan Blob pilihan sebelumnya. Challenge lama tetap terikat ke pasangan asal dan dapat habis secara alami. Operasi lama yang sudah diterima dapat selesai. Jangan tampilkan hasilnya untuk pilihan baru. |
| Refresh halaman | Jangan mempersistenkan kode, key, atau Blob secara default. Muat ulang pilihan dan minta challenge baru. Penerbitan lama mungkin sudah terjadi dan submit terdahulu mungkin tetap selesai. Jika hasil tidak pasti, jangan mengklaim gagal atau menggandakan kehadiran. Rekonsiliasi lewat rekap admin bila diperlukan. |
| Sukses | Bedakan `saved` dan `already_recorded`; jangan tampilkan catatan baru sebelum konfirmasi. |

Setelah desain disetujui, perbarui [kontrak](api-contract.md) untuk payload, error, masa berlaku, dan contoh retry; [database](database.md) untuk ERD, constraint, RLS dan cleanup; serta [integrasi frontend](frontend-integration.md) untuk state dan cutover. Tahap ini tidak mengubah ketiga dokumen aktif agar rancangan tidak terbaca sebagai kontrak yang sudah tersedia.

Urutan rollout yang diusulkan:

1. Terapkan dan verifikasi migration tambahan yang kompatibel dengan baris lama. Uji grant/RLS dan readiness pada fixture lokal terlebih dahulu.
2. Siapkan bobot STT serta backend baru. Uji backend dan UI baru di lingkungan terisolasi menggunakan mode challenge wajib sebelum aktivasi produksi.
3. Saat cutover, hentikan penerimaan verifikasi lama dan drain pekerjaan yang sudah diterima. Pastikan instance lama tidak lagi dapat menerima request. Aktifkan backend dengan `challenge_id` wajib tanpa pengecualian untuk klien lama. Gunakan scope baru agar replay atau reservasi lama tidak membuat penulisan baru melalui jalur challenge. Setelah backend siap, sajikan UI baru. UI lama yang masih tercache harus gagal jelas dan diminta reload.
4. Jika STT atau cutover bermasalah setelah aktivasi, tunda penerimaan verifikasi otomatis dan tampilkan galat layanan sampai pulih. Rollback kode tidak boleh membuka kembali jalur speaker-only. Data historis, enrollment, dan panel tetap mengikuti aturan existing.

## Keputusan evaluasi

- Urutan pemeriksaan adalah kualitas → STT/kode → speaker. Kode salah atau tidak terbaca menghentikan pemeriksaan sebelum speaker. `model_result` bernilai null, termasuk pada audit tahap speaker yang tidak dijalankan. Kode salah memiliki outcome kode sendiri dan tidak dilabeli `TOLAK` speaker.
- Gunakan generator enam digit seragam untuk evaluasi, dengan nol awal dan pola berulang tetap boleh muncul. Generator belum diimplementasikan. Pembatasan pola bisa ditinjau kembali bila pengujian multipembicara menunjukkan manfaat yang cukup. Pembatasan juga memperkecil ruang kode dan mengubah distribusi, sehingga dampaknya pada false accept perlu diukur. Dua kegagalan `000111` dari satu pembicara tidak cukup untuk menyimpulkan perlunya larangan.
- Challenge baru untuk pasangan yang sama menggantikan challenge terdahulu yang belum diklaim. Operasi yang sudah diadmit mempertahankan claim-nya sampai selesai atau jendela operasi berakhir.

## Keputusan yang masih terbuka

| Keputusan | Dasar evaluasi |
| --- | --- |
| Kelayakan STT | Belum ada estimasi akurasi atau latency p95 yang dapat digeneralisasi. Mulai dari [pilot tiga pembicara](stt-experiment.md#evaluasi-manual-tiga-pembicara), lalu setujui kriteria dan perluas sampel sebelum menetapkan SLA. |
| Penerbitan publik | Challenge diikat pada identitas klaim; klien publik tetap bisa memilih mahasiswa. Tentukan batas per pasangan dan batas global agar reissue tidak terus-menerus mengganti challenge peserta atau membebani STT. Validasi efek lintas tab. Scope ini tidak menambah login, kelas dinamis, Redis, atau model liveness. |

### Usulan evaluasi sebelum memilih kebijakan

- Uji dengan sedikitnya 20 pembicara sukarela sebagai titik awal dan beberapa klip per strata per pembicara. Gunakan daftar kode yang diacak dan diseimbangkan, termasuk nol awal, run digit berulang, serta kontrol tanpa pengulangan. Sertakan perangkat/jarak mikrofon berbeda, ruang tenang dan bising, ucapan salah satu digit, kode berbeda utuh, dan sampel tanpa kode. Pisahkan set penyetelan dari set keputusan menurut pembicara. Gunakan label manual untuk apa yang benar diucapkan, terpisah dari kode yang diharapkan. Simpan klip/manifest privat di luar Git.
- Ukur exact-six-digit match terhadap ucapan berlabel, false accept terhadap challenge yang salah, false reject terhadap challenge yang benar, dan galat teknis sebagai kategori terpisah. Ukur juga penolakan ucapan tanpa kode secara terpisah dengan `spoken_code` kosong, dan tandai mismatch yang memakai ulang audio sebagai `derived`. Laporkan hitungan dan interval ketidakpastian per strata/pembicara; tambah contoh negatif bila interval masih lebar. WER tidak menggantikan metrik ini.
- Contoh gate untuk didiskusikan, belum disepakati atau dibuktikan: exact match ≥95% secara agregat dan ≥90% pada strata stres; false accept ≤1% pada set negatif dengan ukuran sampel dan batas keyakinan yang disepakati; tingkat galat teknis ≤1%; p95 pemrosesan klip ≤4 detik pada perangkat CUDA target setelah warm-up. Ukur cold load dan latency p50/p95 dekode, ASR, serta total verifikasi terpisah. Nilai ulang target bila perangkat serta profil pemakaian berbeda.

## Gate sebelum implementasi

1. Jalankan pilot tiga pembicara, lanjutkan evaluasi multipembicara, dan sepakati ambang kelayakan terukur sebelum mengintegrasikan challenge. Arsipkan agregat dan kegagalan, termasuk pola berulang, tanpa data pribadi.
2. Validasi pipeline writable dan Whisper berbobot nyata pada perangkat target. Tetapkan anggaran memori, kemampuan warm-up, batas konkurensi, lease dan deadline STT, serta kebijakan reissue publik.
3. Review rancangan migration/grants, pengelolaan key enkripsi dan jadwal cleanup, kompatibilitas data lama, serta rencana cutover fail-closed.
4. Sepakati matriks tes sebelum menulis kode. Cakup kehilangan respons issuance dan submit, replay setelah expiry, batas waktu PostgreSQL, dua key melawan satu challenge, double-click, reissue sebelum/sesudah admission, race tutup sesi, pergantian identitas/refresh, fence pekerja lama, 503 STT, satu kehadiran dan koreksi admin, sanitasi audit/SSE, serta penolakan payload lama ketika challenge wajib. Jalankan simulasi transaksi dan RLS di PostgreSQL lokal serta uji state di browser target pada tahap implementasi.
