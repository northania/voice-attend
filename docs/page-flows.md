# Alur halaman VoiceAttend

Dokumen ini meninjau delapan PNG kiriman pengguna. Alur di bawah mengikuti [persyaratan demo](requirements.md). PNG adalah rancangan awal. Revisi elemen kelas, mata kuliah, ruangan, dan persetujuan dicatat di bagian akhir.

## 01. Beranda

- **Fungsi dan input.** Titik masuk tanpa login mahasiswa. Pengunjung memilih **Absen sekarang**, **Daftar suara**, atau **Akses dosen**.
- **Output dan perpindahan.** Pilihan membuka **Mulai absensi**, **Daftar suara**, atau **Akses dosen**.
- **State gagal.** Pemeriksaan sesi dan identitas berada di **Mulai absensi**. Pengunjung dapat kembali ke Beranda jika halaman tujuan gagal dimuat.

## 02a. Daftar suara

- **Fungsi dan input.** Pendaftaran baru memakai nama lengkap, NIM, persetujuan, serta tiga klip K01 (identitas), K02 (kalimat mata kuliah), dan K03 (angka). Wireframe menampilkan durasi 2–30 detik per klip serta kontrol rekam, unggah, putar ulang, dan rekam ulang.
- **Output dan perpindahan.** Tampilkan status setiap klip dan hasil simpan. **Simpan profil** tersedia setelah syarat lengkap. Mahasiswa baru muncul di daftar peserta demo setelah nama, NIM, persetujuan, tiga audio, dan voiceprint berhasil diproses serta disimpan. Persetujuan mencakup penggunaan profil untuk verifikasi kehadiran dan penyimpanan tiga audio selama proyek demo untuk eksperimen model. Setelah konfirmasi, arahkan ke **Mulai absensi**. **Kembali** mengikuti halaman asal.
- **State gagal.** Nama atau NIM tidak valid, persetujuan belum diberikan, klip belum lengkap, izin mikrofon ditolak, unggahan gagal, audio tidak terbaca atau kualitasnya tidak cukup, pemrosesan gagal, atau penyimpanan gagal. Tolak pendaftaran untuk NIM yang sudah terdaftar.

## 02b. Mulai absensi

- **Fungsi dan input.** Pilih identitas terdaftar dari pencarian nama/NIM dan pilih sesi berdasarkan nomor pertemuan dan tanggal.
- **Output dan perpindahan.** Tampilkan Deep Learning dan R.501 secara statis, serta pertemuan, tanggal, rentang waktu WIB, dan status sesi dari backend. **Lanjut ke rekaman** membuka **Rekam suara** dengan identitas dan sesi terpilih. **Daftar suara** membuka 02a. **Kembali** menuju Beranda.
- **State gagal.** Identitas belum dipilih atau tidak ditemukan, daftar mahasiswa atau sesi gagal dimuat, atau sesi belum dibuka, sudah ditutup, atau berubah setelah dipilih. Pilihan mahasiswa dan sesi diperbarui secara realtime tanpa muat ulang manual.

## 03. Rekam suara

- **Fungsi dan input.** Tampilkan identitas terpilih dan ringkasan sesi dengan Deep Learning dan R.501 sebagai informasi statis. Mahasiswa merekam atau mengunggah satu klip, dengan opsi putar ulang dan rekam ulang. Wireframe menampilkan panduan durasi 2–30 detik dan prompt enam angka bebas.
- **Output dan perpindahan.** Tampilkan durasi, bentuk gelombang, dan hasil pemeriksaan kualitas. **Rekaman diterima** menandakan klip siap dikirim. **Kirim untuk verifikasi** memproses klip dan menuju **Hasil verifikasi**. **Kembali** membuka pilihan identitas dan sesi. Rekaman absensi dihapus setelah diproses.
- **State gagal.** Identitas/sesi tidak tersedia, mikrofon ditolak atau tidak tersedia, unggahan belum selesai atau gagal, audio rusak atau kualitas tidak cukup, sesi ditutup sebelum kirim, atau layanan pemrosesan gagal. Sediakan rekam ulang atau kembali sesuai penyebab. Enam angka bebas pada gambar adalah panduan ucapan. Verifikasi yang diterima selama sesi aktif boleh selesai setelah sesi tutup.

## 04. Hasil verifikasi

- **Fungsi dan input.** Menampilkan hasil pemrosesan dan status penyimpanan dari backend. Pengunjung tidak memasukkan data tambahan.
- **Output dan perpindahan.** Wireframe menggambar sukses: tampilkan **Kehadiran tersimpan** setelah penyimpanan terkonfirmasi, beserta nama, NIM, Deep Learning, R.501, nomor pertemuan, dan waktu WIB. **Kembali ke beranda** menuju 01. **Absen peserta berikutnya** menuju 02b dengan identitas dan rekaman sebelumnya dikosongkan.
- **State gagal.** Bedakan permintaan rekam ulang, suara tidak cocok, sesi sudah ditutup, serta verifikasi atau penyimpanan gagal. Jika sudah tercatat, tampilkan status kehadiran yang ada tanpa membuat duplikat. Metadata percobaan verifikasi dicatat terpisah dari kehadiran.

