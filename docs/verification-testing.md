# Uji verifikasi suara di Windows CMD

Uji ini **membuat sesi dan mencatat percobaan yang tetap tersimpan di Supabase**. Jika model menerima klaim dan database menyimpan hasilnya, catatan kehadiran juga tetap tersimpan. Gunakan proyek dan profil mahasiswa uji yang Anda berwenang gunakan. Siapkan dua klip baru dari mahasiswa yang profilnya dipilih. Rekam untuk uji ini dan jangan gunakan salah satu dari tiga klip pendaftaran. Simpan klip di luar checkout. Untuk uji suara berbeda, gunakan rekaman baru dari orang lain hanya dengan persetujuannya.

## Jalankan backend

Gunakan Windows Command Prompt (CMD) dari `C:\Users\Nathania\Downloads\VoiceAttend`. Gunakan `.venv`, FFmpeg, dan cache model yang sudah tersedia. Pertahankan pengaturan PostgreSQL, Storage, dan `ADMIN_CODE` di `backend\.env`. Uji memakai database, bucket, skema, dan profil suara yang sudah terpasang.

```bat
cd /d C:\Users\Nathania\Downloads\VoiceAttend
git fetch origin
git switch feat/attendance-verification
git pull --ff-only origin feat/attendance-verification
where ffmpeg
ffmpeg -version
set "MODEL_DEVICE=cuda:0"
.venv\Scripts\python.exe backend\run_local.py
```

Di CMD kedua, lanjutkan setelah ketiga status pada readiness menunjukkan `ready`.

```bat
curl.exe --noproxy "*" -sS http://127.0.0.1:8000/api/v1/health
```

## Buat sesi dan kirim verifikasi

Simpan skrip berikut sebagai `%TEMP%\voiceattend-verification-demo.py` melalui Notepad dengan tipe **All Files**. Skrip membaca `ADMIN_CODE` melalui `Settings.load()` dan menyimpan cookie di memori. Client mengirim `Origin: http://127.0.0.1:8000` agar mutasi admin lolos pemeriksaan origin. Header `Origin` memakai skema, host, dan port saja. Path `/api/v1` tetap ada pada URL API. Kode dan cookie tidak ditampilkan. Pilih profil yang sudah terdaftar dengan memasukkan NIM uji. Skrip mencari NIM secara lokal dari hasil `GET /api/v1/students` dan hanya mengirim `student_id` saat verifikasi. Masukkan path rekaman baru ketika diminta. Skrip memakai label multipart yang tetap, tanpa mengirim path atau nama file asli.

```bat
notepad "%TEMP%\voiceattend-verification-demo.py"
```

