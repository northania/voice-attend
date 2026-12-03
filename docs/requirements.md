# Persyaratan MVP VoiceAttend

## Konteks demo

- Demo berlangsung di **R.501** untuk mata kuliah **Deep Learning**. Keduanya tampil sebagai informasi statis. Pengelolaan kelas, pilihan ruangan atau mata kuliah, dan keanggotaan kelas terpisah berada di luar scope.
- Mahasiswa menggunakan aplikasi tanpa login.

## Pendaftaran suara

- Pendaftaran memerlukan nama, NIM, persetujuan, dan tiga rekaman. Sistem memproses rekaman untuk membentuk voiceprint menggunakan model pretrained yang dirujuk.
- Buat data mahasiswa dan masukkan ke daftar peserta demo hanya setelah nama, NIM, persetujuan, tiga rekaman, dan voiceprint berhasil diproses serta disimpan.
- NIM unik. Tolak pendaftaran jika NIM sudah terdaftar.
- Daftar ulang, penggantian profil, verifikasi suara lama, dan reset profil oleh dosen berada di luar scope MVP.

## Sesi, verifikasi, dan kehadiran

- Data sesi terdiri dari nomor pertemuan, tanggal, jam mulai, dan jam selesai. Backend menentukan sesi aktif. Waktu ditampilkan dalam WIB.
- Peserta sesi mencakup semua mahasiswa yang sudah terdaftar saat sesi dibuka dan mahasiswa yang berhasil mendaftar selama sesi berlangsung. Mahasiswa yang berhasil mendaftar setelah sesi selesai tidak masuk rekap sesi tersebut.
- Setiap mahasiswa memiliki paling banyak satu catatan kehadiran per sesi. Metadata percobaan verifikasi dicatat terpisah dari kehadiran.
- Audio absensi dihapus setelah diproses.

## Panel dosen

- Dosen mengakses panel dengan kode admin tanpa username atau email.
- Panel mencakup pembuatan dan penutupan sesi, rekap kehadiran, koreksi kehadiran dengan alasan wajib, ekspor CSV, dan **Kunci panel** untuk mengakhiri akses admin.
- Pilihan mahasiswa, pilihan sesi, dan rekap kehadiran diperbarui secara realtime tanpa muat ulang halaman manual.

## Penyimpanan dan persetujuan

- Simpan tiga audio pendaftaran di Supabase Storage privat. Simpan metadata, lokasi ketiga file, persetujuan, dan voiceprint di Supabase PostgreSQL.
- Pertahankan audio pendaftaran selama proyek demo untuk eksperimen model. Persetujuan menjelaskan penggunaan profil untuk verifikasi kehadiran serta tujuan dan durasi penyimpanan audio untuk eksperimen model.
- Pendaftaran membentuk voiceprint dari embedding. Pelatihan model berada di luar proses pendaftaran.

## Referensi model

Gunakan baseline dari audit model dengan threshold yang sama dan tanpa training tambahan. [Audit model](model-audit.md)

[VoiceAttend di Hugging Face Spaces](https://huggingface.co/spaces/Aozoraa/voiceattend)
