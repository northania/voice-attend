# voice-attend

VoiceAttend adalah aplikasi absensi mahasiswa berbasis verifikasi suara. Mahasiswa mendaftarkan suara dan melakukan absensi tanpa login. Dosen mengakses panel dengan kode admin untuk melihat rekap dan melakukan koreksi kehadiran.

Repository ini berisi dokumentasi MVP dan fondasi backend FastAPI. Fondasi menyediakan pemeriksaan proses API dan status kesiapan dependensi. [Panduan setup lokal, termasuk Windows PowerShell](docs/local-setup.md)

Dari root checkout, gunakan Python 3.12 untuk membuat lingkungan lokal dan menjalankan backend:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
.venv/bin/python -m uvicorn app.main:create_app --factory --app-dir backend --host 127.0.0.1 --port 8000
```

Dokumentasi interaktif tersedia di [Swagger UI](http://127.0.0.1:8000/docs).

## Struktur repository

| Lokasi | Isi |
| --- | --- |
| `backend/app/` | Aplikasi FastAPI, konfigurasi, dan route operasional. |
| `frontend/` | Folder untuk implementasi frontend. |
| [docs/requirements.md](docs/requirements.md) | Aturan dan ruang lingkup MVP. |
| [docs/decisions.md](docs/decisions.md) | Keputusan desain dan hal yang masih terbuka. |
| [docs/supabase-setup.md](docs/supabase-setup.md) | Penerapan migration dan pembuatan bucket privat di Dashboard Supabase. |
| [docs/database.md](docs/database.md) | ERD dan desain penyimpanan. |
| [docs/api-contract.md](docs/api-contract.md) | Kontrak HTTP dan notifikasi realtime. |
| [docs/frontend-integration.md](docs/frontend-integration.md) | Integrasi halaman dan state UI. |
| [docs/implementation-plan.md](docs/implementation-plan.md) | Tahap implementasi dan kriteria uji. |
| `docs/wireframes/` | Folder untuk rancangan tampilan. |
| `.gitignore` | Aturan pengecualian untuk artefak lokal dan data sensitif. |

## Referensi model

[VoiceAttend di Hugging Face Spaces](https://huggingface.co/spaces/Aozoraa/voiceattend)
