# Eksperimen kode enam digit dengan STT lokal

CLI ini menguji apakah transkripsi Bahasa Indonesia dapat menangkap enam digit secara utuh. Tidak ada perubahan pada endpoint, keputusan absensi, UI, atau penyimpanan. UI pada baseline masih meminta enam angka bebas dan mengirim `student_id` serta `audio`. API memakai hasil dekode mono 16 kHz yang sama untuk jalur ECAPA. Eksperimen memakai fungsi dekode itu melalui `app.audio.decode_pcm` dan tidak memanggil modul AI kelompok atau service ECAPA.

Baseline eksperimen adalah `origin/main` pada commit `7fa9eb0c9ef5217b9dfecfb2082ad24525bc0709`. Baseline STT adalah Whisper **small multilingual**. Kandidat tunggal adalah **medium multilingual** dari rilis yang sama. Keduanya memakai paket `openai-whisper==20250625`. Metadata rilis ini mencantumkan Python 3.12 dan mendeklarasikan Torch tanpa mematok build. README upstream menyebut cakupan pengujian Python yang lebih lama. Resolver STT dibatasi oleh NumPy backend dan `numba==0.61.2`. [Metadata rilis dan dependensi](https://github.com/openai/whisper/blob/v20250625/pyproject.toml) · [Setup dan model resmi](https://github.com/openai/whisper/tree/v20250625)

| Bagian | Nilai |
| --- | --- |
| Bobot | `small.pt` dan `medium.pt` resmi, multilingual |
| Revisi kode Whisper | `31243bad24cc746f07d4c8bfdd2d974872cb1803` (tag `v20250625`) |
| SHA-256 `small` | `9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794` |
| SHA-256 `medium` | `345ae4da62f9b3d59415adc60127b97c714f32e89e936602e85993674d08dcb1` |
| Pipeline | `whisper-small-id-mono16k-six-digits-v2` atau `whisper-medium-id-mono16k-six-digits-v2` |
| Inferensi | `language=id`, `task=transcribe`, temperatur 0, tanpa prompt, dengan FP32 pada CPU dan FP16 pada CUDA |

SHA-256 berasal dari [registri model pada revisi resmi](https://github.com/openai/whisper/blob/31243bad24cc746f07d4c8bfdd2d974872cb1803/whisper/__init__.py). Bobot diunduh secara eksplisit dari host resmi `openaipublic.azureedge.net` dan diverifikasi sebelum masuk cache. CLI memverifikasi ulang checksum saat memuat cache. Inferensi memuat satu model per proses, berjalan sinkron di CLI di luar event loop backend, dan hanya membaca file lokal. Unduhan hanya mengambil bobot. Audio tidak dikirim ke API eksternal.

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

Bandingkan versi sebelum dan sesudah pemasangan. Siapkan ruang sekitar 500 MB untuk bobot `small` dan sekitar 1,5 GB untuk `medium`, ditambah ruang sementara saat download. Cache kedua model terpisah dari cache ECAPA. Tanpa `--cache-dir`, CLI memakai subdirektori `whisper-small` atau `whisper-medium` di cache VoiceAttend. Subperintah `download` memakai verifikasi TLS bawaan dan tidak memerlukan audio. Jika host tidak dapat diakses, bobot resmi yang sama bisa disalin ke cache dari perangkat yang dapat mengunduhnya. Pertahankan nama file resmi model yang dipilih dan biarkan CLI memeriksa checksum.

```bat
pushd backend
..\.venv\Scripts\python.exe -m app.spoken_challenge --model small --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-small" download
..\.venv\Scripts\python.exe -m app.spoken_challenge --model small --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-small" --device cuda:0 transcribe "C:\uji-stt\klip-01.wav"
popd
```

Ganti `--device cuda:0` dengan `--device cpu` untuk CPU. `transcribe` menampilkan transkrip dan hasil ekstraksi pada terminal lokal. Kode yang tidak dapat diekstrak dikembalikan sebagai `null`. Simpan klip dan keluaran yang mengandung transkrip di luar repository.

## Evaluasi manual tiga pembicara

Minta persetujuan setiap pembicara sebelum merekam. Gunakan label anonim `p1`, `p2`, dan `p3`. Masing-masing membaca enam kode pada template, digit per digit. Rekam tiap kode sebagai klip terpisah. Nol awal tetap diucapkan. Tambahkan satu klip ucapan tanpa angka dari masing-masing pembicara. Totalnya **18 rekaman kode baru dan 3 rekaman tanpa angka**.

Simpan klip dan manifest UTF-8 di luar Git, misalnya di `C:\uji-stt`. Path relatif dihitung dari lokasi CSV. Catat kode yang benar-benar diucapkan pada `spoken_code` dan kode yang ditampilkan pada `expected_code`. Jika pembicara salah baca, tulis ucapan aktual atau rekam ulang untuk memperoleh set cocok. Untuk ucapan tanpa angka, biarkan `spoken_code` kosong. `expected_code` tetap berisi challenge yang ditampilkan pada uji itu. Pertahankan kedua kolom sebagai teks jika memakai spreadsheet.

Template berikut memuat 21 file baru. Dua baris `derived` adalah contoh tambahan yang memakai ulang audio dan hasil STT dari baris `original`. Keduanya mengubah tepat satu digit pada challenge dan tidak dihitung sebagai rekaman independen atau sampel latency baru. Header tiga kolom lama tetap dapat dipakai untuk baris `original` saja.

```csv
audio_path,spoken_code,expected_code,case_type
p1-01.wav,012345,012345,original
p1-02.wav,472916,472916,original
p1-03.wav,447296,447296,original
p1-04.wav,000111,000111,original
p1-05.wav,908207,908207,original
p1-06.wav,583062,583062,original
p1-tanpa-angka.wav,,012345,original
p2-01.wav,012345,012345,original
p2-02.wav,472916,472916,original
p2-03.wav,447296,447296,original
p2-04.wav,000111,000111,original
p2-05.wav,908207,908207,original
p2-06.wav,583062,583062,original
p2-tanpa-angka.wav,,012345,original
p3-01.wav,012345,012345,original
p3-02.wav,472916,472916,original
p3-03.wav,447296,447296,original
p3-04.wav,000111,000111,original
p3-05.wav,908207,908207,original
p3-06.wav,583062,583062,original
p3-tanpa-angka.wav,,012345,original
p1-01.wav,012345,012346,derived
p2-04.wav,000111,000112,derived
```

Jika kedua rekaman lama `000111` masih tersedia, tambahkan sebagai kasus `regression` dengan nama file lokal masing-masing. Buang dua baris berikut dari manifest yang dijalankan jika file aslinya tidak tersedia. Laporan historis di bawah tetap berlaku.

```csv
regresi-000111-01.wav,000111,000111,regression
regresi-000111-02.wav,000111,000111,regression
```

Dari root checkout di CMD, gunakan bobot yang sudah disiapkan dan perangkat yang sama untuk semua klip dalam satu run.

```bat
cd /d C:\Users\Nathania\Downloads\aol-deeplearning-transfer
pushd backend
..\.venv\Scripts\python.exe -m app.spoken_challenge --model small --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-small" --device cuda:0 evaluate "C:\uji-stt\manifest.csv"
popd
```

Kode challenge tidak diberikan ke model. Setelah transkripsi, normalisasi menerima angka ASCII atau kata `nol`/`kosong`, `satu` sampai `sembilan`. Spasi dan tanda baca boleh memisahkan digit dalam satu rangkaian. Teks biasa seperti “Saya hadir, kode saya” boleh berada di luar rangkaian. Kata pemisah di tengah tidak boleh menjahit dua rangkaian pendek. Angka lebih, kurang, rangkaian kedua, digit non-ASCII, dan ungkapan bilangan bertingkat seperti “dua belas” ditolak.

- `extraction.original` membandingkan ekstraksi dengan ucapan aktual, terlepas dari kode challenge. `exact_code_rate` membagi `exact_matches` dengan `digit_recordings`, termasuk galat teknis pada rekaman kode dalam penyebut. Ucapan tanpa angka dilaporkan terpisah sebagai `no_code_rejected` jika tidak ada ekstraksi atau `no_code_extracted` jika muncul kode. Regresi lama ada di `extraction.regression`.
- `challenge` melaporkan `true_accepts`, `false_accepts`, `true_rejects`, dan `false_rejects` untuk `original`, `derived`, dan `regression` secara terpisah. Penerimaan salah mencakup kode salah yang diterima, termasuk bila STT menghasilkan exact challenge saat ucapan tidak berisi angka. Hanya kasus yang berhasil diproses masuk hitungan keputusan. `derived_skipped` menghitung turunan yang tidak dapat dinilai karena audio asli gagal diproses.
- `errors` dan `error_cases` melaporkan galat teknis per rekaman. Nomor kasus dimulai dari 1 untuk baris data pertama. Galat teknis membuat CLI keluar dengan status 1. Evaluasi mencetak agregat tanpa path, kode, atau transkrip per klip.
- Catat `model_load_ms` terpisah dari p50/p95 dekode, ASR, dan pemrosesan klip pada `latency.original` dan `latency.regression`. Pengukuran klip memasukkan inferensi pertama. Persentil memakai *nearest rank* pada klip yang berhasil diproses. Catat perangkat dan versi Torch. Tiga pembicara memberi hasil eksplorasi awal. WER tidak menggantikan kecocokan kode utuh.

## Laporan diagnostik lokal

Tambahkan `--details-output` jika perlu memeriksa keluaran tiap kasus. Pilih file JSON baru pada folder yang sudah ada di luar checkout. CLI menolak path di dalam checkout dan file yang sudah ada. Pilih nama baru untuk run berikutnya.

```bat
cd /d C:\Users\Nathania\Downloads\aol-deeplearning-transfer
pushd backend
..\.venv\Scripts\python.exe -m app.spoken_challenge --model small --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-small" --device cuda:0 evaluate "C:\uji-stt\manifest.csv" --details-output "C:\uji-stt\details-run-01.json"
popd
```

JSON berisi satu objek per baris data manifest dalam urutan yang sama. Field-nya adalah `case` (dimulai dari 1), `case_type`, `spoken_code`, `expected_code`, `transcript`, `extracted_code`, `extraction_match`, `challenge_decision` (`accepted` atau `rejected`), dan `technical_error`. Jika pemrosesan gagal, transkrip, ekstraksi, kecocokan, dan keputusan bernilai `null`, dengan kode galat teknis yang sama pada kasus turunan terkait. Untuk ucapan tanpa kode yang berhasil diproses, `extraction_match: true` berarti tidak ada kode yang diekstrak. Kasus turunan memakai hasil STT audio asli dari run yang sama. Laporan tidak menjalankan inferensi tambahan.

Terminal evaluasi tetap menampilkan agregat. File rinci memuat kode dan transkrip, jadi simpan di perangkat lokal di luar Git dan perlakukan seperti manifest pribadi.

## Hasil manual yang dilaporkan pengguna

Lingkungan yang dilaporkan adalah Windows dengan RTX 5050 dan CUDA. Whisper small berhasil dimuat dengan checksum bobot resmi yang cocok. Berikut hasil untuk satu pembicara.

| Kode yang diucapkan | Keluaran yang dilaporkan | Hasil ekstraksi |
| --- | --- | --- |
| `012345` | `012345` | `012345` |
| `472916` | `472916` | `472916` |
| `447296` | `4.47.296` | `447296` |
| `000111`, rekaman pertama | `0000111` | `null` |
| `000111`, rekaman kedua | `00111` | `null` |
| Ucapan tanpa kode | Ucapan tanpa kode | `null` |

Pemuatan model yang dilaporkan sekitar **7–9 detik per proses**. Pemrosesan per klip yang dilaporkan sekitar **1,76–3,61 detik**. Angka tersebut adalah rentang pengamatan, tanpa rincian persentil atau pengukuran terpisah untuk dekode dan ASR.

Pengguna juga melaporkan warning NumPy bahwa array yang diberikan ke Whisper tidak writable. Adapter STT sekarang membuat salinan float32 yang writable dan C-contiguous. Tes dengan input read-only sudah memeriksa buffer yang diterima Whisper melalui mock. Ulangi uji dengan bobot nyata di laptop untuk memeriksa apakah warning hilang. Lihat [desain spoken challenge](spoken-challenge-design.md#readiness-runtime-dan-salinan-audio).

Dua rekaman `000111` tetap dihitung sebagai hasil gagal ekstraksi. Hasil tanpa kode menguji penolakan. Sampel ini belum cukup untuk mengestimasi akurasi, mengukur kelayakan umum, atau menentukan kebijakan digit berulang.

### Evaluasi batch dan uji terpisah yang dilaporkan pengguna

Pada evaluasi batch, **15 dari 18** rekaman kode cocok dan **3 gagal**. Ketiga rekaman tanpa angka tidak menghasilkan kode. Kedua kasus `derived` ditolak. Hitungan ini menggambarkan sampel pilot.

Untuk kode `000111`, P01 dan P03 terbaca benar saat klip diuji terpisah, sedangkan klip P02 ditranskripsikan sebagai `999111`. Hasil uji terpisah ini tidak menetapkan keluaran tiap kasus dalam batch. Gunakan file diagnostik dari run batch itu sendiri untuk menelusuri tiga kegagalan. Dua hasil regresi sebelumnya (`0000111` dan `00111`) tetap tercatat di atas.

#### Rincian run baseline `small`

Pengguna melaporkan run dengan 21 rekaman dari tiga pembicara. Dari 18 rekaman kode, 15 cocok utuh dan 3 gagal. Ketiga rekaman tanpa kode tidak menghasilkan kode. Dua kasus turunan ditolak. Tidak ada galat teknis.

| Kasus | Diucapkan | Hasil yang dilaporkan |
| --- | --- | --- |
| P01 | `908207` | `908227` |
| P02 | `000111` | `999111` |
| P03 | `908207` | Transkrip `9108207`, ekstraksi `null` |

Latency klip pada run terakhir memiliki p50 **527 ms** dan p95 **1.562,5 ms**. Pemuatan model **28.418,7 ms** dicatat terpisah. Hasil ini melengkapi pengamatan uji klip terpisah di atas. Sampel kecil ini belum cukup untuk memutuskan integrasi.

## Pembanding `medium` di Windows CMD

`medium` menguji model multilingual yang lebih besar dengan estimasi VRAM resmi sekitar **5 GB**, dibandingkan **2 GB** untuk `small`. Perkiraan tersebut memberi ruang nominal pada RTX 5050 8 GB untuk pengujian, tetapi kebutuhan gabungan dengan ECAPA, driver dan proses lain belum diukur. `medium` memakai sekitar **769 juta parameter** dibandingkan **244 juta** pada `small`. Angka upstream bukan pengukuran latency atau akurasi kode Indonesia di laptop ini. [Tabel model Whisper resmi](https://github.com/openai/whisper/blob/31243bad24cc746f07d4c8bfdd2d974872cb1803/README.md#available-models-and-languages)

Gunakan venv CUDA dan perangkat yang sama. Selesaikan proses `small` sebelum menjalankan `medium`. Jalankan keduanya dalam kondisi perangkat yang setara, dengan urutan manifest, rekaman, dan kode ekspektasi yang sama. Gunakan manifest baseline yang memuat 21 rekaman dan dua baris turunan yang sama. Uji kebutuhan memori bersama ECAPA secara terpisah sebelum mempertimbangkan integrasi. Jika CUDA kehabisan memori, catat kegagalan pada konfigurasi itu. Perbandingan CPU adalah run terpisah.

Dari root checkout jalankan perintah berikut. Unduhan `medium` eksplisit. Nama file laporan baru memisahkan hasil pengulangan baseline dan kandidat dari laporan sebelumnya; pilih nama lain bila file itu sudah ada.

```bat
pushd backend
..\.venv\Scripts\python.exe -m app.spoken_challenge --model medium --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-medium" download
..\.venv\Scripts\python.exe -m app.spoken_challenge --model small --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-small" --device cuda:0 evaluate "C:\uji-stt\manifest.csv" --details-output "C:\uji-stt\details-small-compare-01.json"
..\.venv\Scripts\python.exe -m app.spoken_challenge --model medium --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-medium" --device cuda:0 evaluate "C:\uji-stt\manifest.csv" --details-output "C:\uji-stt\details-medium-compare-01.json"
popd
```

Bandingkan kecocokan enam digit utuh, penolakan klip tanpa kode dan kasus turunan, galat teknis, serta p50/p95 klip dan waktu muat model. Simpan agregat terminal untuk kedua run. Konfigurasi decoding, normalisasi, dan pencocokan sama. Kode challenge tetap hanya dipakai setelah transkripsi.

### Perbandingan model yang dilaporkan pengguna

Kedua model diuji pada 18 rekaman kode dari tiga pembicara, dengan tiga rekaman per kode. Hasil exact match yang dilaporkan sebagai berikut.

| Kode | `small` | `medium` |
| --- | ---: | ---: |
| `012345` | 3/3 | 3/3 |
| `472916` | 3/3 | 1/3 |
| `447296` | 3/3 | 3/3 |
| `000111` | 2/3 | 0/3 |
| `908207` | 1/3 | 3/3 |
| `583062` | 3/3 | 3/3 |
| **Total** | **15/18** | **13/18** |

Keduanya menolak tiga rekaman tanpa kode. Hasil ini bersifat eksploratif dan belum mengestimasi akurasi umum.

## Perbandingan decoding small di Windows CMD

Baseline memanggil API Python `model.transcribe()` dengan temperatur skalar `0.0` tanpa `beam_size`. Pada rilis `20250625`, `DecodingOptions.beam_size` default ke `None`, sehingga model memilih `GreedyDecoder`. Default `beam_size=5` yang tercantum pada CLI resmi Whisper tidak diterapkan oleh panggilan API Python ini. Temperatur skalar hanya mencoba satu nilai, jadi eksperimen ini tidak menambah fallback sampling. [Pemilihan decoder resmi](https://github.com/openai/whisper/blob/31243bad24cc746f07d4c8bfdd2d974872cb1803/whisper/decoding.py#L546) · [API dan CLI transcribe resmi](https://github.com/openai/whisper/blob/31243bad24cc746f07d4c8bfdd2d974872cb1803/whisper/transcribe.py)

`--decoding greedy` tetap default. Satu pembanding, `--model small --decoding beam5`, meneruskan `beam_size=5` pada bobot `small` yang sama. Bahasa Indonesia, temperatur, preprocessing, normalisasi, dan pencocokan tetap sama. Kode ekspektasi hanya dibandingkan setelah transkripsi. Agregat JSON menampilkan `decoding_profile` serta `beam_size` (`null` untuk greedy, `5` untuk beam5).

Dari root checkout jalankan perintah berikut secara berurutan. Gunakan manifest, urutan klip, dan perangkat yang sama. Tidak perlu mengunduh bobot baru. Pilih dua nama laporan baru di luar checkout dan simpan agregat terminal dari masing-masing run. Bandingkan exact match per kode dan keseluruhan, kasus tanpa kode, galat teknis, serta latency. Data pilot tetap terbatas pada tiga pembicara.

```bat
pushd backend
..\.venv\Scripts\python.exe -m app.spoken_challenge --model small --decoding greedy --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-small" --device cuda:0 evaluate "C:\uji-stt\manifest.csv" --details-output "C:\uji-stt\details-small-greedy-01.json"
..\.venv\Scripts\python.exe -m app.spoken_challenge --model small --decoding beam5 --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-small" --device cuda:0 evaluate "C:\uji-stt\manifest.csv" --details-output "C:\uji-stt\details-small-beam5-01.json"
popd
```
