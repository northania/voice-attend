# Rencana implementasi VoiceAttend

Tahap berikut dikerjakan berurutan dengan data uji rekaan. Jalankan pengujian tiap tahap sebelum mulai integrasi berikutnya. Dokumen ini menetapkan rencana. Pengerjaan kode, migration, dan koneksi ke proyek Supabase dimulai pada tugas implementasi yang terpisah.

| Tahap | Lingkup | Pemeriksaan kelulusan |
| --- | --- | --- |
| 1 · Pondasi HTTP | Susun pemisahan API, layanan model, penyimpanan, dan frontend. Tetapkan format respons, validasi, clock database yang dapat dikendalikan saat tes, dan health. | Health 200/503, input rusak mendapat envelope galat, dan secret tidak muncul dalam respons atau log. |
| 2 · Skema dan waktu | Buat skema PostgreSQL di lingkungan pengujian, repository untuk sesi/mahasiswa, query peserta/rekap, dan mekanisme idempotensi. | Constraint NIM/pasangan kehadiran berlaku. Uji tepat saat buka/akhir, zona WIB, pendaftaran sebelum/dalam/setelah sesi, penutupan manual, dan pendaftaran bersamaan dengan penutupan. |
| 3 · Akses panel dan sesi | Tambahkan buka/cek/kunci akses, cookie, API baca dan tulis sesi, serta halaman akses dan pembuatan sesi. | Kode valid membuka panel, kode salah ditolak, expiry dan Kunci panel mencabut akses. Pembuatan dan penutupan idempoten. Daftar publik tidak berisi data admin. |
| 4 · Kualitas audio dan adapter model | Implementasikan decode dan pemeriksaan kualitas lengkap. Bangun adapter SpeechBrain dan uji aturan keputusan dari audit pada data sintetis/fixture yang disetujui. | Uji format rusak, ukuran dan durasi batas, kualitas gagal, embedding 192, serta skor/margin tepat di sekitar 0,20/0,30/0,05. Output kualitas terpisah dari hasil model. |
| 5 · Pendaftaran | Integrasikan profil, persetujuan, tiga objek privat, finalisasi atomik database, pembersihan objek yatim, dan halaman pendaftaran. | Sukses muncul di pemilih mahasiswa. Kegagalan pada masing-masing upload/DB, commit tak terkonfirmasi, crash, atau NIM serentak tidak menghasilkan profil parsial maupun penghapusan objek yang sah. Replay sukses tidak mengulang pendaftaran. |
| 6 · Verifikasi absensi | Tambahkan admission dan hasil model/kehadiran, metadata percobaan, cleanup file, serta halaman Pilih sesi, Rekam, dan Hasil. | Uji kualitas gagal versus TOLAK/ULANGI, HADIR hanya tampil tersimpan setelah commit, retry identik, konkurensi satu kehadiran, hasil melewati batas setelah admission, dan cleanup di semua jalur. |
| 7 · Rekap, koreksi, CSV | Tambahkan panel rekap/detail, audit koreksi beralasan, dan unduhan CSV. | Peserta tanpa catatan muncul Belum hadir. Pendaftar setelah tutup tidak masuk rekap/CSV lama. Uji koreksi membuat catatan, koreksi bersamaan dengan verifikasi, ekspor aman, dan 401 untuk akses publik. |
| 8 · Realtime dan uji alur lengkap | Hubungkan invalidasi setelah commit ke SSE publik/admin dan refetch UI, lalu uji alur dari pendaftaran hingga ekspor. | Dua browser memperbarui pilihan mahasiswa, sesi, dan rekap. Uji race fetch awal, reconnect, batas jadwal tanpa tulis database, kehilangan notifikasi, serta penguncian panel saat stream aktif. |

Acuan tahap implementasi ada di [desain database](database.md), [kontrak API](api-contract.md), [integrasi frontend](frontend-integration.md), dan [audit model](model-audit.md).

Pengujian backend pembuatan, pembacaan, dan penutupan sesi dari laptop dijelaskan di [uji sesi Windows CMD](session-testing.md).

Pada tahap 3, pengguna melaporkan uji manual backend dari Windows dengan Supabase remote. Pembuatan sesi dan replay sama-sama menghasilkan HTTP 201 dengan respons identik. Detail publik mengembalikan HTTP 200 sebelum dan sesudah penutupan manual, dengan status `active` lalu `closed`. Kunci panel menghasilkan HTTP 204. [Hasil uji manual](session-testing.md#hasil-uji-manual-yang-dilaporkan-pengguna)

Pada tahap 5, pengguna melaporkan uji manual backend pendaftaran di Windows dengan RTX 5050, `MODEL_DEVICE=cuda:0`, dan Supabase remote. Ketiga klip diterima setelah dikonversi ke WAV PCM16 mono 16 kHz. Pendaftaran dan replay menghasilkan HTTP 201 dengan respons identik, key baru untuk NIM yang sama menghasilkan HTTP 409, dan entri tersimpan ditemukan melalui daftar mahasiswa. Uji ini mencakup alur pendaftaran dan persistensi. Akurasi speaker verification belum diukur. [Hasil uji manual](enrollment-testing.md#hasil-uji-manual-yang-dilaporkan-pengguna)

Tahap 6 menyediakan endpoint submit verifikasi, admission dan finalisasi di PostgreSQL, serta pengujian melalui Windows CMD menggunakan daftar mahasiswa dan sesi yang sudah tersedia. [Panduan uji verifikasi](verification-testing.md)

Pada tahap 6, pengguna melaporkan uji manual di Windows dengan RTX 5050, CUDA, dan Supabase remote setelah menambahkan header `Origin` pada skrip. Pencatatan baru, replay, perlindungan catatan yang sudah ada, penolakan klip pembicara lain, dan penutupan sesi berhasil pada skenario tersebut. Uji ini belum mengestimasi akurasi model atau membuktikan margin terhadap profil pesaing. [Hasil uji manual](verification-testing.md#hasil-uji-manual-yang-dilaporkan-pengguna)

Tahap 7 menyediakan API rekap dan detail, koreksi transaksional dengan audit, serta ekspor CSV. Uji manual memakai sesi demo yang dipilih dosen. [Panduan Windows CMD](reports-testing.md)

Pada tahap 7, pengguna melaporkan uji manual di Windows dengan Supabase remote. Koreksi dari `HADIR` menjadi `TIDAK_HADIR` tercatat dengan sumber `manual` dan audit. Replay mengembalikan respons dan ID audit yang sama. Hasil ekspor sesuai dengan koreksi. Pemisahan kolom dan pemertahanan nol awal NIM saat impor di Excel belum diverifikasi. [Hasil uji manual](reports-testing.md#hasil-uji-manual-yang-dilaporkan-pengguna)

Tahap 8 menambahkan SSE publik dan admin, invalidasi transaksional PostgreSQL, serta pemeriksaan perubahan jadwal dari jam database. Demo memakai satu worker dan refetch snapshot pada `sync`, termasuk setelah reconnect. Integrasi dan uji dua browser menyusul saat frontend tersedia. [Panduan Windows CMD](realtime-testing.md)

Pada tahap 8, pengguna melaporkan uji manual Windows CMD dengan Supabase Session pooler. Stream publik menerima sinyal pembuatan dan transisi jadwal sesi, stream admin menerima sinyal rekap dan berakhir setelah akses dikunci, dan klien publik yang dijalankan ulang menerima `sync` serta mengambil snapshot terbaru. Reconnect otomatis di browser belum diuji manual. [Hasil uji manual](realtime-testing.md#hasil-uji-manual-yang-dilaporkan-pengguna)
