# Uji pendaftaran suara di Windows CMD

Sesuaikan contoh path checkout Windows `C:\proyek\aol-deeplearning` dengan lokasi aktual.

Uji sukses **membuat satu mahasiswa, satu profil suara, dan tiga objek privat di Supabase**. Data mahasiswa, profil, dan ketiga rekaman disimpan secara permanen selama demo. Jangan hapus data atau rekaman itu setelah uji. Gunakan proyek dan identitas uji yang Anda berwenang gunakan. Pilih NIM uji 10 digit yang Anda tentukan sendiri dan belum terdaftar. Gunakan tiga rekaman manusia yang berbeda dari orang yang sama dan hanya dengan persetujuannya. Simpan file di luar checkout Git.

## Jalankan backend

Jalankan perintah berikut di **Windows Command Prompt (CMD)** setelah checkout lokal memuat perubahan ini. Gunakan `.venv`, FFmpeg, cache ECAPA, database dan bucket privat `enrollment-audio` yang sudah ada. Siapkan dependency dan cache Whisper mengikuti [konfigurasi Windows CMD](spoken-challenge-migration.md#persiapan-windows-cmd). Build integrasi ini memakai skema spoken challenge yang sudah terpasang serta `SPOKEN_CHALLENGE_KEY` di backend untuk readiness gabungan. Validasi pendaftaran tidak menambahkan migration. Pertahankan konfigurasi PostgreSQL, Storage, dan model dalam `backend\.env`.

```bat
cd /d C:\proyek\aol-deeplearning
where ffmpeg
ffmpeg -version
set "MODEL_DEVICE=cuda:0"
set "STT_DEVICE=cuda:0"
set "STT_CACHE_DIR=%LOCALAPPDATA%\VoiceAttend\whisper-small"
set "FRONTEND_ORIGINS=http://127.0.0.1:5173"
.venv\Scripts\python.exe backend\run_local.py
```

Di CMD kedua, periksa bahwa `database`, `storage`, `model`, dan `stt` berstatus `ready`. Gunakan `STT_DEVICE=cpu` bila GPU tidak cukup untuk kedua model. Biarkan server tetap berjalan.

```bat
curl.exe --noproxy "*" -sS http://127.0.0.1:8000/api/v1/health
```

## Checklist browser

Mulai frontend dari root checkout di CMD kedua, lalu buka `http://127.0.0.1:5173/daftar-suara.html`. Pakai `127.0.0.1` pada kedua origin.

```bat
.venv\Scripts\python.exe -m http.server 5173 --bind 127.0.0.1 --directory frontend
```

1. Gunakan identitas uji baru. Isi nama dan NIM. Klik rekam pada K01 dan ucapkan nama lengkap serta NIM digit per digit, termasuk nol awal. Baca K02 dan K03 sesuai teks yang ditampilkan. Semua klip perlu lolos kualitas. Tombol simpan baru menghasilkan **Profil suara tersimpan** setelah backend mengembalikan 201.
2. Dengan identitas uji lain, ganti satu klip dengan ucapan berbeda yang masih terdengar jelas. Kualitas dapat lolos, tetapi submit harus menampilkan 422 `AUDIO_SPEECH_MISMATCH` dan menandai slotnya. Periksa daftar mahasiswa dengan NIM uji itu sebelum mengganti klip. Rekam ulang slot yang gagal saja dan pastikan dua klip lainnya masih tersedia. Request pengganti menggunakan key baru.
3. Untuk menguji retry STT sebelum ada unggahan permanen, jalankan backend dengan `STT_DEVICE` sementara kosong dan pastikan variabel tersebut tidak diisi dari `backend\.env`. Submit tiga klip yang kualitasnya sudah lolos. UI akan menampilkan `STT_UNAVAILABLE` dan mempertahankan data serta klip. Biarkan tab tetap terbuka. Setelah Whisper siap kembali, tekan **Coba simpan lagi**. Jika perlu memeriksa panel Network, cocokkan `Idempotency-Key` dan field dari request yang sama tanpa mengekspor log jaringan. Pendaftaran yang berhasil hanya menghasilkan satu profil dan tiga objek privat pada operasi ini.
4. Pada K01, coba nama yang tidak umum atau terdiri dari beberapa kata. Perbedaan ejaan nama dan bentuk transkripsi NIM, termasuk nol awal yang hilang, tidak menggagalkan klip jika frasa tetap dan kedua isian terbaca. Coba juga mengosongkan salah satu isian, menghilangkan salah satu frasa, atau menukar urutan frasa. K01 harus ditandai untuk rekam ulang. Uji urutan angka yang berubah pada K03 secara terpisah.

## Cara backend mencocokkan ucapan

- Kualitas audio untuk ketiga klip diperiksa lebih dahulu. Backend menjalankan Whisper small multilingual dengan adapter yang sama seperti absensi, dalam bahasa Indonesia dengan `beam_size=5`. Teks panduan dan identitas hanya masuk ke pembanding setelah transkripsi. Transkrip tidak disimpan atau ditampilkan.
- Normalisasi memakai Unicode NFKC, case folding, serta pemisahan kata pada tanda baca dan spasi. K01 mencari **Nama saya** lalu **nomor induk mahasiswa saya**. Frasa kedua mengizinkan satu substitusi pada kata **induk** atau **mahasiswa**. Harus ada setidaknya satu kata atau angka di antara kedua frasa dan setelah frasa kedua. Pengulangan frasa panduan saja tidak dihitung sebagai isian. Isi kedua bagian tidak dibandingkan dengan nama atau NIM formulir dan tidak dinilai dengan WER. Pemeriksaan ini memastikan ada isian ucapan. Kebenaran identitas tidak diverifikasi dari klip.
- Untuk K02, konfigurasi eksperimental menerima WER maksimal **20%** dan cakupan kata berurutan minimal **85%**. WER menghitung sisipan, penghapusan, dan substitusi kata dibagi jumlah kata panduan. Cakupan adalah panjang subsekuens kata cocok terpanjang dibagi jumlah kata panduan. K02 juga mewajibkan frasa **Deep Learning**. Contoh pada kalimat K02 yang terdiri dari 12 kata, satu substitusi kecil plus satu kata sisipan bisa lolos. Dua kata yang hilang masih masuk batas WER, tetapi cakupannya 10/12 dan ditolak. Cakupan saja akan membiarkan terlalu banyak sisipan, sementara WER saja dapat menerima bagian panduan yang terlalu banyak hilang.
- K03 memeriksa urutan tepat satu sampai sepuluh dalam bentuk ejaan atau angka yang dipisahkan, termasuk `sepuluh` atau `10`. Gabungan angka tanpa pemisah, angka yang hilang atau tambahan, dan ucapan kosong tidak lolos.

Aturan ini belum dikalibrasi pada rekaman manusia. Uji apakah Whisper tetap menangkap kedua frasa dan keberadaan isian pada nama langka, aksen berbeda, dan NIM dengan digit berulang atau nol awal. Pencocokan teks menilai hasil yang dikenali Whisper. ECAPA saat ini membentuk voiceprint dari rata-rata tiga embedding tanpa pemeriksaan konsistensi speaker antarklip. Sebelum menambah pemeriksaan itu, ukur distribusi kemiripan pasangan klip dari speaker yang sama dan berbeda pada data pendaftaran. Threshold absensi belum bisa digunakan sebagai ambang konsistensi. Gunakan tiga klip dari orang yang sama pada uji demo.

## Periksa kualitas, daftar, dan ulangi permintaan

Simpan skrip berikut sebagai `%TEMP%\voiceattend-enrollment-demo.py` melalui Notepad dengan tipe **All Files**. Skrip membaca file dari path lokal yang dimasukkan pengguna. Nama file multipart menggunakan label slot, sehingga path dan nama asli file tidak dikirim. Skrip hanya mencetak status, kode galat bila tersedia, dan ID hasil pendaftaran. Secret, cookie, embedding, dan URL privat tidak dicetak.

Masukkan nama identitas uji sepanjang 1–60 karakter setelah spasi tepi dibuang dan NIM uji tepat 10 digit ASCII, termasuk nol di awal jika ada. Baca naskah persetujuan, lalu ketik `YA` jika setuju. Skrip mengirim `consent_accepted=true` dan versi `demo-v1` dari backend, beserta tepat satu klip per field `audio_1`, `audio_2`, dan `audio_3` untuk K01–K03.

```bat
notepad "%TEMP%\voiceattend-enrollment-demo.py"
```

```python
from pathlib import Path
from time import sleep
from uuid import uuid4

import httpx

from app.audio import MAX_AUDIO_BYTES
from app.enrollment import CONSENT_TEXT, CONSENT_VERSION

base = "http://127.0.0.1:8000/api/v1"
clips = []
with httpx.Client(base_url=base, trust_env=False, timeout=210) as client:
    prompts = client.get("/enrollments/prompts")
    prompts.raise_for_status()
    print("Panduan K01 memakai nama lengkap dan NIM uji. Baca NIM digit per digit.")
    for prompt in prompts.json()["data"]["slots"]:
        print(prompt["code"], prompt["template"])
    for slot in range(1, 4):
        label = f"K{slot:02}"
        path = Path(input(f"Path privat {label}: ").strip().strip('"'))
        try:
            with path.open("rb") as audio:
                data = audio.read(MAX_AUDIO_BYTES + 1)
        except OSError:
            raise SystemExit(f"{label} tidak dapat dibaca.") from None
        if len(data) > MAX_AUDIO_BYTES:
            raise SystemExit(f"{label} melebihi batas ukuran.")

        clip = (label, data)
        quality = client.post("/audio/quality", files={"audio": clip})
        payload = quality.json()
        print(label, "HTTP", quality.status_code, "hasil", payload.get("data", {}).get("accepted"),
              "isu", payload.get("data", {}).get("issues") or payload.get("error", {}).get("error_code"))
        if quality.status_code != 200 or not payload["data"]["accepted"]:
            raise SystemExit("Perbaiki klip tersebut dan jalankan ulang sebelum mendaftar.")
        clips.append((f"audio_{slot}", clip))

    name = input("Nama identitas uji: ").strip()
    nim = input("NIM uji yang belum terdaftar: ").strip()
    print(CONSENT_TEXT)
    if input("Ketik YA jika setuju dan ingin menyimpan pendaftaran uji: ") != "YA":
        raise SystemExit("Pendaftaran dibatalkan.")

    form = {"name": name, "nim": nim, "consent_accepted": "true", "consent_version": CONSENT_VERSION}
    headers = {"Idempotency-Key": str(uuid4())}
    while True:
        wait_seconds = 2
        try:
            first = client.post("/enrollments", data=form, files=clips, headers=headers)
            error = first.json().get("error", {})
            print("Daftar", first.status_code, error.get("error_code", ""), error.get("details", {}).get("slots", {}))
            if first.status_code != 503 and error.get("error_code") != "REQUEST_IN_PROGRESS":
                break
            retry_after = first.headers.get("Retry-After", "")
            if retry_after.isdecimal():
                wait_seconds = int(retry_after)
        except httpx.RequestError:
            print("Hasil belum terkonfirmasi.")
        if input("Ketik ULANG untuk mengirim payload dan key yang sama: ") != "ULANG":
            raise SystemExit("Sebelum memulai operasi baru, periksa NIM uji di daftar mahasiswa.")
        sleep(wait_seconds)
    first.raise_for_status()
    student = first.json()["data"]["student"]
    print("ID mahasiswa", student["id"])

    replay = client.post("/enrollments", data=form, files=clips, headers=headers)
    print("Replay", replay.status_code, "hasil sama", first.json() == replay.json())
    duplicate = client.post(
        "/enrollments", data=form, files=clips, headers={"Idempotency-Key": str(uuid4())},
    )
    print("Duplikat", duplicate.status_code, duplicate.json().get("error", {}).get("error_code"))

    listing = client.get("/students", params={"q": nim, "limit": 10})
    listing.raise_for_status()
    items = listing.json()["data"]["items"]
    print("Daftar mahasiswa", listing.status_code, "ID ditemukan", any(item["id"] == student["id"] for item in items))
```

Jalankan dari CMD kedua dengan Python dari `.venv` yang sama.

```bat
cd /d C:\proyek\aol-deeplearning
pushd backend
..\.venv\Scripts\python.exe -c "import runpy,sys; runpy.run_path(sys.argv[1],run_name='__main__')" "%TEMP%\voiceattend-enrollment-demo.py"
popd
```

| Langkah | Hasil HTTP yang diharapkan |
| --- | --- |
| Kualitas K01, K02, K03 | **200** untuk setiap klip yang dapat dibaca. Ketiganya harus memberi `accepted=true` dan `issues=[]` sebelum pendaftaran. |
| Ucapan tidak sesuai | **422** `AUDIO_SPEECH_MISMATCH`, dengan alasan per slot. Gunakan browser untuk mengganti klip tanpa memuat ulang klip lain. |
| STT terganggu | **503** `STT_UNAVAILABLE` atau `STT_BUSY`. Ulangi request menggunakan key dan klip yang sama. |
| Pendaftaran | **201** dengan ID mahasiswa baru. |
| Replay dengan key dan payload yang sama | **201** dengan respons identik dan ID mahasiswa yang sama. |
| NIM yang sama dengan key baru | **409** `NIM_ALREADY_EXISTS`. |
| Daftar mahasiswa | **200** dan memuat ID dari pendaftaran. |

Audio kosong atau rusak menghasilkan **422** `AUDIO_UNREADABLE`. Jika klip dapat dibaca tetapi kualitasnya gagal, pemeriksaan kualitas tetap mengembalikan **200** dengan `accepted=false`, dan skrip berhenti sebelum mendaftar. Backend memeriksa ulang saat submit dan menolak klip yang gagal dengan **422** `AUDIO_QUALITY_FAILED`. Persetujuan yang hilang atau ditolak menghasilkan **422** `CONSENT_REQUIRED`.

Jika pendaftaran timeout atau menghasilkan **503**, gunakan retry di proses yang sama agar payload dan key tetap tersedia. Jika proses sudah ditutup, periksa daftar untuk NIM uji sebelum memulai operasi baru.

Objek yang berhasil disimpan memakai WAV PCM16 mono 16 kHz. Pemeriksaan kualitas sebelum submit membantu memilih klip, dan backend mengulang pemeriksaan saat pendaftaran. Pengujian ini memeriksa alur penyimpanan dan replay tanpa menilai akurasi verifikasi pembicara.

## Hasil uji manual yang dilaporkan pengguna

Pengguna menjalankan uji pada laptop Windows dengan GPU RTX 5050, `MODEL_DEVICE=cuda:0`, dan Supabase remote sebelum validasi ucapan ditambahkan. Hasil di bawah berasal dari laporan pengguna.

| Langkah | Hasil aktual |
| --- | --- |
| Kualitas K01, K02, dan K03 | HTTP 200, `accepted=true` untuk ketiganya |
| Pendaftaran | HTTP 201 |
| Replay dengan `Idempotency-Key` dan payload yang sama | HTTP 201, respons identik |
| NIM yang sama dengan key baru | HTTP 409, `NIM_ALREADY_EXISTS` |
| Daftar mahasiswa | HTTP 200, ID hasil pendaftaran ditemukan |

Ketiga file MP3 awal menghasilkan galat decoding FFmpeg. Setelah dikonversi ke WAV PCM16 mono 16 kHz, ketiga hasil dapat diputar, berhasil didekode, dan lolos validator. Penyebab galat pada file awal belum diketahui. Hasil ini berlaku untuk tiga file yang diuji dan tidak menetapkan dukungan MP3 secara umum.

Alur ini memverifikasi pendaftaran dan persistensi melalui respons HTTP 201, replay identik, serta kemunculan entri di daftar mahasiswa. Akurasi speaker verification belum diukur.
