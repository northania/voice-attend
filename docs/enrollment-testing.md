# Uji pendaftaran suara di Windows CMD

Uji sukses **membuat satu mahasiswa, satu profil suara, dan tiga objek privat di Supabase**. Data mahasiswa, profil, dan ketiga rekaman disimpan secara permanen selama demo. Jangan hapus data atau rekaman itu setelah uji. Gunakan proyek dan identitas uji yang Anda berwenang gunakan. Pilih NIM uji 10 digit yang Anda tentukan sendiri dan belum terdaftar. Gunakan tiga rekaman manusia yang berbeda dari orang yang sama dan hanya dengan persetujuannya. Simpan file di luar checkout Git.

## Jalankan backend

Jalankan perintah berikut di **Windows Command Prompt (CMD)** dari `C:\Users\Nathania\Downloads\VoiceAttend`. Gunakan `.venv`, FFmpeg, dan cache model yang sudah tersedia. Pertahankan pengaturan PostgreSQL dan Storage di `backend\.env`, serta gunakan database dan bucket privat `enrollment-audio` yang sudah ada. Skema yang terpasang sudah cukup untuk uji ini.

```bat
cd /d C:\Users\Nathania\Downloads\VoiceAttend
git fetch origin
git switch feat/voice-enrollment
git pull --ff-only origin feat/voice-enrollment
where ffmpeg
ffmpeg -version
set "MODEL_DEVICE=cuda:0"
.venv\Scripts\python.exe backend\run_local.py
```

Di CMD kedua, periksa status backend. Lanjutkan saat `database`, `storage`, dan `model` berstatus `ready`. Biarkan server tetap berjalan.

```bat
curl.exe --noproxy "*" -sS http://127.0.0.1:8000/api/v1/health
```

## Periksa kualitas, daftar, dan ulangi permintaan

Simpan skrip berikut sebagai `%TEMP%\voiceattend-enrollment-demo.py` melalui Notepad dengan tipe **All Files**. Skrip membaca file dari path lokal yang dimasukkan pengguna. Nama file multipart menggunakan label slot, sehingga path dan nama asli file tidak dikirim. Skrip hanya mencetak status, kode galat bila tersedia, dan ID hasil pendaftaran. Secret, cookie, embedding, dan URL privat tidak dicetak.

Masukkan nama identitas uji sepanjang 1–60 karakter setelah spasi tepi dibuang dan NIM uji tepat 10 digit ASCII, termasuk nol di awal jika ada. Baca naskah persetujuan, lalu ketik `YA` jika setuju. Skrip mengirim `consent_accepted=true` dan versi `demo-v1` dari backend, beserta tepat satu klip per field `audio_1`, `audio_2`, dan `audio_3` untuk K01–K03.

```bat
notepad "%TEMP%\voiceattend-enrollment-demo.py"
```

```python
from pathlib import Path
from uuid import uuid4

import httpx

from app.audio import MAX_AUDIO_BYTES
from app.enrollment import CONSENT_TEXT, CONSENT_VERSION

base = "http://127.0.0.1:8000/api/v1"
clips = []
with httpx.Client(base_url=base, trust_env=False, timeout=180) as client:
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
    first = client.post("/enrollments", data=form, files=clips, headers=headers)
    print("Daftar", first.status_code, first.json().get("error", {}).get("error_code", ""))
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
cd /d C:\Users\Nathania\Downloads\VoiceAttend
pushd backend
..\.venv\Scripts\python.exe -c "import runpy,sys; runpy.run_path(sys.argv[1],run_name='__main__')" "%TEMP%\voiceattend-enrollment-demo.py"
popd
```

| Langkah | Hasil HTTP yang diharapkan |
| --- | --- |
| Kualitas K01, K02, K03 | **200** untuk setiap klip yang dapat dibaca. Ketiganya harus memberi `accepted=true` dan `issues=[]` sebelum pendaftaran. |
| Pendaftaran | **201** dengan ID mahasiswa baru. |
| Replay dengan key dan payload yang sama | **201** dengan respons identik dan ID mahasiswa yang sama. |
| NIM yang sama dengan key baru | **409** `NIM_ALREADY_EXISTS`. |
| Daftar mahasiswa | **200** dan memuat ID dari pendaftaran. |

Audio kosong atau rusak menghasilkan **422** `AUDIO_UNREADABLE`. Jika klip dapat dibaca tetapi kualitasnya gagal, pemeriksaan kualitas tetap mengembalikan **200** dengan `accepted=false`, dan skrip berhenti sebelum mendaftar. Backend memeriksa ulang saat submit dan menolak klip yang gagal dengan **422** `AUDIO_QUALITY_FAILED`. Persetujuan yang hilang atau ditolak menghasilkan **422** `CONSENT_REQUIRED`.

Jika pendaftaran timeout atau menghasilkan **503**, keberhasilannya belum terkonfirmasi. Periksa daftar untuk NIM uji sebelum mengulangi skrip. Pada integrasi klien, pertahankan key dan payload yang sama saat retry.

Objek yang berhasil disimpan memakai WAV PCM16 mono 16 kHz. Pemeriksaan kualitas sebelum submit membantu memilih klip, dan backend mengulang pemeriksaan saat pendaftaran. Pengujian ini memeriksa alur penyimpanan dan replay tanpa menilai akurasi verifikasi pembicara.

## Hasil uji manual yang dilaporkan pengguna

Pengguna menjalankan uji pada laptop Windows dengan GPU RTX 5050, `MODEL_DEVICE=cuda:0`, dan Supabase remote. Hasil di bawah berasal dari laporan pengguna.

| Langkah | Hasil aktual |
| --- | --- |
| Kualitas K01, K02, dan K03 | HTTP 200, `accepted=true` untuk ketiganya |
| Pendaftaran | HTTP 201 |
| Replay dengan `Idempotency-Key` dan payload yang sama | HTTP 201, respons identik |
| NIM yang sama dengan key baru | HTTP 409, `NIM_ALREADY_EXISTS` |
| Daftar mahasiswa | HTTP 200, ID hasil pendaftaran ditemukan |

Ketiga file MP3 awal menghasilkan galat decoding FFmpeg. Setelah dikonversi ke WAV PCM16 mono 16 kHz, ketiga hasil dapat diputar, berhasil didekode, dan lolos validator. Penyebab galat pada file awal belum diketahui. Hasil ini berlaku untuk tiga file yang diuji dan tidak menetapkan dukungan MP3 secara umum.

Alur ini memverifikasi pendaftaran dan persistensi melalui respons HTTP 201, replay identik, serta kemunculan entri di daftar mahasiswa. Akurasi speaker verification belum diukur.
