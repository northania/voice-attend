# Uji realtime di Windows CMD

Gunakan tiga jendela Windows CMD. Checkout, `.venv`, `backend\.env`, database, dan bucket Supabase yang sudah ada dapat langsung dipakai. Skema yang sudah terpasang cukup.

## Terminal server

Dari root checkout, ambil kode terbaru dan jalankan satu worker.

```bat
cd /d C:\Users\Nathania\Downloads\VoiceAttend
git fetch origin
git switch feat/realtime-events
git pull --ff-only origin feat/realtime-events
.venv\Scripts\python.exe backend\run_local.py
```

Pertahankan DSN Supabase **Session pooler** yang sudah dipakai. Direct connection juga bisa bila tersedia. Session pooler harus mempertahankan sesi PostgreSQL selama listener hidup. Mode Transaction pooler tidak sesuai untuk `LISTEN`. Listener membuka **satu koneksi PostgreSQL tambahan per worker**, di luar pool request berkapasitas hingga empat koneksi. Semua stream berbagi listener itu. Cek sesi admin dan heartbeat hanya meminjam koneksi request sebentar. Verifikasi TLS tetap `verify-full` dengan CA dari `sslrootcert` yang sudah dikonfigurasi atau CA sistem. `backend\run_local.py` tetap memilih SelectorEventLoop pada Windows.

## Siapkan skrip

Simpan skrip berikut sebagai `%TEMP%\voiceattend-realtime-demo.py` lewat Notepad dengan tipe **All Files**. Skrip membaca `ADMIN_CODE` melalui `Settings.load()`, menyimpan cookie hanya di memori, dan mengirim `Origin: http://127.0.0.1:8000`. Kode dan cookie tidak dicetak.

```python
import sys
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx

from app.config import Settings

ORIGIN = "http://127.0.0.1:8000"
WIB = ZoneInfo("Asia/Jakarta")


def open_panel(client):
    code = Settings.load().admin_code
    if not code:
        raise SystemExit("ADMIN_CODE belum dikonfigurasi.")
    response = client.post("/admin/access", json={"code": code})
    print("Buka panel", response.status_code)
    response.raise_for_status()


def lock_panel(client):
    response = client.delete("/admin/access")
    print("Kunci panel", response.status_code)
    response.raise_for_status()


def listen(client, path, lock_after_sync=False):
    waiting_to_lock = lock_after_sync
    with client.stream("GET", path) as response:
        print("Stream", response.status_code, response.headers.get("content-type"), flush=True)
        response.raise_for_status()
        for line in response.iter_lines():
            if line.startswith(("event: ", "data: ", "retry: ")):
                print(line, flush=True)
            if waiting_to_lock and line.startswith('data: {"server_now":'):
                if input("Ketik KUNCI untuk mencabut sesi stream ini: ").strip() == "KUNCI":
                    lock_panel(client)
                    waiting_to_lock = False


def create_demo(client):
    sessions = client.get("/sessions", params={"limit": 1})
    sessions.raise_for_status()
    now = datetime.fromisoformat(sessions.json()["data"]["server_now"]).astimezone(WIB)
    start = (now + timedelta(minutes=2)).replace(second=0, microsecond=0)
    end = start + timedelta(minutes=1)
    if start.date() != end.date():
        raise SystemExit("Jalankan lagi setelah pergantian hari WIB.")
    meeting = int(input("Nomor pertemuan demo yang belum dipakai: "))
    print("Pertemuan", meeting, "mulai WIB", start.isoformat(), "selesai WIB", end.isoformat())
    if input("Ketik BUAT untuk menyimpan sesi demo: ").strip() != "BUAT":
        return
    payload = {
        "meeting_number": meeting, "session_date": start.date().isoformat(),
        "start_time": start.strftime("%H:%M"), "end_time": end.strftime("%H:%M"),
    }
    response = client.post("/admin/sessions", json=payload, headers={"Idempotency-Key": str(uuid4())})
    print("Buat sesi", response.status_code)
    response.raise_for_status()
    session = response.json()["data"]["session"]
    print("Sesi", session["id"], session["status"])


def main(mode):
    if mode not in ("public", "admin", "admin-lock", "create"):
        raise SystemExit("Pilih public, admin, admin-lock, atau create.")
    with httpx.Client(
        base_url=f"{ORIGIN}/api/v1", headers={"Origin": ORIGIN},
        trust_env=False, timeout=httpx.Timeout(40, connect=5),
    ) as client:
        if mode == "public":
            listen(client, "/events")
            return
        open_panel(client)
        try:
            if mode in ("admin", "admin-lock"):
                listen(client, "/admin/events", lock_after_sync=mode == "admin-lock")
            else:
                create_demo(client)
        finally:
            lock_panel(client)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except KeyboardInterrupt:
        pass
```

## Terminal pendengar

Mulai dari root checkout dan jalankan pendengar publik. Untuk pendengar admin, ganti argumen terakhir dari `public` menjadi `admin`. Tunggu HTTP 200, `retry: 2000`, dan `sync` dengan payload `{server_now}` sebelum memicu perubahan.

```bat
cd /d C:\Users\Nathania\Downloads\VoiceAttend
pushd backend
..\.venv\Scripts\python.exe -c "import runpy,sys; runpy.run_path(sys.argv.pop(1),run_name='__main__')" "%TEMP%\voiceattend-realtime-demo.py" public
popd
```