```python
from datetime import datetime, timedelta
from pathlib import Path
from time import sleep
from uuid import uuid4

import httpx

from app.audio import MAX_AUDIO_BYTES
from app.config import Settings
from app.sessions import WIB


def read_clip(prompt):
    path = Path(input(prompt).strip().strip('"'))
    try:
        with path.open("rb") as clip:
            audio = clip.read(MAX_AUDIO_BYTES + 1)
    except OSError:
        raise SystemExit("Rekaman tidak dapat dibaca.") from None
    if not audio or len(audio) > MAX_AUDIO_BYTES:
        raise SystemExit("Ukuran rekaman tidak valid.")
    return ("verifikasi", audio)


def pages(client, path):
    offset = 0
    while offset is not None:
        response = client.get(path, params={"limit": 100, "offset": offset})
        response.raise_for_status()
        page = response.json()["data"]
        yield page
        offset = page["next_offset"]


def send_with_retry(send, label):
    while True:
        try:
            response = send()
        except httpx.TimeoutException:
            print(label, "timeout, hasil belum terkonfirmasi")
        else:
            print(label, response.status_code)
            running = (
                response.status_code == 409
                and response.json().get("error", {}).get("error_code") == "REQUEST_IN_PROGRESS"
            )
            if response.status_code != 503 and not running:
                return response
        if input("Ketik YA untuk mengirim ulang key dan payload yang sama: ").strip() != "YA":
            return None


def create_session(client):
    snapshots = list(pages(client, "/sessions"))
    now = datetime.fromisoformat(snapshots[-1]["server_now"]).astimezone(WIB)
    start = (now + timedelta(minutes=2)).replace(second=0, microsecond=0)
    if (start + timedelta(minutes=5)).date() != start.date():
        start = (start + timedelta(days=1)).replace(hour=0, minute=1)
    day = start.date().isoformat()
    used = {s["meeting_number"] for page in snapshots for s in page["items"] if s["session_date"] == day}
    meeting = next(number for number in range(1, len(used) + 2) if number not in used)
    fields = {
        "meeting_number": meeting, "session_date": day,
        "start_time": start.time().isoformat(timespec="minutes"),
        "end_time": (start + timedelta(minutes=5)).time().isoformat(timespec="minutes"),
    }
    headers = {"Idempotency-Key": str(uuid4())}
    result = send_with_retry(lambda: client.post("/admin/sessions", json=fields, headers=headers), "Buat sesi")
    if result is None:
        raise SystemExit("Status pembuatan belum terkonfirmasi. Periksa daftar sesi.")
    result.raise_for_status()
    return result.json()["data"]["session"]


def submit(client, session, student, clip, replay=False):
    headers = {"Idempotency-Key": str(uuid4())}
    path = f"/sessions/{session['id']}/verifications"
    fields = {"student_id": student["id"]}
    files = {"audio": clip}

    def send():
        return client.post(path, data=fields, files=files, headers=headers)

    result = send_with_retry(send, "Verifikasi")
    if result is None:
        return False
    payload = result.json()
    if result.status_code != 200:
        print("Galat", payload.get("error", {}).get("error_code"))
        return False

    data = payload["data"]
    print("Kualitas audio", data["quality"]["accepted"], "isu", data["quality"]["issues"])
    print("Keputusan model", data["model_result"])
    print("Penyimpanan kehadiran", data["attendance_state"])
    if replay:
        repeated = send_with_retry(send, "Replay")
        if repeated is None:
            return False
        same = repeated.status_code == 200 and repeated.json() == payload
        print("Respons replay sama", same)
        return same
    return True


def close_session(client, session):
    path = f"/admin/sessions/{session['id']}/close"
    headers = {"Idempotency-Key": str(uuid4())}
    result = send_with_retry(lambda: client.post(path, json={}, headers=headers), "Tutup sesi")
    if result is None:
        print("Penutupan belum terkonfirmasi. Periksa status sesi.")
    else:
        result.raise_for_status()
        print("Status sesi", result.json()["data"]["session"]["status"])


with httpx.Client(
    base_url="http://127.0.0.1:8000/api/v1",
    headers={"Origin": "http://127.0.0.1:8000"},
    trust_env=False,
    timeout=180,
) as client:
    nim = input("NIM uji yang sudah terdaftar: ").strip()
    student = next((s for page in pages(client, "/students") for s in page["items"] if s["nim"] == nim), None)
    if student is None:
        raise SystemExit("Profil uji tidak ditemukan.")

    same_speaker = read_clip("Path rekaman baru dari pembicara yang sama: ")
    new_attempt = read_clip("Path klip baru lain dari mahasiswa yang sama: ")
    test_other = input("Ketik YA jika ingin menguji rekaman orang lain yang sudah setuju: ").strip()
    different_speaker = read_clip("Path rekaman baru dari pembicara berbeda: ") if test_other == "YA" else None
    code = Settings.load().admin_code
    if not code:
        raise SystemExit("ADMIN_CODE belum dikonfigurasi.")
    access = client.post("/admin/access", json={"code": code})
    print("Buka panel", access.status_code)
    access.raise_for_status()
    session = None
    try:
        session = create_session(client)
        response = client.get(f"/sessions/{session['id']}")
        response.raise_for_status()
        now = datetime.fromisoformat(response.json()["data"]["server_now"])
        start = datetime.fromisoformat(session["starts_at"])
        wait = max(0, (start - now).total_seconds() + 1)
        print("Menunggu sesi aktif, detik", round(wait), flush=True)
        sleep(wait)
        while True:
            response = client.get(f"/sessions/{session['id']}")
            response.raise_for_status()
            status = response.json()["data"]["session"]["status"]
            if status == "active":
                break
            if status == "closed":
                raise SystemExit("Sesi sudah ditutup.")
            sleep(1)

        if submit(client, session, student, same_speaker, replay=True):
            print("Percobaan baru dengan key baru")
            completed = submit(client, session, student, new_attempt)
            if completed and different_speaker is not None:
                print("Uji pembicara berbeda")
                submit(client, session, student, different_speaker)
    finally:
        try:
            if session is not None:
                close_session(client, session)
        finally:
            print("Kunci panel", client.delete("/admin/access").status_code)
```

