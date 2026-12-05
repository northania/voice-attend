# Integrasi frontend VoiceAttend

Pemetaan memakai prefix `/api/v1` dan nama halaman dari [alur wireframe](page-flows.md). [Kontrak API](api-contract.md) adalah acuan untuk request, respons, autentikasi dan galat runtime. Untuk konfigurasi demo dan checklist browser, lihat [panduan handoff](frontend-handoff.md).

| Halaman | Endpoint dan state |
| --- | --- |
| 01 · Beranda | Tampilkan **Deep Learning** dan **R.501** sebagai teks tetap. Navigasi ke Absen, Daftar suara, atau Akses dosen. `GET /health` dapat dipakai untuk indikator ketersediaan, tanpa menjadikannya prasyarat membuka formulir. |
| 02a · Daftar suara | `POST /audio/quality` per klip, lalu `POST /enrollments`. State per slot: kosong, merekam, memeriksa, diterima, perlu rekam ulang. Rekam ulang per slot dan abaikan respons lama bila klip berubah. Tampilkan persetujuan berversi untuk verifikasi dan eksperimen selama proyek. Saat simpan, tampilkan proses sampai **201** mengonfirmasi pendaftaran. Jika NIM duplikat, tampilkan galat pada NIM. Jika simpan gagal sementara, pertahankan input selama halaman aktif dan ulangi dengan key yang sama. |
| 02b · Mulai absensi | `GET /students`, `GET /sessions?status=active`, `GET /sessions/{session_id}`, serta `GET /events`. State memuat saat fetch pertama. Bedakan daftar kosong dari galat jaringan. Pertahankan pilihan ID yang masih valid setelah refetch. Bila sesi tutup, hapus pilihan yang tidak lagi aktif dan minta pilih kembali. Pilihan sesi/pertemuan tetap tersedia. |
| 03 · Rekam suara | `GET /sessions/{session_id}`, `POST /audio/quality`, lalu `POST /sessions/{session_id}/verifications`. State kosong, izin mikrofon ditolak, merekam, unggah, memeriksa, rekaman diterima, kirim verifikasi, atau gagal. Jika kualitas gagal, beri alasan dan izinkan rekam ulang. Jika sesi tutup sebelum admission, arahkan ke pemilih sesi. Saat permintaan sudah dikirim, tunggu konfirmasi server karena percobaan yang diterima tepat waktu boleh selesai setelah sesi tutup. |
| 04 · Hasil verifikasi | Gunakan respons submit yang disimpan di memori halaman. `saved` menampilkan **Kehadiran tersimpan**. `already_recorded` menampilkan **Kehadiran sudah tercatat** tanpa menyatakan catatan baru. Untuk `ULANGI` atau kualitas gagal, sediakan rekam ulang. Untuk `TOLAK`, tampilkan penolakan tanpa status hadir. Galat simpan/inferensi menampilkan kegagalan atau status belum terkonfirmasi, dengan retry key sama. Bila halaman dibuka tanpa respons, arahkan kembali ke Mulai absensi. **Absen peserta berikutnya** mengosongkan identitas, klip, dan hasil sebelumnya. |
| 05 · Akses dosen | `GET /admin/access` memeriksa sesi yang sudah ada. `POST /admin/access` mengirim kode admin dan membuka panel setelah **200**. Tangani loading, kode keliru, dan layanan gagal. |
| 06 · Panel dosen | Periksa akses, ambil `GET /sessions`, lalu `GET /admin/sessions/{session_id}/report` dan detail baris bila diminta. Hubungkan `GET /admin/events`. Gunakan `POST /admin/sessions/{session_id}/close`, `POST /admin/sessions/{session_id}/report/{student_id}/corrections`, dan `GET /admin/sessions/{session_id}/report.csv`. State kosong bisa berarti belum ada sesi, sesi belum aktif, atau filter tanpa hasil. Saat koreksi diminta, pertahankan alasan dan pilihan sampai sukses, serta tampilkan galat per field. Refetch rekap/detail setelah koreksi atau penutupan. Menutup sesi yang sudah tertutup dengan aksi baru menghasilkan 200 tanpa perubahan batas sesi. Detail peserta pada sesi terjadwal menghasilkan `PARTICIPANT_NOT_FOUND`. Unduh CSV hanya setelah respons 200. **Kunci panel** memanggil `DELETE /admin/access`. |
| 07 · Buat sesi baru | `POST /admin/sessions`. Form nomor pertemuan, tanggal, jam mulai, dan jam selesai dalam WIB. Tahan tombol saat simpan, tampilkan galat tanggal/jam/duplikasi, dan navigasikan ke panel pada **201**. |

