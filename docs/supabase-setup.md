# Menyiapkan Supabase development untuk VoiceAttend

Gunakan **SQL Editor di Dashboard Supabase** untuk menerapkan migration dari Codex web. Skema dikelola oleh file SQL berurutan di `supabase/migrations/`. Versi dicatat di `voiceattend.schema_migrations` oleh file migration itu sendiri. Untuk proyek ini, gunakan riwayat tersebut dan jalur SQL Editor yang sama untuk migration berikutnya.

Jika skema awal dan login runtime sudah terpasang, lanjutkan ke [migration tambahan spoken challenge](spoken-challenge-migration.md). Proyek baru menyelesaikan panduan fondasi ini terlebih dahulu.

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
- Daftar menampilkan sembilan tabel aplikasi dengan `rowsecurity = true` dan satu tabel metadata `schema_migrations` yang dikelola pemilik. Setelah provisioning login, kolom `version` juga dapat dibaca login tersebut. Constraint mencakup PK, FK, NIM unik, `voice_profiles_embedding_valid`, PK gabungan kehadiran, `sessions_wib_date`, dan `api_operations_scope_key_unique`.
- Empat kolom pemeriksaan akses publik di atas bernilai `false`, dan `backend_schema_access` bernilai `true`.
- Buka pengaturan **Data API** dan biarkan `voiceattend` di luar daftar **Exposed schemas**. Backend nantinya memakai koneksi PostgreSQL langsung dengan nama tabel lengkap seperti `voiceattend.students`. [Skema kustom Supabase](https://supabase.com/docs/guides/api/using-custom-schemas)

## 4. Buat bucket privat

1. Di project yang sama, buka **Storage → New bucket**.
2. Isi nama persis `enrollment-audio`. Biarkan opsi **Public bucket** nonaktif, lalu klik **Create bucket**.
3. Buka bucket yang baru dibuat dan periksa pengaturannya untuk memastikan akses publik nonaktif. Biarkan bucket kosong dan jangan tambahkan kebijakan baca/tulis untuk `anon` atau `authenticated` pada tahap ini. [Membuat bucket di Dashboard](https://supabase.com/docs/guides/storage/buckets/creating-buckets)

## 5. Siapkan login PostgreSQL backend

Jika project development sudah memiliki versi `20261203000100`, sembilan tabel aplikasi dengan RLS, dan bucket privat, lanjutkan di sini.

1. Di **SQL Editor → New query**, pastikan project development yang benar dan gunakan role editor `postgres`, pemilik migration.
2. Salin seluruh [template provisioning login backend](../supabase/provisioning/create_backend_login.sql), mulai `BEGIN;` sampai `COMMIT;`, ke editor. Ganti hanya placeholder `<GANTI_DENGAN_PASSWORD_KUAT>` dengan password acak minimal 32 karakter dari generator pengelola password. Gunakan huruf, angka, garis bawah, atau tanda hubung. Simpan password di pengelola password dan perlakukan teks query yang telah diisi sebagai rahasia.
3. Jalankan sekali. Template memeriksa placeholder dan menolak login yang sudah ada tanpa mengganti password. Login `voiceattend_app` menerima hak grup `voiceattend_backend` tanpa superuser, kepemilikan tabel, atau `BYPASSRLS`. Ia mendapat izin membaca kolom `version` pada ledger agar readiness dapat memeriksa migration. Simpan role `postgres` untuk migration. Jangan simpan atau bagikan salinan query yang sudah berisi password.

## 6. Peroleh URI dan key untuk runtime

1. Buka **Connect → Session pooler** di Dashboard Supabase. Salin templat URI dari Dashboard termasuk host, port `5432`, nama database, dan suffix `.<PROJECT-REF>`. Ganti nama login dari `postgres.<PROJECT-REF>` menjadi `voiceattend_app.<PROJECT-REF>` dan ganti placeholder password dengan password login backend. Nama database biasanya tetap `postgres`. Hasil lengkap adalah `DATABASE_URL`. [Dokumentasi koneksi PostgreSQL](https://supabase.com/docs/guides/database/connecting-to-postgres)
2. Gunakan Session pooler untuk lingkungan Codex ini karena probe lokal tidak menemukan rute IPv6. Direct connection dapat dipakai oleh runtime yang memiliki konektivitas IPv6 atau project dengan add-on IPv4. Direct connection memakai login `voiceattend_app` tanpa suffix. Backend memakai pool lokal hingga empat koneksi dan mendukung Direct atau Session pooler, keduanya di port `5432` pada Supabase. Transaction pooler di port `6543` tidak dipakai. Keterjangkauan Session pooler dari runtime ini belum diuji ke project Anda. [Mode koneksi dan dukungan IP](https://supabase.com/docs/guides/database/connecting-to-postgres)
3. Backend selalu memverifikasi sertifikat dan hostname PostgreSQL dengan `verify-full`. Jika CA yang diperlukan tidak ada di trust store runtime, unduh sertifikat CA melalui **Database Settings → SSL Configuration**, sediakan file itu pada mesin yang menjalankan backend, lalu tambahkan parameter `sslrootcert` berisi path file tersebut pada URI, dengan URL encoding bila diperlukan. [Konfigurasi TLS Supabase](https://supabase.com/docs/guides/platform/ssl-enforcement)
4. Ambil **Project URL** HTTPS dari dialog **Connect** dan gunakan URL dasar tanpa path untuk `SUPABASE_URL`. Buka **Settings → API Keys** untuk memperoleh **Secret key** berawalan `sb_secret_` khusus backend, lalu gunakan sebagai `SUPABASE_STORAGE_KEY`. Readiness mengirim key lewat header `apikey` untuk membaca metadata bucket privat. Key publishable atau anon tidak sesuai. Secret key memiliki akses tinggi dan harus berada di sisi server. [Panduan API keys Supabase](https://supabase.com/docs/guides/getting-started/api-keys)

| Variabel | Nilai yang disiapkan | Perlakuan |
| --- | --- | --- |
| `DATABASE_URL` | URI login backend, termasuk password | Rahasia |
| `SUPABASE_URL` | Project URL HTTPS | Bukan kredensial |
| `SUPABASE_STORAGE_KEY` | Secret key backend | Rahasia |

Jangan kirim password, URI lengkap, atau Secret key melalui chat, commit, tangkapan layar, log, atau konfigurasi frontend.

## 7. Konfirmasi secret tersedia bagi proses backend di Codex

Pemeriksaan pada lingkungan Codex untuk tahap ini menemukan daftar secret dan variabel runtime kosong. Ketiga nama di atas juga belum tersedia pada proses runtime. Mekanisme UI yang bisa mengirim secret ke proses backend pada instance ini belum terverifikasi. Secret yang hanya tersedia ke setup script tidak cukup. Tunjukkan bagian pengaturan environment yang Anda lihat beserta labelnya, dengan semua nilai secret disembunyikan, sebelum mengikuti instruksi memasukkan kredensial. [Dokumentasi environment Codex](https://learn.chatgpt.com/docs/environments/cloud-environment#environment-variables-and-secrets)

Setelah mekanisme runtime aman dikonfirmasi dan dikonfigurasi, verifikasi dari lingkungan yang akan menjalankan Uvicorn dengan pemeriksaan nama saja:

```bash
python - <<'CHECK_ENV'
import os

for name in ("DATABASE_URL", "SUPABASE_URL", "SUPABASE_STORAGE_KEY"):
    print(f"{name}: {'tersedia' if os.environ.get(name) else 'belum tersedia'}")
CHECK_ENV
```

Setelah proses aplikasi menerima ketiganya, `GET /api/v1/health` hanya mengembalikan HTTP 200 jika login dan versi PostgreSQL valid serta metadata bucket menunjukkan privat. Model tetap `not_checked`. Pemeriksaan ini tidak mengunggah atau menghapus objek. Enrollment, inference, absensi, panel dosen, dan realtime belum tersedia.