Dari root checkout di CMD kedua, jalankan skrip dengan Python yang sama seperti server.

```bat
cd /d C:\Users\Nathania\Downloads\VoiceAttend
pushd backend
..\.venv\Scripts\python.exe -c "import runpy,sys; runpy.run_path(sys.argv[1],run_name='__main__')" "%TEMP%\voiceattend-verification-demo.py"
popd
```

Perhatikan hasil kualitas, keputusan model, dan status kehadiran secara terpisah. Klip terbaca tetapi gagal kualitas dapat menghasilkan HTTP 200 dengan `model_result=null` dan `not_recorded`. Keputusan `HADIR` hanya mengonfirmasi penyimpanan baru bila `attendance_state=saved`. `already_recorded` mempertahankan catatan lama, termasuk koreksi manual. Replay yang sama menghasilkan respons identik. Untuk timeout, HTTP 503, atau `REQUEST_IN_PROGRESS`, hasil belum terkonfirmasi. Pilihan `YA` mengirim ulang key dan payload yang masih di memori. Jika memilih berhenti pada submit atau replay pertama, skrip tidak menjalankan percobaan berikutnya. Jangan jalankan ulang sebagai aksi baru untuk mengejar hasil yang belum terkonfirmasi. Jika proses berakhir, cek status sesi dan rekonsiliasi hasil sebelum mencoba lagi. Rekaman baru adalah percobaan baru dan memakai key baru.

Hasil uji pembicara yang sama maupun berbeda baru diketahui setelah diukur. Uji ini tidak mengukur akurasi speaker verification. Respons publik tidak menyediakan similarity, threshold, atau margin. Skrip menampilkan hasil yang benar-benar dikembalikan, termasuk `ULANGI` atau `TOLAK` jika muncul.

Skrip mencoba menutup sesi yang berhasil dibuat, lalu mengunci panel. Jika penutupan belum terkonfirmasi, sesi juga berakhir otomatis sesuai jadwal. Sesi, percobaan, dan kehadiran yang berhasil disimpan tetap tercatat. Audio absensi diproses sementara di backend dan tidak diunggah ke Storage. Biarkan data uji tetap tersimpan.

## Hasil uji manual yang dilaporkan pengguna

Pengguna menguji di Windows dengan RTX 5050, CUDA, dan Supabase remote. Pada percobaan awal, skrip tanpa header `Origin` mendapat HTTP 403 dari `POST /admin/access`. Pengguna menambahkan origin loopback yang benar dan melaporkan hasil berikut.

| Langkah | Hasil aktual |
| --- | --- |
| Buka panel | HTTP 200 |
| Buat sesi | HTTP 201 |
| Klip baru dari pembicara yang sama saat sesi aktif | HTTP 200, `quality.accepted=true`, `issues=[]`, `HADIR`, `saved` |
| Replay dengan key dan payload yang sama | HTTP 200, respons identik |
| Klip baru kedua dengan key baru | HTTP 200, `HADIR`, `already_recorded` |
| Klip pembicara berbeda yang telah memberi persetujuan | HTTP 200, `TOLAK`, `not_recorded` |
| Tutup sesi | HTTP 200, status `closed` |
| Kunci panel | HTTP 204 |

Dua klip positif dan satu klip negatif memverifikasi tiga skenario tersebut. Akurasi model belum diestimasi. Jika database hanya memuat satu profil, alur ini memakai margin bawaan dan belum menguji selisih skor terhadap profil pesaing.

## Rujukan baseline

Pada commit Space yang dipin, kode mengeluarkan profil klaim dari daftar pesaing dan memakai margin bawaan `1.0` jika tidak tersisa pesaing. Implementasi backend mengikuti aturan yang sama. [Kode baseline pada commit `04cae57`](https://huggingface.co/spaces/Aozoraa/voiceattend/blob/04cae57f985f2af93f9b57641e74885a365739d5/voiceattend_poc/sistem.py#L53-L66)
