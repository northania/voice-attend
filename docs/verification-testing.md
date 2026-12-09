# Uji verifikasi suara di Windows CMD

Contoh memakai checkout `C:\Users\Nathania\Downloads\aol-deeplearning-transfer`.

Uji ini **membuat sesi dan mencatat challenge serta percobaan yang tetap tersimpan di Supabase**. Kehadiran baru juga tetap tersimpan jika semua pemeriksaan lolos dan database berhasil menyimpannya. Gunakan proyek, profil, dan pembicara uji yang Anda berwenang gunakan. Rekam klip baru setelah setiap kode muncul, digit per digit. Simpan klip di luar checkout. Untuk uji suara berbeda, minta persetujuan orang tersebut dahulu.

## Jalankan backend

Gunakan Windows Command Prompt (CMD) setelah checkout memuat perubahan tahap ini. Siapkan [migration tambahan, dependency dan bobot terverifikasi](spoken-challenge-migration.md). Pertahankan `.venv`, FFmpeg, profil dan cache ECAPA, serta pengaturan PostgreSQL, Storage, dan `ADMIN_CODE` di `backend\.env`.

```bat
cd /d C:\Users\Nathania\Downloads\aol-deeplearning-transfer
where ffmpeg
ffmpeg -version
set "MODEL_DEVICE=cuda:0"
set "STT_DEVICE=cuda:0"
set "STT_CACHE_DIR=%LOCALAPPDATA%\VoiceAttend\whisper-small"
.venv\Scripts\python.exe backend\run_local.py
```

Di CMD kedua, lanjutkan setelah `database`, `storage`, `model`, dan `stt` menunjukkan `ready`. Gunakan `STT_DEVICE=cpu` jika kartu GPU tidak cukup untuk kedua model. Tekan Ctrl+C pada server lama sebelum mengganti perangkat atau PATH.

```bat
curl.exe --noproxy "*" -sS http://127.0.0.1:8000/api/v1/health
```

## Uji frontend di laptop