## Cookie panel dan privasi

- Gunakan origin yang sama atau dua origin satu site dengan CORS eksplisit. Untuk dev server terpisah, gunakan `http://127.0.0.1:5173` dan API `http://127.0.0.1:8000`, dengan `credentials: "include"` pada fetch admin. Token `HttpOnly` tidak dibaca JavaScript. Kode admin hanya berada di input selama permintaan dan dikosongkan setelah submit. Jangan simpan kode atau token di localStorage, URL, atau log.
- Cek akses saat masuk panel dan ketika kembali dari tab yang lama tidak aktif. Pada `401`, event `admin.locked`, atau **Kunci panel**, tutup stream admin, kosongkan data rekap dan detail dari state UI, batalkan fetch admin, dan kembali ke akses dosen. Bila penguncian gagal mencapai server, UI tetap menyembunyikan panel dan memberi opsi mengulang pencabutan. Jangan menyatakan sesi server sudah dicabut sampai **204** diterima.
- Pilihan publik hanya berisi nama, NIM, ID mahasiswa, dan metadata sesi sesuai endpoint terpisah. Data rekap dan riwayat diambil hanya melalui endpoint admin dengan pemeriksaan cookie server. UI tidak menerima embedding, audio pendaftaran, atau lokasi Storage. Abaikan respons admin yang datang setelah panel dikunci.

## Rekap, koreksi, dan CSV

- Daftar rekap memakai pencarian `q` pada nama/NIM serta `limit` dan `offset`. `BELUM_HADIR` muncul jika belum ada catatan. Tampilkan status kehadiran dan sumber `voice` atau `manual` terpisah dari hasil percobaan pada detail.
- Koreksi memakai cookie admin, origin aplikasi, `Idempotency-Key`, status, dan alasan. Koreksi berlaku untuk peserta sesi aktif atau tertutup. Jika sesi masih terjadwal, tampilkan galat `409 SESSION_NOT_STARTED`. Koreksi ke status yang sama sebagai aksi baru menetapkan sumber `manual` dan mencatat alasan dengan nilai sebelum dan sesudah yang sama. Replay dengan key dan payload yang sama mengembalikan respons dan ID audit yang sama. Refresh rekap dan detail setelah konfirmasi.
- CSV mengunduh seluruh peserta sesi meskipun rekap sedang dicari atau berpaginasi. Gunakan nama file dari `Content-Disposition`; CORS mengekspos header ini bagi origin yang diizinkan. Saat impor ke Excel, atur NIM sebagai teks agar nol awal tetap tampil.

## Upload dan status hasil

Gunakan `FormData` agar browser menetapkan boundary. Satu file pendaftaran per K01–K03 dan satu file per absensi. Batas frontend dan backend adalah **20.000.000 byte per klip**, total body sesuai kontrak. Periksa ukuran lokal sebelum unggah, beri pemutar preview via object URL, dan lepas URL serta referensi Blob saat diganti atau alur selesai. Periksa `MediaRecorder.isTypeSupported` sebelum memilih kandidat seperti WebM/Opus atau MP4/AAC. Uji Blob aktual lewat endpoint kualitas dan sediakan unggah file sebagai fallback. Batas waktu klip 2–30 detik dan keputusan kualitas berlaku di server.