## Terminal pemicu

Biarkan terminal server dan pendengar tetap berjalan. Buat sesi demo dengan nomor pertemuan yang belum dipakai pada tanggal tersebut, lalu konfirmasi penyimpanan. **Sesi demo tetap tersimpan.** Biarkan jadwalnya berjalan hingga otomatis berakhir.

```bat
cd /d C:\Users\Nathania\Downloads\VoiceAttend
pushd backend
..\.venv\Scripts\python.exe -c "import runpy,sys; runpy.run_path(sys.argv.pop(1),run_name='__main__')" "%TEMP%\voiceattend-realtime-demo.py" create
popd
```

## Hasil yang diperiksa

1. Pendengar publik menerima `sessions.changed` dengan `{}` ketika sesi dibuat. Saat sesi mulai dan selesai, server memeriksa jam PostgreSQL sekitar setiap dua detik dan kembali mengirim invalidasi. Di terminal pemicu, ganti `ID_SESI_DEMO` dengan ID yang dicetak. Periksa `scheduled`, `active`, lalu `closed` dari hasil GET.

   ```bat
   curl.exe -fsS http://127.0.0.1:8000/api/v1/sessions/ID_SESI_DEMO
   ```

2. Untuk membandingkan kanal pada koreksi yang sama, biarkan pendengar publik berjalan dan buka satu CMD tambahan dengan perintah pendengar mode `admin`. Setelah kedua pendengar menerima `sync`, pakai [panduan rekap](reports-testing.md) di terminal pemicu untuk memilih sesi dan peserta demo serta mengonfirmasi koreksi. Stream admin menerima `report.changed` dengan `{"session_id":"…"}` untuk sesi itu. Stream publik tetap dapat menerima heartbeat atau perubahan jadwal, tetapi tidak menerima `report.changed`. Replay koreksi tidak menerbitkan sinyal baru. **Koreksi dan audit tetap tersimpan.**
3. Jalankan pendengar dalam mode `admin-lock`, tunggu `sync`, lalu ketik `KUNCI` pada prompt. Skrip mencabut sesi admin yang sama saat stream masih terbuka. Harapkan HTTP 204, event `admin.locked` dengan `{}`, dan stream berakhir. Skrip mengunci kembali saat keluar sebagai pembersihan idempoten. Mengunci panel dari terminal pemicu hanya mencabut sesi milik terminal pemicu. Setelah akses dicabut atau kedaluwarsa, buka akses baru sebelum menyambungkan stream admin kembali.
4. Heartbeat `sync` muncul sekitar setiap 30 detik. Tekan **Ctrl+C** untuk menghentikan pendengar, lalu jalankan ulang. Setelah `sync` baru, ulangi GET detail sesi atau baca rekap lewat endpoint admin. Gunakan hasil GET sebagai snapshot. Nama event dan payload minimum hanya memberi tahu kapan dan apa yang perlu dibaca ulang.

SSE bersifat *best effort*, tanpa histori atau replay event. Setelah putus sambungan atau restart, `sync` dan refetch membantu memulihkan tampilan. Klien CMD ini harus dijalankan ulang secara manual. Jika responsnya HTTP 503, periksa bahwa backend siap dan DSN menggunakan sesi PostgreSQL yang stabil. Jika hasil mutasi tidak diketahui akibat timeout, periksa snapshot sesi atau riwayat koreksi sebelum memulai aksi baru.

## Hasil uji manual yang dilaporkan pengguna

Pengguna melaporkan hasil berikut dari Windows CMD dengan Supabase Session pooler.

| Skenario | Hasil yang dilaporkan |
| --- | --- |
| Buka stream publik | HTTP 200, `text/event-stream`, `retry: 2000`, dan `sync` awal. |
| Buat sesi demo dan tunggu jadwal | Pembuatan sesi menghasilkan HTTP 201. Stream publik menerima `sessions.changed` setelah pembuatan, saat jadwal mulai, dan saat jadwal selesai. GET detail setelah jadwal selesai mengembalikan status `closed`. |
| Heartbeat | `sync` diterima berkala sekitar setiap 30 detik. |
| Jalankan mode `admin-lock` | Buka panel dan stream masing-masing HTTP 200, lalu `sync` diterima. Penguncian menghasilkan HTTP 204, `admin.locked` diterima, dan stream berakhir. Pembersihan berikutnya juga menghasilkan HTTP 204. |
| Koreksi demo dan replay permintaan | Koreksi dan replay masing-masing HTTP 201, dengan respons dan ID audit yang sama. Detail dan CSV sesuai. Output stream admin menampilkan satu `report.changed`. Stream publik tidak menerima `report.changed` selama pengamatan. |
| Hentikan dan jalankan ulang klien CMD publik | HTTP 200, `retry: 2000`, dan `sync` baru. Snapshot sesi diambil ulang melalui GET dan statusnya tetap `closed`. |

Koneksi ulang dilakukan dengan menjalankan ulang klien CMD. Uji manual belum mencakup reconnect otomatis EventSource di browser, frontend aktual, multi-worker, restart backend, atau pemulihan setelah koneksi PostgreSQL terputus. Pengamatan ini tidak mengukur akurasi model.
