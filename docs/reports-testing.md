# Uji rekap kehadiran di Windows CMD

Gunakan sesi demo yang sengaja Anda pilih dan peserta uji yang sudah terdaftar. Skrip menampilkan nomor pertemuan, tanggal, dan status sesi lalu meminta konfirmasi sebelum menulis. **Koreksi dan auditnya tetap tersimpan di Supabase.** Skrip hanya melakukan koreksi yang Anda konfirmasi dan tidak memulihkan status secara otomatis. Siapkan sesi aktif atau tertutup yang memang boleh dikoreksi.

## Jalankan backend

Buka Windows Command Prompt (CMD) dan masuk ke `C:\Users\Nathania\Downloads\VoiceAttend`. Gunakan `.venv`, `backend\.env`, dan skema Supabase yang sudah terpasang. Simpan `ADMIN_CODE` di konfigurasi lokal. Endpoint rekap memakai PostgreSQL dan tidak memerlukan inferensi model.

```bat
cd /d C:\Users\Nathania\Downloads\VoiceAttend
git fetch origin
git switch feat/attendance-reports
git pull --ff-only origin feat/attendance-reports
.venv\Scripts\python.exe backend\run_local.py
```

## Uji rekap, koreksi, replay, dan ekspor

Simpan skrip berikut sebagai `%TEMP%\voiceattend-reports-demo.py` dengan Notepad dan tipe **All Files**. Client mengirim `Origin: http://127.0.0.1:8000` dan membaca `ADMIN_CODE` melalui `Settings.load()`. Cookie hanya disimpan di memori. Nama, NIM peserta lain, alasan, cookie, dan kredensial tidak dicetak.

```bat
notepad "%TEMP%\voiceattend-reports-demo.py"
```

```python
import csv
import io
from pathlib import Path
from tempfile import NamedTemporaryFile, gettempdir
from uuid import uuid4

import httpx

from app.config import Settings

origin = "http://127.0.0.1:8000"
columns = ["nim", "nama", "status", "waktu_wib", "sumber"]


def select_session(client):
    choices = []
    offset = 0
    while offset is not None:
        response = client.get("/sessions", params={"limit": 50, "offset": offset})
        response.raise_for_status()
        page = response.json()["data"]
        choices.extend(page["items"])
        offset = page["next_offset"]
    if not choices:
        raise SystemExit("Belum ada sesi demo.")
    for index, session in enumerate(choices, start=1):
        print(index, "Tanggal", session["session_date"],
              "Pertemuan", session["meeting_number"], "Status", session["status"])
    try:
        number = int(input("Nomor pilihan sesi demo: "))
    except ValueError:
        raise SystemExit("Pilih nomor sesi yang ditampilkan.") from None
    if not 1 <= number <= len(choices):
        raise SystemExit("Pilihan sesi di luar daftar.")
    return choices[number - 1]["id"]


def find_row(client, path, nim):
    offset = 0
    while offset is not None:
        response = client.get(path, params={"limit": 50, "offset": offset})
        response.raise_for_status()
        page = response.json()["data"]
        row = next((item for item in page["items"] if item["student"]["nim"] == nim), None)
        if row is not None:
            return row
        offset = page["next_offset"]
    raise SystemExit("Peserta uji tidak ditemukan di rekap.")


def post_correction(client, path, payload, headers):
    while True:
        try:
            response = client.post(path, json=payload, headers=headers)
        except httpx.TimeoutException:
            print("Timeout, penyimpanan belum terkonfirmasi.")
        else:
            pending = (
                response.status_code == 409
                and response.json().get("error", {}).get("error_code") == "REQUEST_IN_PROGRESS"
            )
            if response.status_code != 503 and not pending:
                print("Koreksi", response.status_code)
                response.raise_for_status()
                if response.status_code != 201:
                    raise SystemExit("Status koreksi berbeda dari kontrak.")
                return response.json()
            print("Penyimpanan belum terkonfirmasi", response.status_code)
        if input("Ketik YA untuk retry dengan key dan payload yang sama: ").strip() != "YA":
            raise SystemExit("Periksa detail dan riwayat audit sebelum membuat aksi baru.")


code = Settings.load().admin_code
if not code:
    raise SystemExit("ADMIN_CODE belum dikonfigurasi.")

with httpx.Client(
    base_url=f"{origin}/api/v1", headers={"Origin": origin},
    trust_env=False, timeout=30,
) as client:
    opened = client.post("/admin/access", json={"code": code})
    print("Buka panel", opened.status_code)
    opened.raise_for_status()

    try:
        session_id = select_session(client)
        session_response = client.get(f"/sessions/{session_id}")
        session_response.raise_for_status()
        session = session_response.json()["data"]["session"]
        print("Sesi pilihan", session["meeting_number"], session["session_date"], session["status"])
        if session["status"] not in ("active", "closed"):
            raise SystemExit("Pilih sesi demo yang sudah dimulai.")

        nim = input("NIM mahasiswa uji yang Anda pilih pada sesi ini: ").strip()
        path = f"/admin/sessions/{session_id}/report"
        row = find_row(client, path, nim)
        print("Rekap 200, status sebelum koreksi", row["attendance"]["status"])
        detail_path = f"{path}/{row['student']['id']}"
        before = client.get(detail_path)
        print("Detail sebelum koreksi", before.status_code)
        before.raise_for_status()

        status = input("Status baru (HADIR atau TIDAK_HADIR): ").strip()
        reason = input("Alasan koreksi: ").strip()
        if status not in ("HADIR", "TIDAK_HADIR") or not 1 <= len(reason) <= 500:
            raise SystemExit("Status atau panjang alasan tidak valid.")
        if input("Ketik KOREKSI untuk menyimpan pada sesi demo pilihan: ").strip() != "KOREKSI":
            raise SystemExit("Koreksi dibatalkan.")

        fields = {"status": status, "reason": reason}
        headers = {"Idempotency-Key": str(uuid4())}
        original = post_correction(client, f"{detail_path}/corrections", fields, headers)
        replay = post_correction(client, f"{detail_path}/corrections", fields, headers)
        saved = original["data"]
        same_audit = replay["data"]["correction"]["id"] == saved["correction"]["id"]
        print("Replay identik", replay == original, "ID audit sama", same_audit)
        if replay != original or not same_audit:
            raise SystemExit("Respons atau ID audit replay berbeda.")

        detail = client.get(detail_path)
        print("Detail setelah koreksi", detail.status_code)
        detail.raise_for_status()
        data = detail.json()["data"]
        attendance = data["row"]["attendance"]
        audit = [entry for entry in data["corrections"] if entry["id"] == saved["correction"]["id"]]
        if audit != [saved["correction"]] or attendance != saved["attendance"]:
            raise SystemExit("Status atau audit belum cocok. Periksa kemungkinan koreksi lain.")
        print("Status", attendance["status"], "sumber", attendance["source"], "audit ditemukan")

        exported = client.get(f"{path}.csv")
        print("CSV", exported.status_code)
        exported.raise_for_status()
        reader = csv.DictReader(io.StringIO(exported.content.decode("utf-8-sig"), newline=""))
        exported_row = next((item for item in reader if item["nim"] == nim), None)
        if reader.fieldnames != columns or exported_row is None:
            raise SystemExit("Kolom atau peserta pada CSV tidak cocok.")
        if (exported_row["status"], exported_row["sumber"]) != (attendance["status"], attendance["source"]):
            raise SystemExit("Status CSV tidak cocok dengan detail.")
        print("Kolom, NIM, status, dan sumber CSV cocok")

        directory = Path(gettempdir()).resolve()
        if directory.is_relative_to(Path.cwd().parent.resolve()):
            raise SystemExit("Atur TEMP ke direktori di luar checkout sebelum menyimpan ekspor.")
        with NamedTemporaryFile(mode="wb", prefix="voiceattend-rekap-", suffix=".csv",
                                dir=directory, delete=False) as file:
            file.write(exported.content)
            print("Salinan CSV lokal", file.name)
    finally:
        locked = client.delete("/admin/access")
        print("Kunci panel", locked.status_code)
        locked.raise_for_status()
```

