# Uji akses dosen di Windows CMD

## Siapkan checkout dan backend

Dari root checkout `voice-attend` di laptop, tarik versi terbaru branch fitur sebelum menjalankan backend.

```bat
git fetch origin
git switch feat/admin-access
git pull --ff-only origin feat/admin-access
if not exist .venv\Scripts\python.exe py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

Buka `backend\.env` yang sudah dipakai saat koneksi Supabase berhasil. Pertahankan `DATABASE_URL` beserta `sslrootcert` dan pertahankan `SUPABASE_URL` serta `SUPABASE_STORAGE_KEY`. Gunakan database dan bucket yang sama. Skema sudah tersedia, sehingga langkah ini tidak memerlukan pembuatan database atau penerapan ulang migration.

```bat
notepad backend\.env
```

Isi `ADMIN_CODE` secara privat di editor dengan kode 1–128 karakter. Untuk uji CMD tanpa frontend, biarkan `FRONTEND_ORIGINS` kosong. Perintah uji memakai `http://127.0.0.1:8000` sebagai URL API sekaligus nilai header `Origin`, tanpa garis miring penutup. Jika memakai frontend lokal di port lain, tambahkan origin frontend yang persis, misalnya `http://127.0.0.1:5173`. Gunakan `127.0.0.1` secara konsisten di kedua URL. Variabel proses CMD yang sudah diatur mengungguli nilai di file. Simpan perubahan hanya di `backend\.env` dan restart backend setelah mengubah konfigurasi.

```bat
.venv\Scripts\python.exe backend\run_local.py
```

Runner memakai `SelectorEventLoop` pada Windows untuk Psycopg async. Biarkan CMD ini tetap berjalan selama uji.

## Uji cookie tanpa frontend

Buka CMD kedua dari root checkout. Perintah ini meminta kode dengan input tersembunyi melalui `getpass`. Klien menyimpan cookie di memori dan mencetak status saja.

```bat
.venv\Scripts\python.exe -c "import getpass,httpx; base='http://127.0.0.1:8000'; path='/api/v1/admin/access'; c=httpx.Client(base_url=base,headers={'Origin':base},trust_env=False); print('Tanpa cookie',c.get(path).status_code); print('Kode kosong',c.post(path,json={'code':''}).status_code); print('Buka',c.post(path,json={'code':getpass.getpass('Kode admin: ')}).status_code); print('Cek',c.get(path).status_code); print('Kunci',c.delete(path).status_code); print('Setelah kunci',c.get(path).status_code); print('Kunci ulang',c.delete(path).status_code); c.close()"
```

Dengan kode benar dan database siap, hasilnya berurutan `401, 422, 200, 200, 204, 401, 204`. **Buka 200** membuat satu sesi admin di Supabase. **Cek 200** memakai cookie sesi, **Kunci 204** mencabut sesi dan menghapus cookie, lalu **Setelah kunci 401** mengonfirmasi panel tidak dapat diakses. Ulangi dengan kode yang keliru untuk melihat **Buka 401**. Jika `ADMIN_CODE` kosong, **Buka 503**. Jalankan dari CMD interaktif dan masukkan kode hanya saat prompt tersembunyi muncul.

### Alternatif tanpa `getpass`

Jika prompt tersembunyi tidak berfungsi di terminal, jalankan perintah ini dari root checkout di CMD kedua. `Settings.load()` membaca `ADMIN_CODE` dari `backend\.env` jika variabel proses tidak diatur. Pastikan backend dan CMD pengujian memakai kode dari file yang sama. Klien hanya mengirim kode ke backend loopback, menyimpan cookie di memori, dan mencetak status HTTP saja.

```bat
pushd backend
..\.venv\Scripts\python.exe -c "import sys,httpx; from app.config import Settings; code=Settings.load().admin_code; code or sys.exit('ADMIN_CODE belum diisi'); base='http://127.0.0.1:8000'; path='/api/v1/admin/access'; c=httpx.Client(base_url=base,headers={'Origin':base},trust_env=False); print('Tanpa cookie',c.get(path).status_code); print('Kode kosong',c.post(path,json={'code':''}).status_code); print('Buka',c.post(path,json={'code':code}).status_code); print('Cek',c.get(path).status_code); print('Kunci',c.delete(path).status_code); print('Setelah kunci',c.get(path).status_code); print('Kunci ulang',c.delete(path).status_code); c.close()"
popd
```

## Hasil uji manual yang dilaporkan pengguna

Pengguna menjalankan pengujian pada laptop Windows dengan database Supabase remote yang sudah tersedia. Hasil ini dilaporkan oleh pengguna dan tidak dijalankan ulang di Codex Cloud.

| Langkah | Status HTTP aktual |
| --- | --- |
| Tanpa cookie | 401 |
| Kode kosong | 422 |
| Buka | 200 |
| Cek | 200 |
| Kunci | 204 |
| Setelah kunci | 401 |
| Kunci ulang | 204 |

## Tes otomatis

Tes otomatis tanpa database remote dapat dijalankan dari root checkout yang sama.

```bat
pushd backend
..\.venv\Scripts\python.exe -m unittest discover -s tests -v
popd
```

## Cookie, origin, dan batas percobaan

- Cookie `va_admin` bersifat host-only, `HttpOnly`, `SameSite=Strict`, dan berlaku untuk `/api/v1/admin`. Kedaluwarsa absolut 8 jam. `Secure` wajib pada HTTPS dan dilepas untuk HTTP loopback pada `localhost`, `127.0.0.1`, atau `::1`. Gunakan hostname yang sama pada frontend dan API lokal. Di deployment HTTPS dengan reverse proxy, pertahankan Host publik dan teruskan skema HTTPS melalui proxy tepercaya yang dikonfigurasi di Uvicorn.
- `POST` dan `DELETE` memerlukan satu header `Origin` yang cocok dengan origin API atau salah satu `FRONTEND_ORIGINS` eksplisit. Origin hilang, `null`, atau origin lain mendapat 403. Gunakan same-origin pada deployment. Untuk port frontend lokal yang berbeda, tambahkan origin eksplisit dan gunakan `credentials: "include"`. `SameSite=Strict` tetap membatasi pengiriman cookie lintas site.
- MVP membatasi lima kode salah dalam 60 detik secara bersama dalam satu proses, lalu mengembalikan **429** dan `Retry-After`. Penghitungan ada di memori, hilang ketika proses restart, dan tidak dibagi antar-worker.
- **Kunci panel** menghapus cookie setelah pencabutan terkonfirmasi. Jika pencabutan gagal, respons **503** mempertahankan cookie untuk retry. Jangan mencetak body permintaan, header cookie, atau header `Set-Cookie` di log server maupun proxy.
