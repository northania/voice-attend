# Migration dan setup spoken challenge

Gunakan proyek Supabase yang sudah memiliki skema VoiceAttend, login `voiceattend_app`, bucket privat, dan profil uji. Migration `20261209000100` menambah tabel challenge dan metadata percobaan. Baris lama tetap terbaca dengan `code_check=null` dan hasil speaker semula.

## Terapkan migration tambahan

1. Pastikan `20261203000100` sudah terpasang. Pada waktu cutover, hentikan penerimaan verifikasi lama dan tunggu pekerjaan yang sudah diterima selesai. Ambil cadangan proyek sesuai tata kelola kelompok.
2. Buka **SQL Editor** pada proyek yang dipilih dengan role pemilik migration. Salin seluruh [20261209000100_spoken_challenge.sql](../supabase/migrations/20261209000100_spoken_challenge.sql), dari `BEGIN` hingga `COMMIT`, dan jalankan sekali. Pertahankan provisioning login serta bucket yang sudah ada. Perubahan DDL dapat mengambil lock singkat pada tabel percobaan.
3. Setelah transaksi selesai, jalankan query baca berikut. Query hanya memeriksa metadata skema dan hak akses.

```sql
SELECT version, name
FROM voiceattend.schema_migrations
WHERE version IN ('20261203000100', '20261209000100')
ORDER BY version;

SELECT relrowsecurity AS rls_enabled, relforcerowsecurity AS rls_forced,
       has_table_privilege('voiceattend_backend', oid, 'SELECT') AS backend_can_read,
       has_column_privilege('voiceattend_backend', oid, 'code_envelope', 'UPDATE') AS backend_can_purge,
       has_table_privilege('anon', oid, 'SELECT') AS anon_can_read,
       has_table_privilege('authenticated', oid, 'SELECT') AS authenticated_can_read,
       has_table_privilege('service_role', oid, 'SELECT') AS service_role_can_read
FROM pg_catalog.pg_class
WHERE oid = to_regclass('voiceattend.spoken_challenges');

SELECT column_name, is_nullable
FROM information_schema.columns
WHERE table_schema = 'voiceattend' AND table_name = 'verification_attempts'
  AND column_name IN ('challenge_id', 'code_check', 'stt_pipeline')
ORDER BY column_name;

SELECT has_column_privilege('voiceattend_app', 'voiceattend.schema_migrations', 'version', 'SELECT')
       AS runtime_can_read_version;
```

Harapkan dua versi, `true` untuk kedua field RLS dan kedua grant backend, `false` untuk tiga role API, tiga kolom nullable, dan `runtime_can_read_version=true`. Migration tidak menambah akses publik ke schema atau membuka endpoint Supabase langsung. Jika SQL gagal, periksa ledger dan galat sebelum mengulang. Migration dan ledger satu transaksi.

## Persiapan Windows CMD

Gunakan checkout yang sudah memuat backend challenge dan `.venv` yang sama dengan ECAPA. Pertahankan instalasi Torch/TorchAudio CUDA yang sudah berfungsi. Simpan constraints dependency terpasang ke `%TEMP%`, agar pip berhenti jika ada konflik versi. Cara ini sama dengan [setup eksperimen STT](stt-experiment.md#windows-cmd).

```bat
cd /d C:\Users\Nathania\Downloads\aol-deeplearning-transfer
.venv\Scripts\python.exe -m pip list --format=freeze > "%TEMP%\voiceattend-stt-constraints.txt"
.venv\Scripts\python.exe -m pip install -r backend\requirements-stt.txt -c "%TEMP%\voiceattend-stt-constraints.txt"
.venv\Scripts\python.exe -m pip check
pushd backend
..\.venv\Scripts\python.exe -m app.spoken_challenge --model small --cache-dir "%LOCALAPPDATA%\VoiceAttend\whisper-small" download
popd
```

Jika constraint berbenturan, periksa paket yang dilaporkan sebelum mengubah instalasi CUDA. Gunakan `STT_DEVICE=cpu` bila perlu menjalankan Whisper di CPU sambil mempertahankan ECAPA di GPU. Ganti path cache di perintah download dan `STT_CACHE_DIR` bersama-sama jika bobot sudah ada di lokasi lain. Adaptor memverifikasi SHA-256 resmi `9ecf779972d90ba49c06d968637d720dd632c55bbf19d441fb42bf17a411e794` saat startup. File resmi yang diverifikasi dapat disalin dari perangkat lain ketika CDN tidak terjangkau. Backend tidak mengunduh bobot Whisper sendiri.

Untuk pengaturan lokal pertama kali, buat kunci acak 32 byte di `backend/.env` yang sudah ada. Perintah berikut mengisi field yang belum diset tanpa mencetak nilainya. Simpan kunci yang sama untuk restart proses dan jangan memindahkannya ke konfigurasi frontend.

```bat
.venv\Scripts\python.exe -c "from pathlib import Path; from secrets import token_hex; from dotenv import dotenv_values, set_key; p=Path('backend/.env'); p.stat(); dotenv_values(p, interpolate=False).get('SPOKEN_CHALLENGE_KEY') or set_key(p, 'SPOKEN_CHALLENGE_KEY', token_hex(32))"
```

Versi demo menggunakan satu kunci AES-256-GCM di luar database. Kunci lama harus tetap tersedia sepanjang window retry. Untuk rotasi, hentikan penerbitan dan admission, drain operasi dan tunggu hingga jendela replay penerbitan dan submit terakhir habis, lalu ganti kunci dan restart backend. Jika kunci hilang, replay penerbitan dan pemrosesan challenge yang masih memerlukan kunci lama dapat mengembalikan `STT_UNAVAILABLE`. Histori percobaan dan hasil submit yang sudah berhasil commit tetap dapat dibaca. Cleanup berkala mengosongkan ciphertext setelah kedua jendela berakhir dan mempertahankan metadata serta referensi operasi.

Jalankan [uji verifikasi Windows CMD](verification-testing.md). Pastikan health melaporkan `database`, `storage`, `model`, dan `stt` sebagai `ready`. Pada cutover frontend, pastikan instance lama benar-benar sudah dihentikan sebelum UI challenge dibuka. Klien lama akan mendapat 422 karena `challenge_id` wajib. Jika cutover gagal, tahan penerimaan absensi otomatis sampai backend challenge siap kembali. Jangan membuka jalur lama pada proyek demo.