## 05. Akses dosen

- **Fungsi dan input.** Terima kode admin, dengan kontrol tampilkan/sembunyikan. Akses menggunakan kode tanpa username atau email.
- **Output dan perpindahan.** **Buka panel dosen** membuka **Panel dosen** setelah kode diterima. **Kembali ke beranda** menuju 01.
- **State gagal.** Kode kosong atau keliru, atau pemeriksaan kode gagal. Tetap di halaman akses dan tampilkan pesan agar bisa mencoba lagi. Jika akses panel berakhir, arahkan ke halaman ini.

## 06. Panel dosen

- **Fungsi dan input.** Pilih sesi pertemuan, cari berdasarkan nama atau NIM, serta pilih mahasiswa, status baru, dan alasan wajib untuk koreksi.
- **Output dan perpindahan.** Tampilkan Deep Learning dan R.501 secara statis, status sesi, jadwal dalam WIB, serta tabel berisi NIM, nama, status, waktu, dan aksi. **Ekspor CSV** mengunduh rekap sesi. Wireframe juga menampilkan **Tutup sesi**, **Detail**, dan **Tinjau**. Detail/tinjau mengacu ke baris terpilih. Tampilan detail tersendiri tidak digambar. Simpan mencatat perubahan status dan alasan, lalu memperbarui rekap secara realtime tanpa muat ulang halaman. **Buat sesi baru** membuka 07, dan **Kunci panel** mencabut sesi admin dan mengembalikan pengguna ke **Akses dosen**.
- **State gagal.** Akses berakhir, sesi kosong, pencarian tanpa hasil, daftar gagal dimuat atau diperbarui, status belum dipilih, alasan kosong, koreksi gagal, sesi sudah berubah, atau ekspor gagal. Rekap dan CSV memakai daftar peserta sesi yang sama. Daftar mencakup mahasiswa terdaftar saat sesi dibuka dan pendaftar yang berhasil selama sesi berlangsung. Pendaftaran setelah sesi selesai tidak menambah baris pada rekap atau ekspor sesi lama.

## 07. Buat sesi baru

- **Fungsi dan input.** Terima nomor pertemuan, tanggal, jam mulai, dan jam selesai dalam WIB. Tampilkan Deep Learning dan R.501 sebagai informasi statis.
- **Output dan perpindahan.** **Simpan sesi** membuat sesi dan kembali ke **Panel dosen** setelah berhasil. **Batal** kembali ke panel tanpa menyimpan. Wireframe menjelaskan jadwal buka/tutup otomatis. Backend menentukan status sesi.
- **State gagal.** Nomor pertemuan, tanggal, atau jam tidak valid, waktu selesai tidak setelah waktu mulai, akses berakhir, atau simpan gagal. Tampilkan masalah pada formulir dan pertahankan input yang bisa diperbaiki.

## Revisi UI dari PNG

Tampilkan **Ruangan: R.501** dan **Mata kuliah: Deep Learning** sebagai teks statis. Hapus dropdown pemilihan kelas, ruangan, dan mata kuliah. Pertahankan pilihan sesi atau pertemuan di **Mulai absensi** dan **Panel dosen**, serta input nomor pertemuan di **Buat sesi baru**.

| Halaman | Revisi yang diperlukan |
| --- | --- |
| 01 · Beranda | Gunakan konteks absensi demo. Tampilkan **Deep Learning · R.501** sebagai informasi statis. |
| 02a · Daftar suara | Ubah label K02 **Kalimat kelas** menjadi **Kalimat mata kuliah**. Deep Learning tetap bisa disebut dalam contoh ucapan. Perluas persetujuan untuk menjelaskan penyimpanan audio selama demo dan tujuan eksperimen model. |
| 02b · Mulai absensi | Ganti label **Sesi kelas** dengan **Sesi pertemuan**. Hapus kode **LA01** dan pisahkan informasi tetap Deep Learning dan R.501 dari pilihan sesi. |
| 03 · Rekam suara | Lengkapi ringkasan sesi dengan informasi tetap Deep Learning dan R.501. |
| 04 · Hasil verifikasi | Pertahankan baris **Mata kuliah** dengan nilai Deep Learning. Ganti baris **Kelas · LA01** dengan **Ruangan · R.501**. |
| 06 · Panel dosen | Ganti dropdown **Kelas** dengan informasi tetap Deep Learning dan R.501. Pertahankan pemilihan sesi pertemuan. |
| 07 · Buat sesi baru | Hapus dropdown **Kelas**. Tampilkan Deep Learning dan R.501 secara statis. Form berisi nomor pertemuan, tanggal, serta jam mulai dan selesai. |

Halaman **05 · Akses dosen** tetap menggunakan kode admin. Pada PNG 06, aksi **Tutup sesi** mengakhiri sesi aktif sebelum jadwal, dan tombol **Keluar** diubah menjadi **Kunci panel**.
