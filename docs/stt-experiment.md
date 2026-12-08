# Eksperimen kode enam digit dengan STT lokal

CLI ini menguji apakah transkripsi Bahasa Indonesia dapat menangkap enam digit secara utuh. Tidak ada perubahan pada endpoint, keputusan absensi, UI, atau penyimpanan. UI pada baseline masih meminta enam angka bebas dan mengirim `student_id` serta `audio`. API memakai hasil dekode mono 16 kHz yang sama untuk jalur ECAPA. Eksperimen memakai fungsi dekode itu melalui `app.audio.decode_pcm` dan tidak memanggil modul AI kelompok atau service ECAPA.

Baseline eksperimen adalah `origin/main` pada commit `7fa9eb0c9ef5217b9dfecfb2082ad24525bc0709`. Model yang dipilih adalah Whisper **small multilingual** dari paket `openai-whisper==20250625`. Metadata rilis ini mencantumkan Python 3.12 dan mendeklarasikan Torch tanpa mematok build. README upstream menyebut cakupan pengujian Python yang lebih lama. Resolver STT dibatasi oleh NumPy backend dan `numba==0.61.2`. [Metadata rilis dan dependensi](https://github.com/openai/whisper/blob/v20250625/pyproject.toml) · [Setup dan model resmi](https://github.com/openai/whisper/tree/v20250625)

| Bagian | Nilai |
| --- | --- |
| Bobot | `small.pt` resmi, multilingual |
| Revisi kode Whisper | `31243bad24cc746f07d4c8bfdd2d974872cb1803` (tag `v20250625`) |
| SHA-256 | `9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794` |
| Pipeline | `whisper-small-id-mono16k-six-digits-v1` |
| Inferensi | `language=id`, `task=transcribe`, temperatur 0, tanpa prompt, dengan FP32 pada CPU dan FP16 pada CUDA |

SHA-256 berasal dari [registri model pada kode rilis resmi](https://github.com/openai/whisper/blob/v20250625/whisper/__init__.py). Bobot diunduh secara eksplisit dari host resmi `openaipublic.azureedge.net` dan diverifikasi sebelum masuk cache. CLI memverifikasi ulang checksum saat memuat cache. Inferensi memuat satu model per proses, berjalan sinkron di CLI di luar event loop backend, dan hanya membaca file lokal. Unduhan hanya mengambil bobot. Audio tidak dikirim ke API eksternal.

## Windows CMD

Gunakan checkout yang memuat eksperimen di `C:\Users\Nathania\Downloads\aol-deeplearning-transfer` dan venv yang sudah berisi dependency backend, Torch/TorchAudio serta FFmpeg. Perintah di bawah memakai langsung Python dari venv. Jika venv masih kosong, siapkan dependency backend dan pasangan Torch/TorchAudio yang sesuai lewat [panduan model](audio-model-testing.md) sebelum memasang STT.

```bat
cd /d C:\Users\Nathania\Downloads\aol-deeplearning-transfer
ffmpeg -version
.venv\Scripts\python.exe -c "import torch, torchaudio; print(torch.__version__, torchaudio.__version__, torch.cuda.is_available())"
.venv\Scripts\python.exe -m pip list --format=freeze > "%TEMP%\voiceattend-stt-constraints.txt"
.venv\Scripts\python.exe -m pip install --dry-run -c "%TEMP%\voiceattend-stt-constraints.txt" -r backend\requirements-stt.txt
```

File constraint mengunci versi yang sudah terpasang, termasuk suffix build CUDA. Lanjutkan jika dry run berhasil dan daftar pemasangan hanya menambahkan dependency STT. Jika resolver melaporkan konflik, hentikan pemasangan pada venv tersebut. Uji pada venv eksperimen terpisah dengan pasangan Torch/TorchAudio yang kompatibel. Jangan melepas constraint untuk memaksa upgrade atau mengganti wheel CUDA yang sudah bekerja.

```bat
.venv\Scripts\python.exe -m pip install -c "%TEMP%\voiceattend-stt-constraints.txt" -r backend\requirements-stt.txt
.venv\Scripts\python.exe -m pip check
.venv\Scripts\python.exe -c "import torch, torchaudio; print(torch.__version__, torchaudio.__version__, torch.cuda.is_available())"
```

Bandingkan versi sebelum dan sesudah pemasangan. Untuk menjalankan eksperimen, siapkan ruang sekitar 500 MB untuk bobot. Gunakan cache khusus STT, terpisah dari cache ECAPA. Subperintah `download` memakai verifikasi TLS bawaan dan tidak memerlukan audio. Jika host tidak dapat diakses, bobot resmi yang sama bisa disalin ke cache dari perangkat yang dapat mengunduhnya. Tetap gunakan nama `small.pt` dan biarkan CLI memeriksa checksum.

```bat
pushd backend
..\.venv\Scripts\python.exe -m app.spoken_challenge --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-small" download
..\.venv\Scripts\python.exe -m app.spoken_challenge --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-small" --device cuda:0 transcribe "C:\uji-stt\klip-01.wav"
popd
```

Ganti `--device cuda:0` dengan `--device cpu` untuk CPU. `transcribe` menampilkan transkrip dan hasil ekstraksi pada terminal lokal. Kode yang tidak dapat diekstrak dikembalikan sebagai `null`. Simpan klip dan keluaran yang mengandung transkrip di luar repository.

## Manifest evaluasi

Buat CSV lokal, misalnya `C:\uji-stt\manifest.csv`. Gunakan UTF-8 dan pertahankan dua kolom kode sebagai teks agar nol awal tidak hilang. Path relatif dihitung dari direktori manifest. Ganti contoh dengan audio manusia yang diizinkan untuk evaluasi. Untuk tiap rekaman, catat kode yang benar-benar diucapkan secara manual dan kode yang ditampilkan sebagai challenge. Sertakan pasangan cocok dan tidak cocok, termasuk beda satu digit dan nol awal.

```csv
audio_path,spoken_code,expected_code
klip-01.wav,012341,012341
klip-02.wav,012342,012341
klip-03.wav,000111,000111
```

```bat
pushd backend
..\.venv\Scripts\python.exe -m app.spoken_challenge --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-small" --device cuda:0 evaluate "C:\uji-stt\manifest.csv"
popd
```

Kode challenge tidak diberikan ke model. Setelah transkripsi, normalisasi menerima angka ASCII atau kata `nol`/`kosong`, `satu` sampai `sembilan`. Spasi dan tanda baca boleh memisahkan digit dalam satu rangkaian. Teks biasa seperti “Saya hadir, kode saya” boleh berada di luar rangkaian. Kata pemisah di tengah tidak boleh menjahit dua rangkaian pendek. Angka lebih, kurang, rangkaian kedua, digit non-ASCII, dan ungkapan bilangan bertingkat seperti “dua belas” ditolak. Tidak ada fuzzy match atau pemotongan ke enam digit pertama.

- `exact_code_rate` adalah jumlah kode enam digit yang cocok **utuh** dengan `spoken_code` dibagi semua baris, termasuk baris yang gagal diproses. WER tidak menggantikan metrik ini.
- Laporkan `true_accepts`, `false_accepts`, `true_rejects`, dan `false_rejects` relatif terhadap kecocokan `spoken_code` dan `expected_code`. Empat hitungan ini hanya mencakup klip yang berhasil diproses. Galat teknis dihitung terpisah dan membuat CLI keluar dengan status 1.
- Bandingkan `model_load_ms` (termasuk verifikasi checksum) dan p50/p95 untuk dekode, ASR, dan satu klip penuh. Persentil memakai *nearest rank* dari klip yang berhasil diproses. Klip pertama tetap ikut, sehingga biaya awal inferensi dapat memengaruhi hasil. Catat perangkat, versi Torch, jumlah klip, serta kondisi rekaman saat membandingkan hasil.
- Evaluasi mencetak agregat dan nomor urut untuk galat, tanpa path, kode, atau transkrip per klip. Rekaman, manifest, dan bobot/cache tetap di luar Git. Hasil mock atau audio sintetis hanya memeriksa jalur program. Akurasi baru dapat dilaporkan setelah evaluasi rekaman manusia yang relevan.
