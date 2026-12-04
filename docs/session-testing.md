# Uji sesi absensi di Windows CMD

Uji ini membuat **satu sesi demo** di database Supabase VoiceAttend yang dipakai oleh `backend\.env`, lalu mencoba menutupnya. Baris sesi tetap tersimpan dan muncul pada daftar publik. Jalankan saat pembuatan data demo di proyek tersebut diizinkan. Gunakan database dan skema yang sudah tersedia.

## Jalankan backend

Dari root checkout `voice-attend`, ambil branch fitur terbaru sebelum uji. Pertahankan `DATABASE_URL` beserta `sslrootcert`, `SUPABASE_URL`, dan `SUPABASE_STORAGE_KEY` yang sudah berhasil dipakai. Isi `ADMIN_CODE` secara privat di `backend\.env`. Nilai dari variabel proses CMD mengungguli nilai di file, jadi pastikan kedua terminal memakai konfigurasi yang sama.

```bat
git fetch origin
git switch feat/attendance-sessions
git pull --ff-only origin feat/attendance-sessions
if not exist .venv\Scripts\python.exe py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
notepad backend\.env
.venv\Scripts\python.exe backend\run_local.py
```

Untuk uji CMD, biarkan `FRONTEND_ORIGINS` kosong. Klien menggunakan `http://127.0.0.1:8000` sebagai URL API dan header `Origin`. Biarkan runner tetap hidup. Runner memakai `SelectorEventLoop` di Windows agar Psycopg async berfungsi.

## Buat, baca, dan tutup sesi demo

Di CMD kedua, buat skrip sementara dengan Notepad. Skrip hanya berisi kode di bawah dan membaca `ADMIN_CODE` melalui `Settings.load()`. Cookie hanya hidup di memori. Simpan skrip sebagai `%TEMP%\voiceattend-session-demo.py` dengan tipe **All Files**.

```bat
notepad "%TEMP%\voiceattend-session-demo.py"
```

```python
from datetime import datetime, timedelta
from time import sleep
from uuid import uuid4

import httpx

from app.config import Settings
from app.sessions import WIB

base = "http://127.0.0.1:8000"
api = "/api/v1"
access = f"{api}/admin/access"
sessions = f"{api}/sessions"
admin_sessions = f"{api}/admin/sessions"


def demo_payload(client):
    items = []
    offset = 0
    while offset is not None:
        response = client.get(sessions, params={"limit": 100, "offset": offset})
        response.raise_for_status()
        page = response.json()["data"]
        items.extend(page["items"])
        offset = page["next_offset"]

    now = datetime.fromisoformat(page["server_now"]).astimezone(WIB)
    start = (now + timedelta(minutes=2)).replace(second=0, microsecond=0)
    if (start + timedelta(minutes=3)).date() != start.date():
        start = (start + timedelta(days=1)).replace(hour=0, minute=1)
    end = start + timedelta(minutes=3)
    day = start.date().isoformat()
    used = {item["meeting_number"] for item in items if item["session_date"] == day}
    number = next((n for n in range(1, len(used) + 2) if n not in used), None)
    if number is None or number > 2_147_483_647:
        raise SystemExit("Tidak ada nomor pertemuan yang tersedia.")
    return {
        "meeting_number": number,
        "session_date": day,
        "start_time": start.time().isoformat(timespec="minutes"),
        "end_time": end.time().isoformat(timespec="minutes"),
    }


def find_session(client, session_id):
    response = client.get(f"{sessions}/{session_id}")
    print("Detail publik", response.status_code)
    response.raise_for_status()
    return response.json()["data"]


code = Settings.load().admin_code
if not code:
    raise SystemExit("ADMIN_CODE belum diisi.")
with httpx.Client(base_url=base, headers={"Origin": base}, trust_env=False, timeout=12) as client:
    opened = client.post(access, json={"code": code})
    print("Buka akses", opened.status_code)
    opened.raise_for_status()

    try:
        for _ in range(3):
            payload = demo_payload(client)
            headers = {"Idempotency-Key": str(uuid4())}
            created = client.post(admin_sessions, json=payload, headers=headers)
            print("Buat sesi", created.status_code)
            if created.status_code != 409 or created.json()["error"]["error_code"] != "SESSION_ALREADY_EXISTS":
                created.raise_for_status()
                break
            print("Nomor baru saja dipakai. Membaca ulang daftar sesi.")
        else:
            raise SystemExit("Nomor sesi bentrok setelah tiga percobaan.")

        session = created.json()["data"]["session"]
        session_id = session["id"]
        start = datetime.fromisoformat(session["starts_at"])
        print("ID", session_id, "status", session["status"], "mulai WIB", start.astimezone(WIB).isoformat())
        replay = client.post(admin_sessions, json=payload, headers=headers)
        print("Replay", replay.status_code, "hasil sama", replay.json() == created.json())
        replay.raise_for_status()

        snapshot = find_session(client, session_id)
        delay = max(0, (start - datetime.fromisoformat(snapshot["server_now"])).total_seconds() + 1)
        print("Menunggu sesi aktif, detik", round(delay), flush=True)
        sleep(delay)
        status = find_session(client, session_id)["session"]["status"]
        print("Status sebelum ditutup", status)
        if status != "active":
            raise SystemExit("Sesi harus active agar penutupan manual bisa diuji.")

        closed = client.post(
            f"{admin_sessions}/{session_id}/close", json={},
            headers={"Idempotency-Key": str(uuid4())},
        )
        print("Tutup sesi", closed.status_code)
        closed.raise_for_status()
        print("Status sesudah ditutup", find_session(client, session_id)["session"]["status"])
    finally:
        print("Kunci panel", client.delete(access).status_code)
```

