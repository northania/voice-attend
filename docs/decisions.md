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
| Panel dosen | Akses melalui kode admin. Panel menyediakan pembuatan dan penutupan sesi, rekap, koreksi dengan alasan wajib, ekspor CSV, dan **Kunci panel**. |
| Realtime | Pilihan mahasiswa, pilihan sesi, dan rekap diperbarui tanpa muat ulang manual melalui SSE backend. |

## Keputusan teknis desain

- **Identitas sesi.** Nomor pertemuan unik per tanggal WIB. UUID menjadi identitas API agar nomor dapat dipakai kembali pada tanggal berbeda.
- **Batas sesi.** Backend memakai waktu database dan interval awal inklusif, akhir eksklusif. Dosen bisa menutup sesi aktif lebih awal. Permintaan verifikasi yang sudah diterima backend selama sesi aktif boleh selesai setelah sesi ditutup. Batas akhir efektif menentukan peserta rekap, termasuk saat sesi berakhir lebih awal.
- **Koreksi kehadiran.** Dosen dapat menetapkan **HADIR** atau **TIDAK_HADIR**, termasuk membuat catatan untuk peserta **Belum hadir**. Koreksi berlaku untuk peserta sesi aktif atau tertutup. Sesi terjadwal menghasilkan `409 SESSION_NOT_STARTED`. Alasan wajib dicatat, termasuk ketika status sebelum dan sesudah sama. Aksi tersebut menetapkan sumber `manual` dan menghasilkan satu audit. Replay dengan key dan payload yang sama memakai audit yang sudah ada. Hasil verifikasi otomatis tidak menimpa koreksi manual.
- **Baseline model.** Gunakan model pretrained dan threshold pada audit. Desain memakai pemeriksaan kualitas UI yang diaudit untuk semua unggahan. Training berada di luar cakupan.
- **Kunci panel.** Cabut sesi admin pada server dan hapus cookie akses. Frontend menghentikan akses admin dan stream rekap.

Rincian tersedia dalam [database](database.md), [kontrak API](api-contract.md), dan [integrasi frontend](frontend-integration.md).