Dari root checkout di CMD kedua, jalankan skrip dengan Python dari `.venv`.

```bat
cd /d C:\Users\Nathania\Downloads\VoiceAttend
pushd backend
..\.venv\Scripts\python.exe -c "import runpy,sys; runpy.run_path(sys.argv[1],run_name='__main__')" "%TEMP%\voiceattend-reports-demo.py"
popd
```

Harapkan rekap, detail, dan CSV **200**, koreksi dan replay **201** dengan hasil identik, lalu Kunci panel **204**. Peserta tanpa catatan tampil sebagai `BELUM_HADIR`. Koreksi ke status yang sama tetap mencatat alasan, status sebelum/sesudah, dan sumber manual. Sesi terjadwal ditolak dengan **409** `SESSION_NOT_STARTED`. Replay mengembalikan respons dan ID audit yang sama. Jika HTTP 503 atau timeout, retry memakai key dan payload yang sama selama proses tetap terbuka.

CSV memakai UTF-8 dengan BOM dan memuat seluruh peserta sesi. Untuk membuka salinan, jalankan Excel, pilih **Data → From Text/CSV**, lalu masukkan path yang dicetak skrip. Impor melalui dialog tersebut agar nol awal NIM dapat dipertahankan. Atur kolom `nim` sebagai **Text** sebelum memuat data dan hapus langkah konversi angka otomatis jika sudah dibuat. Salinan CSV memuat identitas peserta, jadi simpan di lokasi privat.

## Hasil uji manual yang dilaporkan pengguna

Pengguna menjalankan panduan di Windows dengan Supabase remote dan melaporkan hasil berikut.

| Langkah | HTTP | Hasil |
| --- | --- | --- |
| Buka panel | 200 | Akses berhasil. |
| Baca rekap dan detail sebelum koreksi | 200 pada keduanya | Status awal `HADIR`. |
| Koreksi dengan alasan | 201 | Status diubah menjadi `TIDAK_HADIR`. |
| Replay dengan key dan payload yang sama | 201 | Respons identik dan ID audit sama. |
| Baca detail setelah koreksi | 200 | Status `TIDAK_HADIR`, sumber `manual`, dan audit ditemukan. |
| Ekspor CSV | 200 | Skrip memastikan kolom, NIM, status, dan sumber cocok. |
| Kunci panel | 204 | Panel terkunci. |

Pengguna juga melaporkan bahwa isi CSV di Excel sesuai dengan nilai hasil koreksi. Pemisahan kolom di Excel dan pemertahanan nol awal NIM saat impor belum diverifikasi.
