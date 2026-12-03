# Menjalankan backend VoiceAttend secara lokal

Gunakan Python **3.12.x**, mengikuti seri Python 3.12 pada [audit model](model-audit.md). `backend/requirements.txt` mematok versi dependency langsung dan transitif untuk fondasi ini. `backend/requirements.in` mencatat tiga dependency langsung. Integrasi SpeechBrain dan Torch akan divalidasi pada tahap model.

## Fresh clone

Dari direktori tempat repository akan disimpan:

```text
git clone https://github.com/northania/voice-attend.git
cd voice-attend
git switch chore/project-planning
```

Gunakan cabang yang berisi fondasi backend. Perintah di bawah dijalankan dari root checkout setelah file fondasi tersedia di cabang tersebut.

### Windows PowerShell

Jalankan perintah ini di PowerShell pada laptop Windows Anda. Setelah Uvicorn berjalan di laptop, buka Swagger dari browser pada laptop yang sama.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
if (-not (Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --app-dir backend --host 127.0.0.1 --port 8000
```

Perintah memakai Python dari virtual environment secara langsung sehingga tidak bergantung pada aktivasi PowerShell.

### Linux dan macOS

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
test -e backend/.env || cp backend/.env.example backend/.env
.venv/bin/python -m uvicorn app.main:create_app --factory --app-dir backend --host 127.0.0.1 --port 8000
```

## Konfigurasi lokal

File lokal ada di `backend/.env`, dengan templat `backend/.env.example`. Copy bersifat opsional untuk pengembangan tahap ini. Nilai kosong diterima dan variabel proses mengungguli file. Restart proses setelah mengganti konfigurasi. Simpan kredensial hanya di konfigurasi lokal server.

| Nama | Pengisian |
| --- | --- |
| `FRONTEND_ORIGINS` | Biarkan kosong untuk same-origin. Untuk pengembangan lintas origin isi daftar origin HTTP(S) eksplisit yang dipisahkan koma, misalnya `http://localhost:5173`. Origin terdiri dari skema, host, dan port bila diperlukan, tanpa path. CORS mendukung kredensial hanya untuk origin yang terdaftar dan menolak wildcard saat startup. |
| `DATABASE_URL` | Nanti isi URI PostgreSQL Supabase untuk role backend, dengan nama database dan parameter koneksi yang sesuai proyek. |
| `SUPABASE_URL` | Nanti isi URL HTTPS proyek Supabase untuk Storage. |
| `SUPABASE_STORAGE_KEY` | Nanti isi kredensial server yang diotorisasi untuk operasi bucket privat `enrollment-audio`. Jangan gunakan pada frontend. |
| `ADMIN_CODE` | Nanti isi kode admin lokal ketika akses panel diimplementasikan. |

Konfigurasi yang diisi diperiksa formatnya saat startup. Pesan kesalahan menyebut nama pengaturan, tanpa nilainya. Revisi model ditetapkan pada desain database. Tahap ini belum memiliki pengaturan bobot atau loader model.

## Dokumentasi dan health

Jika backend berjalan di perangkat yang Anda gunakan untuk membuka browser, buka [Swagger UI](http://127.0.0.1:8000/docs) atau [OpenAPI JSON](http://127.0.0.1:8000/openapi.json).

Pengujian fondasi dilakukan pada lingkungan **Linux Codex** dengan Python 3.12.14. Dari browser laptop, `127.0.0.1` menunjuk ke laptop itu sendiri. Saat Uvicorn dijalankan di Codex, alamat localhost hanya berlaku di lingkungan Codex dan bukan URL demo publik. Perintah PowerShell belum diuji di Windows. Contoh health di bawah diambil dari respons aktual di Linux Codex.

- `GET /api/v1/health/live` memberi HTTP **200** ketika API merespons.

  ```json
  {"data":{"status":"ok"}}
  ```

- `GET /api/v1/health` memberi HTTP **503** pada fondasi ini. Contoh tanpa kredensial:

  ```json
  {
    "error": {
      "error_code": "SERVICE_UNAVAILABLE",
      "message": "Kesiapan dependensi belum terkonfirmasi.",
      "details": {
        "database": "not_configured",
        "storage": "not_configured",
        "model": "not_checked"
      }
    }
  }
  ```

Database dan Storage yang konfigurasinya sudah diisi berubah menjadi `not_checked`. Fondasi belum melakukan koneksi atau memuat model. Enrollment, inference, absensi, panel dosen, dan realtime belum tersedia.
