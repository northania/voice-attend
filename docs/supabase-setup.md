# Menyiapkan Supabase development untuk VoiceAttend

Gunakan **SQL Editor di Dashboard Supabase** untuk menerapkan migration dari Codex web. Skema dikelola oleh file SQL berurutan di `supabase/migrations/`. Versi dicatat di `voiceattend.schema_migrations` oleh file migration itu sendiri. Untuk proyek ini, gunakan riwayat tersebut dan jalur SQL Editor yang sama untuk migration berikutnya.

## 1. Pilih project development

Masuk ke [Supabase Dashboard](https://supabase.com/dashboard/projects), buka project **development** yang masih kosong, lalu pilih **SQL Editor → New query**. Pastikan nama project benar sebelum menjalankan SQL. Gunakan role editor bawaan `postgres`, yang memerlukan hak membuat skema dan role. Role ini menjadi pemilik objek migration.

## 2. Terapkan migration pertama

1. Di checkout Codex, buka [20261203000100_initial_voiceattend.sql](../supabase/migrations/20261203000100_initial_voiceattend.sql). Pastikan Anda bisa menyalin seluruh file dari checkout yang sedang dikerjakan. Cabang GitHub baru memuat file tersebut setelah commit dan push.
2. Salin **seluruh** file, dari `BEGIN;` sampai `COMMIT;`, ke query kosong di SQL Editor. Klik **Run** satu kali. File membuat sembilan tabel aplikasi, role grup `voiceattend_backend`, dan satu tabel metadata migration. File mencatat versi `20261203000100` tepat sebelum commit dalam transaksi yang sama.
3. Jika editor melaporkan galat, simpan teks galat untuk diagnosis dan periksa versi dengan query pada langkah 3. Kegagalan transaksi tidak mencatat versi. Jika versi sudah tercatat, lanjutkan ke verifikasi. Jika ada benturan nama skema atau role dan versi belum tercatat, periksa objek yang sudah ada sebelum mencoba lagi. Prosedur instalasi tidak memerlukan reset database.

## 3. Verifikasi tabel, constraint, akses, dan versi

Buka **New query** terpisah. Jalankan kueri baca berikut:

```sql
SELECT version, name, applied_at
FROM voiceattend.schema_migrations
ORDER BY version;

SELECT tablename, rowsecurity
FROM pg_tables
WHERE schemaname = 'voiceattend'
ORDER BY tablename;

SELECT table_name, constraint_type, constraint_name
FROM information_schema.table_constraints
WHERE table_schema = 'voiceattend'
ORDER BY table_name, constraint_type, constraint_name;

SELECT
    has_schema_privilege('anon', 'voiceattend', 'USAGE') AS anon_schema_access,
    has_table_privilege('anon', 'voiceattend.voice_profiles', 'SELECT') AS anon_can_read_embeddings,
    has_table_privilege('anon', 'voiceattend.attendance', 'INSERT') AS anon_can_write_attendance,
    has_table_privilege('authenticated', 'voiceattend.admin_sessions', 'SELECT') AS authenticated_can_read_admin,
    has_schema_privilege('voiceattend_backend', 'voiceattend', 'USAGE') AS backend_schema_access;
```

- Riwayat menampilkan satu baris versi `20261203000100` dengan nama `initial_voiceattend`.
- Daftar menampilkan sembilan tabel aplikasi dengan `rowsecurity = true` dan satu tabel metadata `schema_migrations` yang hanya bisa diakses pemilik. Constraint mencakup PK, FK, NIM unik, `voice_profiles_embedding_valid`, PK gabungan kehadiran, `sessions_wib_date`, dan `api_operations_scope_key_unique`.
- Empat kolom pemeriksaan akses publik di atas bernilai `false`, dan `backend_schema_access` bernilai `true`.
- Buka pengaturan **Data API** dan biarkan `voiceattend` di luar daftar **Exposed schemas**. Backend nantinya memakai koneksi PostgreSQL langsung dengan nama tabel lengkap seperti `voiceattend.students`. [Skema kustom Supabase](https://supabase.com/docs/guides/api/using-custom-schemas)

## 4. Buat bucket privat

1. Di project yang sama, buka **Storage → New bucket**.
2. Isi nama persis `enrollment-audio`. Biarkan opsi **Public bucket** nonaktif, lalu klik **Create bucket**.
3. Buka bucket yang baru dibuat dan periksa pengaturannya untuk memastikan akses publik nonaktif. Biarkan bucket kosong dan jangan tambahkan kebijakan baca/tulis untuk `anon` atau `authenticated` pada tahap ini. [Membuat bucket di Dashboard](https://supabase.com/docs/guides/storage/buckets/creating-buckets)

## 5. Batas tahap ini

Migration memberi izin SQL terbatas kepada grup `voiceattend_backend` tanpa login. Pada tahap integrasi, buat login backend khusus yang menjadi anggota grup tersebut, tanpa kepemilikan tabel, superuser, atau `BYPASSRLS`. Gunakan login itu untuk `DATABASE_URL`; simpan akses `postgres` untuk migration. Skema privat, grants, dan RLS membatasi akses bersama-sama. Role yang memiliki `BYPASSRLS` dapat melewati kebijakan RLS jika diberi akses SQL.

Setelah skema dan bucket dibuat, backend masih belum tersambung. Driver dan pemeriksaan koneksi PostgreSQL, konfigurasi `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_STORAGE_KEY`, dan integrasi Storage masih berada di tahap berikutnya. Readiness aplikasi tetap belum konfirmasi. Tidak ada data mahasiswa, audio, atau fitur bisnis yang dibuat oleh setup ini. Saat kredensial digunakan nanti, masukkan hanya di konfigurasi server seperti `backend/.env`.

Status penerapan remote dilihat dari query versi di project Anda. Pengujian migration pada PostgreSQL lokal hanya memverifikasi skema dan hak akses SQL.
