# Uji kualitas audio dan model di Windows CMD

Dari root `voice-attend`, ambil branch fitur terbaru sebelum pengujian.

```bat
git fetch origin
git switch feat/audio-model
git pull --ff-only origin feat/audio-model
```

Pengujian kualitas audio dan model tidak memerlukan Supabase. Pilih rekaman lokal milik Anda yang boleh digunakan untuk pengujian dan simpan di luar checkout.

## FFmpeg dan dependency dasar

Gunakan Python 3.12 dan cek apakah CMD dapat menemukan FFmpeg.

```bat
where ffmpeg
ffmpeg -version
```

Jika belum terpasang, instal dengan `winget install --id Gyan.FFmpeg -e` atau gunakan build Windows dari [halaman unduhan FFmpeg](https://ffmpeg.org/download.html#build-windows). Setelah memasang FFmpeg atau mengubah `PATH`, hentikan server yang sedang berjalan dengan `Ctrl+C`. Tutup CMD lama, buka CMD baru, cek `where ffmpeg` dan `ffmpeg -version`, lalu jalankan ulang `backend\run_local.py` dari CMD baru. Terminal dan server yang sudah berjalan masih memakai `PATH` lama.

```bat
if not exist .venv\Scripts\python.exe py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

Dependency dasar cukup untuk pemeriksaan audio. FFmpeg berjalan sebagai subprocess sinkron dengan timeout 30 detik di worker thread dan tetap kompatibel dengan `SelectorEventLoop` pada `backend\run_local.py`. Upload maksimum 20.000.000 byte dan body multipart maksimum 21.000.000 byte. FFmpeg mendeteksi format dari konten dan membatasi keluaran dekode hingga 60 detik. File input sementara dihapus ketika subprocess berakhir, termasuk setelah timeout atau pembatalan permintaan. Audio distandardisasi menjadi mono 16 kHz float32.

## Torch CPU atau CUDA

Cek Torch dan TorchAudio yang sudah ada sebelum memasang dependency model.

```bat
.venv\Scripts\python.exe -m pip show torch torchaudio
.venv\Scripts\python.exe -c "import torch,torchaudio; print('Torch',torch.__version__,'TorchAudio',torchaudio.__version__,'build CUDA',torch.version.cuda,'CUDA tersedia',torch.cuda.is_available())"
```

- Jika `.venv` sudah memakai Torch dan TorchAudio **2.11.0** dengan build yang cocok, gunakan environment itu. Pilih `MODEL_DEVICE=cuda:0` untuk memakai GPU CUDA pertama bila CUDA tersedia. Pilih `cpu` untuk inferensi CPU.
- Untuk memasang build CPU, gunakan environment terpisah agar instalasi CUDA yang sudah ada tetap bisa digunakan.
- Jika perlu memasang build CUDA, gunakan [index resmi PyTorch](https://pytorch.org/get-started/previous-versions/) yang sesuai dengan driver laptop. Pasang Torch dan TorchAudio **2.11.0** dari index CUDA yang sama di environment model, lalu cek versinya. Lewati perintah pemasangan wheel CPU.

Untuk memakai kembali `.venv`, jalankan baris `set` ini.

```bat
set "VA_MODEL_PY=%CD%\.venv\Scripts\python.exe"
```

Untuk membuat environment CPU terpisah, jalankan blok berikut sebagai gantinya.

```bat
py -3.12 -m venv .venv-model
set "VA_MODEL_PY=%CD%\.venv-model\Scripts\python.exe"
"%VA_MODEL_PY%" -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.11.0 torchaudio==2.11.0
```

Jika Anda menyiapkan environment CUDA terpisah, arahkan `VA_MODEL_PY` ke Python di environment tersebut. Setelah pasangan Torch siap, dari root checkout jalankan instalasi berikut tanpa opsi upgrade.

```bat
"%VA_MODEL_PY%" -m pip install -r backend\requirements.txt -r backend\requirements-model.txt
"%VA_MODEL_PY%" -c "import torch,torchaudio; print('Torch',torch.__version__,'TorchAudio',torchaudio.__version__,'CUDA tersedia',torch.cuda.is_available())"
```

## Unduh model dan jalankan backend

Opt-in model memakai `MODEL_DEVICE=cpu` atau konfigurasi CUDA di `backend\.env` atau CMD. `MODEL_CACHE_DIR` opsional. Default adalah `%USERPROFILE%\.cache\voiceattend\model`. Gunakan path absolut ke cache di luar repository. Untuk memakai GPU CUDA pertama, jalankan perintah berikut di CMD yang akan menjalankan backend. Untuk uji CPU, gunakan `set "MODEL_DEVICE=cpu"`.

```bat
set "MODEL_DEVICE=cuda:0"
```

Kemudian unduh cache dan jalankan backend dari CMD yang sama.

```bat
pushd backend
"%VA_MODEL_PY%" -m app.model download
popd
"%VA_MODEL_PY%" backend\run_local.py
```

Perintah unduh mengambil bobot dan konfigurasi revisi yang dipin. Jika transport Xet gagal, jalankan `set "HF_HUB_DISABLE_XET=1"` dan ulangi unduhan melalui HTTPS dengan verifikasi TLS tetap aktif. Startup memuat cache lokal saja, satu kali dalam proses backend. Jika unduhan belum lengkap atau startup gagal, perbaiki cache atau instalasi lalu restart. `GET /api/v1/health/live` tetap tersedia. `GET /api/v1/health` melaporkan `not_checked` saat model tidak dikonfigurasi, `loading` saat inisialisasi berlangsung, `unavailable` jika gagal, dan `ready` setelah pemuatan berhasil. Jika model dikonfigurasi dan belum siap, readiness mengembalikan HTTP 503. Pemeriksaan kualitas tetap dapat dipakai. Konfigurasi database dan Storage hanya memengaruhi readiness layanan tersebut.

Untuk pengujian kualitas saja, biarkan `MODEL_DEVICE` kosong dan jalankan `.venv\Scripts\python.exe backend\run_local.py`.

## Pemeriksaan audio dan embedding

Di CMD kedua, ganti path contoh dengan rekaman lokal. Permintaan multipart ini hanya dikirim ke backend loopback.

```bat
curl.exe --noproxy "*" -sS -w "\nHTTP %{http_code}\n" -F "audio=@C:\path\to\private.wav" http://127.0.0.1:8000/api/v1/audio/quality
```

Respons HTTP 200 memuat `accepted`, `duration_ms`, dan `issues`. Pemeriksaan durasi, RMS, clipping, estimasi durasi ucapan, dan rentang energi memakai satu validator. Estimasi ucapan dan noise adalah heuristik energi per frame, tanpa pengenalan kata atau identitas pembicara. Audio yang lolos memberi `accepted: true` dan daftar isu kosong. Audio kosong atau rusak menghasilkan HTTP 422. Jika FFmpeg tidak tersedia, endpoint mengembalikan HTTP 503. Audio yang lolos hanya berarti kualitasnya diterima.

Uji embedding menjalankan inferensi dalam proses lokal yang terpisah dan membaca cache yang sama. Atur kembali `VA_MODEL_PY` dari root checkout di CMD kedua dan gunakan konfigurasi device serta cache yang sama. Contoh berikut memakai GPU pertama. Ganti `cuda:0` dengan `cpu` untuk uji CPU. Perintah membaca audio lokal tanpa mengunggahnya ke Supabase.

```bat
set "MODEL_DEVICE=cuda:0"
pushd backend
"%VA_MODEL_PY%" -m app.model embedding "C:\path\to\private.wav"
popd
```

Keluaran hanya memuat ringkasan kualitas, dimensi, validitas nilai, dan norma L2. Untuk uji voiceprint tanpa rekaman pribadi, jalankan tes model nyata yang memakai tiga klip sintetis dan cache yang sudah diisi. Keluaran yang diharapkan adalah tes lulus untuk embedding dan voiceprint 192 dimensi, semua nilai finite, dan norma L2 mendekati 1.

```bat
set "VOICEATTEND_TEST_MODEL_CACHE=%USERPROFILE%\.cache\voiceattend\model"
pushd backend
"%VA_MODEL_PY%" -m unittest discover -s tests -p test_model.py -v
popd
```

Jika memakai `MODEL_CACHE_DIR` khusus, arahkan `VOICEATTEND_TEST_MODEL_CACHE` ke direktori yang sama. Tes model hanya memeriksa embedding 192 dimensi yang finite dan ternormalisasi serta voiceprint dari tiga rekaman. Pengujian satu klip atau waveform sintetis tidak mengukur akurasi speaker verification.

## Hasil aktual di Codex Cloud

Revisi SpeechBrain ECAPA-TDNN `0f99f2d0ebe89ac095bcc5903c4dd8f72b367286` diuji dengan bobot nyata pada CPU menggunakan tiga klip sintetis. Embedding dan voiceprint sama-sama berdimensi 192, seluruh nilainya finite, dan norma L2 mendekati 1 hingga enam angka desimal. Suite menghasilkan **33 tes lulus dan 4 dilewati**. Tes yang dilewati adalah integrasi sesi karena fixture PostgreSQL lokal tidak dikonfigurasi. Windows dan CUDA tidak diuji dalam suite Cloud ini.

## Hasil uji manual yang dilaporkan pengguna

Pengguna menjalankan uji manual pada Windows dengan RTX 5050, Torch dan TorchAudio `2.11.0+cu128`, serta `MODEL_DEVICE=cuda:0`. Hasil ini berasal dari laporan pengguna.

| Pemeriksaan | Hasil aktual |
| --- | --- |
| Health | `database=ready`, `storage=ready`, `model=ready` |
| Endpoint kualitas audio | HTTP 200, `accepted=true`, `duration_ms=8341`, `issues=[]` |
| CLI embedding | `model=ready`, 192 dimensi, `finite=True`, norma L2 `1.0` |

Pengujian tersebut memeriksa keluaran model. Akurasi speaker verification belum diukur.

## Provenance

Pemeriksaan ulang sumber mencakup modul dekode, kualitas, model, pengaturan, agregasi voiceprint, dan YAML model. Implementasi mempertahankan konstanta dan perilaku yang dijelaskan dalam [audit model](model-audit.md). Sumber referensi adalah [Space VoiceAttend pada commit `04cae57f985f2af93f9b57641e74885a365739d5`](https://huggingface.co/spaces/Aozoraa/voiceattend/tree/04cae57f985f2af93f9b57641e74885a365739d5). Audit tidak menemukan deklarasi lisensi kode pada commit tersebut. Implementasi backend ditulis ulang tanpa menyalin modul Space. Model menggunakan [SpeechBrain ECAPA-TDNN pada revisi `0f99f2d0ebe89ac095bcc5903c4dd8f72b367286`](https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb/tree/0f99f2d0ebe89ac095bcc5903c4dd8f72b367286), dengan lisensi Apache-2.0 sebagaimana dicatat pada kartu model. Audio contoh Space tidak digunakan.
