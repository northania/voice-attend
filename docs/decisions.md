# Keputusan desain VoiceAttend

## Keputusan final MVP

| Area | Keputusan |
| --- | --- |
| Konteks demo | Ruangan **R.501** dan mata kuliah **Deep Learning** adalah informasi statis. Daftar peserta berasal dari pendaftaran suara yang berhasil. |
| Pendaftaran | Nama, NIM, persetujuan, tiga rekaman, dan voiceprint harus berhasil diproses serta disimpan sebelum data mahasiswa dibuat. NIM unik dan duplikat ditolak. Daftar ulang, penggantian profil, verifikasi suara lama, serta reset oleh dosen berada di luar scope. |
| Sesi | Sesi berisi nomor pertemuan, tanggal, jam mulai, dan jam selesai. Backend menentukan status aktif dan UI menampilkan WIB. |
| Peserta sesi | Rekap mencakup peserta yang terdaftar saat sesi dibuka dan yang menyelesaikan pendaftaran saat sesi berjalan. Pendaftaran setelah sesi selesai tidak memengaruhi rekap sesi lama. |
| Penyimpanan | Supabase Storage privat menyimpan tiga audio pendaftaran selama proyek demo untuk eksperimen model. Supabase PostgreSQL menyimpan metadata, lokasi file, persetujuan, dan voiceprint. Persetujuan menjelaskan eksperimen tersebut. Pendaftaran menggunakan model pretrained untuk membentuk voiceprint. |
| Pencatatan | Satu catatan kehadiran per mahasiswa per sesi. Metadata percobaan verifikasi dicatat terpisah dan audio absensi dihapus setelah diproses. |
| Panel dosen | Akses melalui kode admin. Panel menyediakan sesi, rekap, koreksi dengan alasan wajib, dan ekspor CSV. |
| Realtime | Daftar peserta dan rekap diperbarui tanpa muat ulang manual. Mekanisme realtime dan rincian kontrak API dirancang pada tahap berikutnya. |

## Pertanyaan yang memengaruhi skema atau kontrak API

- **Identitas sesi.** Apakah nomor pertemuan unik untuk seluruh demo atau boleh berulang pada tanggal berbeda? Ini menentukan aturan keunikan sesi.
- **Penutupan sesi.** Apakah kontrol **Tutup sesi** pada PNG tetap dipakai untuk mengakhiri sesi sebelum jadwal? Waktu tutup efektif menentukan batas penambahan peserta ke rekap. Untuk verifikasi yang sedang diproses saat sesi berakhir, apakah penerimaan mengikuti waktu kirim atau waktu hasil diproses?
- **Koreksi kehadiran.** Status apa yang bisa ditetapkan dosen, dan apakah peserta berstatus **Belum hadir** tanpa catatan kehadiran bisa langsung dikoreksi melalui panel? Ini menentukan nilai status dan apakah operasi koreksi perlu membuat catatan atau hanya mengubahnya.

Lihat [persyaratan MVP](requirements.md), [alur wireframe](page-flows.md), dan [audit model](model-audit.md).