Jalankan dari root checkout dengan CMD yang sama.

```bat
pushd backend
..\.venv\Scripts\python.exe -c "import runpy,sys; runpy.run_path(sys.argv[1],run_name='__main__')" "%TEMP%\voiceattend-session-demo.py"
popd
```

Skrip membaca semua halaman daftar sesi dan memilih nomor pertemuan yang belum dipakai pada tanggal WIB demo. Jika sesi lain mengambil nomor itu sebelum pembuatan, skrip membaca ulang daftar dan memakai key baru. Jadwal memakai jam database saat ini. Jam mulai dibulatkan ke menit, dengan durasi tiga menit pada tanggal WIB yang sama. Sesi menjadi `active` tepat pada jam mulai dan tetap aktif sampai jam selesai atau sampai ditutup manual. Skrip menunggu lalu memeriksa status dari API sebelum mengirim permintaan tutup.

Hasil yang diharapkan adalah buka akses **200**, buat dan replay **201** dengan hasil yang sama, serta status `scheduled` pada hasil pembuatan, lalu `active` pada detail publik. Penutupan mengembalikan **200** dan detail berikutnya menunjukkan `closed`. Kunci panel mengembalikan **204**. Jika perintah dihentikan setelah pembuatan, sesi demo tetap tersimpan dan berakhir otomatis pada jam selesai.

## Hasil uji manual yang dilaporkan pengguna

Pengguna menjalankan alur ini dari laptop Windows dengan database Supabase remote yang sudah tersedia. Hasil berikut berasal dari laporan pengguna. Alur remote tidak dijalankan ulang dari Codex Cloud.

| Langkah | Hasil aktual |
| --- | --- |
| Buka akses | HTTP 200 |
| Buat sesi | HTTP 201, status `scheduled` |
| Replay pembuatan | HTTP 201, hasil sama (`True`) |
| Detail publik sebelum penutupan | HTTP 200 |
| Status sebelum ditutup | `active` |
| Tutup sesi | HTTP 200 |
| Detail publik setelah penutupan | HTTP 200 |
| Status sesudah ditutup | `closed` |
| Kunci panel | HTTP 204 |

## Tes otomatis

Untuk tes otomatis, dari root checkout jalankan perintah di bawah. Suite default tidak memakai Supabase remote. Tes integrasi PostgreSQL bersifat opsional dan memerlukan fixture loopback terpisah.

```bat
pushd backend
..\.venv\Scripts\python.exe -m unittest discover -s tests -v
popd
```