Ikuti [urutan cutover lokal](frontend-handoff.md#cutover-lokal-spoken-challenge) sebelum membuka frontend. Di browser, buka `http://127.0.0.1:5173/absen.html` setelah backend siap.

1. Pilih profil demo dan sesi aktif. Tekan **Lanjut ke rekaman**, lalu pastikan kode, ejaan digit, dan hitung mundur tampil. Ucapkan “Saya hadir. Kode saya …” dengan membaca digit satu per satu. Uji mikrofon dan, bila perlu, unggah file lokal yang menyebut kode aktif. Unggahan tidak memastikan kapan klip direkam.
2. Tunggu hasil kualitas lalu kirim. Catat `saved` atau `already_recorded` sesuai hasil aktual. Pada aksi lain, coba digit salah dan klip tanpa kode yang terbaca. Kegagalan kode tampil terpisah dari keputusan speaker. Percobaan baru meminta kode dan rekaman baru.
3. Uji batas waktu sebelum pengiriman serta perubahan sesi saat permintaan sudah terkirim. Bila jaringan gagal dan hasil belum terkonfirmasi, gunakan **Kirim ulang** tanpa mengganti rekaman. Cek riwayat di panel dosen dan pastikan retry tidak membuat percobaan atau kehadiran ganda. Jika harus meninggalkan halaman saat hasil belum pasti, rekonsiliasi di rekap sebelum mencoba lagi.
4. Buka detail percobaan lama dan baru, lalu cek bahwa status kehadiran, hasil kode, dan keputusan speaker tampil terpisah. Ulangi regresi daftar suara, penguncian panel, ekspor CSV, dan pembaruan SSE di dua tab.

Whisper small beam5 dipilih untuk demo berdasarkan eksplorasi 16/18 klip kode terbaca persis dari tiga pembicara. Hasil ini tidak mengukur akurasi umum atau membuktikan liveness. [Bukti eksperimen](spoken-challenge-design.md#hasil-eksplorasi-dan-batas-demo)

## Buat sesi dan kirim verifikasi

Simpan skrip berikut sebagai `%TEMP%\voiceattend-verification-demo.py` melalui Notepad dengan tipe **All Files**. Skrip membaca `ADMIN_CODE` lewat `Settings.load()`, menyimpan cookie di memori, dan mengirim `Origin: http://127.0.0.1:8000`. Skrip hanya menampilkan kode challenge yang harus dibaca saat merekam. Kode admin, cookie, NIM, dan path file tidak dimasukkan ke output hasil. Masukkan NIM uji untuk memilih profil yang sudah terdaftar. Skrip mengunggah audio dengan label multipart tetap. Rekaman dan pengiriman pertama harus selesai dalam dua menit atau sebelum sesi tutup, mana yang lebih dahulu.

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


def submit(client, session, student, label, replay=False):
    base = f"/sessions/{session['id']}"
    issue_headers = {"Idempotency-Key": str(uuid4())}
    issued = send_with_retry(lambda: client.post(
        f"{base}/spoken-challenges", json={"student_id": student["id"]}, headers=issue_headers,
    ), "Terbitkan challenge")
    if issued is None:
        return False
    if issued.status_code != 201:
        print("Galat penerbitan", issued.json().get("error", {}).get("error_code"))
        return False
    challenge = issued.json()["data"]
    print("Baca digit satu per satu", challenge["code"], "batas UTC", challenge["expires_at"], flush=True)
    clip = read_clip(label)
    headers = {"Idempotency-Key": str(uuid4())}
    path = f"{base}/verifications"
    fields = {"student_id": student["id"], "challenge_id": challenge["challenge_id"]}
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
    print("Hasil kode", data["code_check"])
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

        if submit(client, session, student, "Path rekaman kode yang baru dibaca mahasiswa: ", replay=True):
            if input("Ketik YA untuk percobaan kedua dengan challenge baru: ").strip() == "YA":
                if input("Ketik BEDA untuk pembicara berbeda yang sudah setuju: ").strip() == "BEDA":
                    label = "Path rekaman kode yang baru dibaca pembicara berbeda: "
                else:
                    label = "Path rekaman kode yang baru dibaca mahasiswa: "
                submit(client, session, student, label)
    finally:
        try:
            if session is not None:
                close_session(client, session)
        finally:
            print("Kunci panel", client.delete("/admin/access").status_code)
```

Dari root checkout di CMD kedua, jalankan skrip dengan Python yang sama seperti server.

```bat
cd /d C:\Users\Nathania\Downloads\aol-deeplearning-transfer
pushd backend
..\.venv\Scripts\python.exe -c "import runpy,sys; runpy.run_path(sys.argv[1],run_name='__main__')" "%TEMP%\voiceattend-verification-demo.py"
popd
```

Periksa kualitas, `code_check`, keputusan speaker, dan status penyimpanan secara terpisah. Coba ucapkan satu digit yang salah atau baca kode dengan angka tambahan pada percobaan baru untuk melihat hasil aktual `mismatch` atau `unreadable`. Kedua nilai menghasilkan `model_result=null` dan `not_recorded`. Rekaman yang cocok bisa tetap ditolak speaker. `saved` mengonfirmasi catatan baru, dan `already_recorded` mempertahankan catatan lama, termasuk koreksi manual. Retry “YA” mengirim ulang payload dan key yang sama, termasuk `challenge_id` dan byte audio yang masih di memori. Gunakan itu bila timeout, HTTP 503, atau `REQUEST_IN_PROGRESS`. Bila berhenti sebelum hasil terkonfirmasi, cek data di panel. Setelah penolakan terminal, tindakan baru memakai challenge, rekaman, dan key baru. Coba tunggu hingga hitung mundur habis sebelum submit pada sesi yang masih aktif untuk memeriksa `CHALLENGE_EXPIRED`.

Hasil uji pembicara yang sama maupun berbeda baru diketahui setelah diukur. Uji ini tidak mengukur akurasi speaker verification. Respons publik tidak menyediakan similarity, threshold, atau margin. Skrip menampilkan hasil yang benar-benar dikembalikan, termasuk `ULANGI` atau `TOLAK` jika muncul.

Skrip mencoba menutup sesi yang berhasil dibuat, lalu mengunci panel. Jika penutupan belum terkonfirmasi, sesi juga berakhir otomatis sesuai jadwal. Sesi, percobaan, dan kehadiran yang berhasil disimpan tetap tercatat. Audio absensi diproses sementara di backend dan tidak diunggah ke Storage. Biarkan data uji tetap tersimpan.

## Hasil uji manual yang dilaporkan pengguna

Sebelum tahap spoken challenge, pengguna menguji verifikasi speaker-only di Windows dengan RTX 5050, CUDA, dan Supabase remote. Saat skrip tanpa header `Origin` mendapat HTTP 403, pengguna menambahkan origin loopback yang benar dan melaporkan hasil berikut. Tabel ini merupakan riwayat uji alur lama.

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
