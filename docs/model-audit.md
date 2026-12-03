# Audit sumber model VoiceAttend

Audit statis atas commit Space `04cae57f985f2af93f9b57641e74885a365739d5`. Pohon commit diperiksa untuk menetapkan cakupan. Seluruh 13 file Python, konfigurasi dependency, metadata Git LFS, serta kedua README ditinjau. Pemeriksaan model pretrained memakai kartu dan konfigurasi pada revisi `0f99f2d0ebe89ac095bcc5903c4dd8f72b367286`. Kode sumber, kartu model, dan YAML konfigurasi dibaca sebagai teks. Kode sumber tidak dijalankan, bobot dan audio tidak diunduh, dan data mahasiswa tidak diimpor. [Pohon sumber Space](https://huggingface.co/spaces/Aozoraa/voiceattend/tree/04cae57f985f2af93f9b57641e74885a365739d5) · [Revisi model](https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb/tree/0f99f2d0ebe89ac095bcc5903c4dd8f72b367286)

## Fakta pada commit yang diaudit

### Entry point dan struktur

- Metadata Space memilih `halaman_zerogpu.py` sebagai entry point Gradio. File ini mengimpor `halaman.py`, menggunakan ulang objek `demo`, lalu mengganti pengenal pada objek sistem dengan adapter ZeroGPU. `halaman.py` juga dapat meluncurkan demo lokal dan mendefinisikan tab Absen dan Daftar suara. Import `halaman.py` langsung menginisialisasi model CPU dan memuat rekaman tim atau contoh serta profil tersimpan sebelum penggantian adapter. [README Space][space-readme] · [Entry point ZeroGPU][zero] · [Startup Gradio][startup]
- Inti ada di `voiceattend_poc/`. `audio.py`, `pemeriksaan.py`, `model.py`, `pengaturan.py`, dan `sistem.py` menangani preprocessing, pemeriksaan, inferensi, konfigurasi, dan keputusan. `penyimpanan.py` menangani file lokal. `data.py` memvalidasi manifest CSV, `evaluasi.py` menghasilkan metrik, `tampilan.py` membuat tabel/grafik diagnostik, dan `colab.py` menyediakan alat rekam dan penulisan manifest. `__init__.py` mengekspor komponen inti dan beberapa utilitas data/penyimpanan. README menyebut FastAPI, Dockerfile, dan demo berbasis notebook. Pohon commit Space ini hanya memuat entry point Gradio serta modul dan data contoh yang disebut di atas. [Paket Python][package] · [README Space][space-readme] · [README data contoh][sample-readme]

### Model dan embedding

- `PengenalSuara` memuat SpeechBrain `EncoderClassifier` dari `speechbrain/spkrec-ecapa-voxceleb` dengan cache lokal `model_ecapa`, perangkat bawaan CPU, dan mode evaluasi. Pemanggilan tidak mengunci revisi Hub. `encode_batch` dijalankan dalam mode inferensi per klip, hasil diratakan, dinormalisasi L2, lalu dikembalikan sebagai tensor CPU. `banyak_embedding` mengulang inferensi per klip. [Loader dan inferensi][model]
- Konfigurasi model yang diperiksa memakai Fbank 80 mel, normalisasi tingkat kalimat, dan keluaran ECAPA-TDNN **192 dimensi**. Kode pemuatan profil juga mensyaratkan panjang 192. Kartu model menyebut pelatihan dengan VoxCeleb 1 dan 2. [Konfigurasi model][hparams] · [Kartu model][model-card] · [Pemuatan profil][storage]

### Preprocessing dan kualitas audio

- FFmpeg membaca input lokal dengan daftar format yang diizinkan, protokol `file,pipe`, dan tanpa video, lalu menghasilkan mono 16 kHz float32. Dekode dibatasi hingga 60 detik masukan dan proses FFmpeg memiliki timeout 30 detik. File gagal dekode atau keluaran kosong menjadi `ValueError`. Gradio mengizinkan mikrofon dan unggahan dengan batas 20 MB. [Dekode dan pengecekan dasar][audio] · [Konfigurasi dan UI Gradio][ui-input]
- UI memeriksa durasi **2–30 detik** dan RMS minimal **−40 dB**. Sampel dengan amplitudo absolut ≥0,99 dihitung sebagai clipping, dengan batas **1%**. Frame 25 ms dihitung sebagai bagian ucapan jika energinya melebihi nilai terbesar antara persentil ke-95 dikurangi 25 dB dan −50 dB. Total frame yang memenuhi syarat harus mencapai **1 detik**, dan selisih energi persentil ke-95 dan ke-10 minimal **12 dB**. Estimasi ucapan dan kebisingan ini berbasis energi. [Pemeriksaan kualitas][quality] · [Pengaturan bawaan][settings]
- Jalur `SistemAbsensi.daftar`, `absen`, dan `embedding_dari_file` hanya memeriksa durasi minimum dan volume minimum setelah dekode. UI menerapkan pemeriksaan lengkap sebelum inferensi atau sebelum memanggil pendaftaran inti. UI meminta enam angka bebas saat absen. Kode Gradio dan inti tidak mencocokkan isi ucapan atau menguji apakah audio merupakan putar ulang. Helper Colab dapat membuat teks dengan kode acak untuk pengambilan sampel. [Sistem inti][system] · [Handler dan prompt UI][ui] · [Helper Colab][colab]

### Pembentukan voiceprint dan pendaftaran

- Inti memerlukan minimal tiga klip yang lolos pemeriksaan dasar. Setiap klip menjadi embedding ternormalisasi. Voiceprint adalah rata-rata semua embedding dengan bobot sama, dinormalisasi L2 kembali. Kode tidak menguji apakah ketiga klip berasal dari pembicara yang sama. [Pembentukan voiceprint][scoring] · [Pendaftaran inti][system]
- UI menyediakan tepat tiga slot K01–K03, memvalidasi NIM 10 digit ASCII, nama hingga 60 karakter, serta kapasitas demo 50 profil. UI menolak NIM terdaftar, sedangkan metode inti menulis langsung ke kamus dengan kunci NIM dan dapat mengganti entri. Tidak ada alur daftar ulang atau masukan persetujuan pada demo. Handler mengisi kamus nama sebelum hasil pendaftaran inti diketahui. [Validasi dan handler daftar][signup] · [Pendaftaran inti][system] · [Formulir Gradio][ui-input]

### Threshold dan keputusan

Cosine similarity dihitung terhadap semua profil. Ambang memakai skor presisi sebelum pembulatan tiga desimal untuk pelaporan. Selisih adalah skor klaim dikurangi skor pesaing tertinggi. Jika hanya ada satu profil, nilai selisih bawaan adalah 1,0. [Aturan keputusan][scoring] · [Pengaturan bawaan][settings]

| Kondisi berurutan pada `putuskan` | Keputusan |
| --- | --- |
| Skor klaim < 0,20 | `TOLAK` |
| 0,20 ≤ skor klaim < 0,30 | `ULANGI` |
| Skor klaim ≥ 0,30 dan selisih < 0,05 | `ULANGI` |
| Skor klaim ≥ 0,30 dan selisih ≥ 0,05 | `HADIR` |

`SistemAbsensi.absen` mengembalikan `TOLAK` untuk NIM asing dan `ULANGI` untuk kegagalan kualitas dasar. Handler Gradio menyatukan kegagalan identitas dan kualitas sebagai `ULANGI`. UI juga menampilkan tabel nama, NIM, dan skor semua profil. Hasil `HADIR` di demo adalah keputusan model. Kode tidak mencatat kehadiran per sesi atau menyimpan log percobaan. [Sistem inti][system] · [Handler Gradio][ui]

### Penyimpanan

- Data runtime berada di kamus proses. Startup memilih rekaman dari `REKAMAN_DIR` jika ditemukan sampel K01, atau memakai contoh. Startup kemudian memuat profil lokal yang NIM-nya belum ada pada kamus voiceprint. README menyebut bucket privat yang dipasang ke filesystem Space untuk rekaman tim. [Startup Gradio][startup] · [README Space][space-readme]
- `PENDAFTARAN_DIR` bersifat opsional. Handler menyimpan WAV mono 16 kHz PCM16 per klip dan JSON nama, NIM, serta vektor per pendaftar. Pembacaan JSON memeriksa kesesuaian nama file dengan NIM, panjang vektor, dan nilai hingga. Inti juga punya helper `torch.save`/`torch.load` untuk kamus profil. Penulisan WAV dan JSON terjadi setelah profil ada di memori. Bila penyimpanan gagal, handler masih memberi status terdaftar dengan peringatan tentang restart, dan sebagian file dapat tersisa. [Handler pendaftaran][signup] · [Penyimpanan lokal][storage] · [Sistem inti][system]
- Pemutaran rekaman pendaftaran diatur lewat daftar akun OAuth Hugging Face dan konfigurasi wildcard `PENDENGAR`. Rekaman absensi digunakan dari path sementara Gradio. Kode mengatur pembersihan cache berkala `delete_cache=(300, 900)` tanpa penghapusan eksplisit setelah tiap verifikasi. Pohon commit tidak berisi integrasi Supabase PostgreSQL atau Supabase Storage. [Akses audio dan cache Gradio][playback] · [Pohon sumber Space](https://huggingface.co/spaces/Aozoraa/voiceattend/tree/04cae57f985f2af93f9b57641e74885a365739d5)

### Evaluasi

- Evaluator membaca pasangan file/identitas klaim yang berasal dari manifest dan menjalankan `SistemAbsensi.absen`. Untuk metrik biner hanya `HADIR` menjadi prediksi hadir. Akurasi memakai seluruh percobaan, FRR memakai percobaan yang diharapkan hadir, dan FAR memakai percobaan yang pemilik suaranya berbeda dari NIM klaim. FRR memasukkan `ULANGI` pada percobaan yang diharapkan hadir. [Evaluator][evaluation] · [Skema contoh][sample-readme]
- Analisis pasangan membandingkan embedding setiap file uji yang lolos pengecekan dasar terhadap seluruh profil, menyapu ambang tunggal, dan mencari voiceprint yang paling mirip. Sapuan itu tidak mencakup aturan dua ambang dan margin pesaing pada keputusan akhir. Modul visualisasi menyajikan tabel, Fbank, voiceprint, dan sebaran skor. README data contoh mendeskripsikan skenario pembicara asli, klaim identitas orang lain, dan tamu. [Evaluator][evaluation] · [Visualisasi][plots] · [README data contoh][sample-readme]
- Commit tidak menyertakan notebook atau hasil evaluasi yang dirujuk README. Kartu model upstream melaporkan **0,80% EER** pada VoxCeleb1-test (Cleaned). Angka itu berasal dari benchmark pretrained, dan performa VoiceAttend pada kondisi penggunaan kampus belum diverifikasi. [README data contoh][sample-readme] · [Kartu model][model-card]

### Dependency dan lisensi

- Dependency yang dideklarasikan Space adalah `torch==2.11.0`, `torchaudio==2.11.0`, `gradio==6.32.0`, `speechbrain==1.1.2`, dan `pandas==3.1.1`, serta FFmpeg sebagai paket sistem. Metadata menyebut Python 3.12.12. Entry point ZeroGPU mengimpor `spaces` tanpa pin pada daftar tersebut. Utilitas visualisasi mengimpor Matplotlib dan NumPy, sedangkan helper Colab memakai IPython dan `google.colab`. Audit ini tidak menguji ketersediaan versi paket atau kompatibilitas runtime. [Dependency Python][deps] · [Paket sistem][packages] · [Metadata Space][space-readme] · [ZeroGPU][zero] · [Visualisasi][plots] · [Helper Colab][colab]
- Pohon commit tidak memuat file lisensi proyek dan metadata Space tidak mendeklarasikan lisensi kode. Kartu model SpeechBrain mendeklarasikan Apache-2.0 untuk model tersebut. README Space mengatribusikan klip contoh ke LibriSpeech dev-clean dengan CC BY 4.0. Atribusi model atau klip tidak menetapkan lisensi kode aplikasi. [Pohon sumber Space](https://huggingface.co/spaces/Aozoraa/voiceattend/tree/04cae57f985f2af93f9b57641e74885a365739d5) · [Kartu model][model-card] · [Atribusi audio][sample-readme]

### Batas Gradio dan ZeroGPU

- Fungsi dekode, pemeriksaan, embedding, agregasi voiceprint, dan scoring berada dalam modul Python yang tidak mengimpor Gradio atau `spaces`. Sistem inti menerima objek pengenal. Adapter ZeroGPU memakai kontrak `embedding`/`banyak_embedding` yang sama, memilih CUDA bila tersedia, dan membungkus hanya inferensi embedding dengan `@spaces.GPU(duration=10)`. Embedding dikirim kembali sebagai daftar float dan dibentuk ulang menjadi tensor pada sisi pemanggil. State pendaftaran dan keputusan tetap di proses utama. [Modul inti][package] · [Adapter ZeroGPU][zero] · [Model][model] · [Sistem inti][system]

## Rekomendasi pengembangan

1. **Pastikan izin penggunaan kode.** Konfirmasi lisensi kode demo sebelum menyalin modul. Kunci revisi model, versi pipeline, dan versi kebijakan scoring agar profil dan hasil verifikasi dapat dilacak.
2. **Pisahkan inferensi dari aplikasi.** Rancang antarmuka pengenal yang memuat model saat runtime aplikasi siap dan menerima audio terstandar. Tempatkan Gradio/ZeroGPU, pengelolaan sesi, akses panel, dan penyimpanan di luar komponen inferensi. Samakan pemeriksaan kualitas pada pendaftaran, verifikasi, dan evaluasi.
3. **Kalibrasikan keputusan pada data evaluasi yang disetujui.** Ukur FAR, FRR, dan frekuensi `ULANGI` dengan pipeline dan kebijakan akhir pada kondisi mikrofon, bahasa, serta kebisingan yang relevan. Uji dampak ukuran dan cakupan kelompok pembanding. Pisahkan pengujian pencocokan pembicara dari pengujian bukti kehadiran langsung bila dibutuhkan.
4. **Rancang penyimpanan untuk pemrosesan yang dapat gagal.** Simpan rekaman pendaftaran di Storage privat dan konfirmasikan pendaftaran hanya setelah data wajib tersimpan. Rancang pemulihan jika penulisan file dan data aplikasi terputus. Hapus audio absensi setelah pemrosesan, termasuk saat gagal. Simpan percobaan terpisah dari catatan kehadiran, dan jaga keunikan kehadiran per mahasiswa per sesi.
5. **Batasi keluaran publik.** Kembalikan status yang diperlukan untuk menyelesaikan alur absensi. Hindari mengirim daftar skor profil lain atau audio pendaftaran melalui jalur absensi publik.

[space-readme]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/README.md
[zero]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/halaman_zerogpu.py
[startup]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/halaman.py#L181
[package]: https://huggingface.co/spaces/Aozoraa/voiceattend/tree/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc
[sample-readme]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/contoh_data/README.md
[model]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc/model.py
[hparams]: https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb/blob/0f99f2d0ebe89ac095bcc5903c4dd8f72b367286/hyperparams.yaml#L22
[model-card]: https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb/blob/0f99f2d0ebe89ac095bcc5903c4dd8f72b367286/README.md
[storage]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc/penyimpanan.py
[audio]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc/audio.py
[ui-input]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/halaman.py#L188
[quality]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc/pemeriksaan.py
[settings]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc/pengaturan.py
[system]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc/sistem.py#L70
[scoring]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc/sistem.py#L45
[ui]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/halaman.py#L68
[signup]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/halaman.py#L116
[playback]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/halaman.py#L158
[evaluation]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc/evaluasi.py
[plots]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc/tampilan.py
[colab]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc/colab.py
[deps]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/requirements.txt
[packages]: https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/packages.txt