`quality.accepted` berarti klip lolos pemeriksaan. `model_result` hanya keputusan pencocokan. `attendance_state` menentukan pesan penyimpanan. Untuk galat jaringan atau 503, commit mungkin sudah terjadi. Tahan key, field, dan Blob yang sama sepanjang retry. Gunakan snapshot GET untuk keadaan terbaru karena replay membawa respons dari operasi awal. Untuk klip baru buat key baru. Jangan gunakan storage browser permanen untuk audio. Setelah timeout, tampilkan status belum terkonfirmasi dan izinkan retry dengan key sama sebelum menawarkan aksi baru.

## Realtime

Gunakan **SSE lewat backend**, dengan PostgreSQL `LISTEN/NOTIFY` untuk invalidasi antarproses. Dengan origin yang sama, stream admin dapat memakai cookie akses panel, dan stream publik berjalan tanpa akun mahasiswa. Ini menyediakan pembaruan satu arah dengan payload kecil, tanpa token Supabase di browser. Supabase menyediakan database. Backend tetap harus menerbitkan perubahan dan frontend harus memasang subscription.

1. Saat membuka halaman, fetch data awal dan buka `EventSource` sesuai halaman. Listener database backend sudah aktif sebelum mengirim `sync` awal. Refetch setelah `sync` pertama agar perubahan di antara fetch awal dan subscription tidak terlewat. Setelah itu gabungkan notifikasi burst dengan debounce singkat, cegah respons lama menimpa hasil lebih baru, dan refetch endpoint terkait.
2. Emit `students.changed` setelah commit pendaftaran, `sessions.changed` setelah pembuatan/penutupan sesi, dan `report.changed` setelah commit yang mengubah rekap atau detail percobaan. Pendaftaran baru mengirim invalidasi rekap untuk sesi yang aktif pada timestamp pendaftaran. Payload admin hanya membawa ID sesi, tanpa data pribadi. Gunakan notifikasi transaksional PostgreSQL agar perubahan hanya terlihat setelah commit. Stream admin perlu pemeriksaan sesi pada pengiriman event dan heartbeat, serta sinyal pencabutan internal agar stream aktif bisa ditutup.
3. Gunakan `server_now` untuk memperkirakan timer refetch pada batas jadwal terdekat. Pada filter aktif yang kosong, jadwalkan dari sesi terjadwal yang tersedia pada daftar sesi. Gunakan `sync` tiap 30 detik serta refetch ketika tab kembali terlihat untuk mengoreksi drift, perubahan alami jadwal, dan notifikasi yang terlewat. Refetch pilihan mahasiswa, sesi, atau rekap sesuai konteks stream. Pertahankan data sebelumnya saat reconnect dengan indikator pembaruan tertunda.
4. Biarkan `EventSource` menyambung ulang selama halaman aktif. Jika listener DB terputus, backend menutup stream, sehingga klien bisa menerima `sync` baru dan melakukan refetch saat tersambung kembali. Bila `readyState` menjadi `CLOSED` setelah kegagalan handshake seperti HTTP 503, buat ulang `EventSource` dengan jeda bertahap selama halaman masih aktif. Untuk stream admin, cek `GET /admin/access` sebelum membuka ulang. Jika responsnya 401, tutup stream, bersihkan panel, dan minta akses lagi. Stop stream saat halaman ditinggalkan atau panel dikunci.

SSE memerlukan koneksi HTTP panjang, proxy yang tidak melakukan buffering, dan koneksi PostgreSQL listener khusus dengan sesi stabil (hindari pooler transaksi untuk `LISTEN`). Tidak ada antrean event persisten, dan jadwal refresh mengandalkan timer serta heartbeat. API snapshot tetap menjadi sumber tampilan. Gunakan satu stream per konteks aktif agar jumlah koneksi tetap kecil.


Backend juga memeriksa batas waktu mulai dan selesai memakai jam PostgreSQL sekitar setiap dua detik dan mengirim `sessions.changed`. Untuk panel, sinyal ini juga menjadi alasan membaca ulang rekap sesi yang sedang ditampilkan. Demo didukung untuk satu worker. Setiap worker memiliki listener, antrean, dan pemeriksaan jadwal sendiri, sehingga deployment multi-worker belum diverifikasi dan sinyal jadwal bisa berulang ketika berpindah worker. Notifikasi PostgreSQL dan antrean SSE tidak menyimpan histori. Reconnect, termasuk sesudah restart, membaca ulang snapshot.

Contoh koneksi publik dan admin berikut mengasumsikan satu origin. Untuk frontend pada origin berbeda yang masih satu site, konfigurasikan origin eksplisit di `FRONTEND_ORIGINS`. Gunakan `withCredentials: true` untuk stream admin dan `credentials: "include"` untuk fetch admin. Cookie panel memakai `SameSite=Strict`, sehingga frontend lintas site memerlukan penempatan yang sesuai sebelum bisa memakai cookie.

Contoh berikut menggabungkan invalidasi selama 250 ms dan menjaga satu refetch aktif per stream. Callback `fetchSnapshot` mengambil data dari endpoint biasa, memakai ID sesi dan halaman yang masih dipilih, serta membuang respons jika konteks sudah berubah. Callback harus menghormati sinyal pembatalan. Simpan fungsi `stop` yang dikembalikan untuk dipanggil saat meninggalkan halaman atau mengunci panel.

```javascript
function startEvents({ api, admin, selectedSessionId, fetchSnapshot, onLocked }) {
  const path = admin ? "/admin/events" : "/events";
  const abort = new AbortController();
  const pending = new Set();
  let source, refreshTimer, reconnectTimer;
  let fetching = false;
  let delay = 1000;

  function schedule(...resources) {
    if (abort.signal.aborted) return;
    resources.forEach(resource => pending.add(resource));
    if (fetching || refreshTimer || !pending.size) return;
    refreshTimer = setTimeout(async () => {
      refreshTimer = undefined;
      fetching = true;
      const resources = Array.from(pending);
      pending.clear();
      try {
        await fetchSnapshot(resources, abort.signal);
      } catch {
        // The page can surface snapshot errors in its own fetch callback.
      } finally {
        fetching = false;
        schedule();
      }
    }, 250);
  }

  function stop() {
    abort.abort();
    source?.close();
    clearTimeout(refreshTimer);
    clearTimeout(reconnectTimer);
  }

  function locked() {
    stop();
    onLocked();
  }

  function retry() {
    if (abort.signal.aborted || reconnectTimer) return;
    reconnectTimer = setTimeout(async () => {
      try {
        if (admin) {
          const status = await fetch(api + "/admin/access", {
            credentials: "include", signal: abort.signal,
          });
          if (status.status === 401) return locked();
          if (!status.ok) return;
        }
        if (!abort.signal.aborted) connect();
      } catch {
        // A transient network failure keeps this stream eligible for retry.
      } finally {
        reconnectTimer = undefined;
        if (source.readyState === EventSource.CLOSED) retry();
      }
    }, delay);
    delay = Math.min(delay * 2, 15000);
  }

  function connect() {
    source?.close();
    const stream = new EventSource(api + path, { withCredentials: admin });
    source = stream;
    stream.addEventListener("sync", () => {
      delay = 1000;
      schedule(...(admin ? ["sessions", "report"] : ["sessions", "students"]));
    });
    stream.addEventListener("sessions.changed", () =>
      admin ? schedule("sessions", "report") : schedule("sessions"));
    if (admin) {
      stream.addEventListener("report.changed", event => {
        if (JSON.parse(event.data).session_id === selectedSessionId()) schedule("report");
      });
      stream.addEventListener("admin.locked", locked);
    } else {
      stream.addEventListener("students.changed", () => schedule("students"));
    }
    stream.addEventListener("error", () => {
      if (source === stream && stream.readyState === EventSource.CLOSED) retry();
    });
  }

  connect();
  return stop;
}
```
