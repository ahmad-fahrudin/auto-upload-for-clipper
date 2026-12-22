# Clipper Auto-Uploader (Detik Live & Ruang Dengar)

Bot lokal **Python + Playwright** yang langsung membaca file `<nama_video>.mp4` dan **`<nama_video>_post.txt`** hasil `video-clipper` dari folder `queue/` — tanpa langkah AI tambahan — lalu mengupload ke 4 platform secara terpisah:

- **YouTube Shorts** (`title` maks 100 karakter UTF-16, `description` selalu dikosongkan)
- **TikTok** (caption + hashtag dari `CAPTION` di `_post.txt`)
- **Instagram Reels** lewat **Meta Business Suite** (`Create reel` langsung menangkap dialog file lokal, khusus IG saja)
- **Facebook Reels** langsung lewat `facebook.com/reels/create` (terpisah dari IG)

## Setup Sekali Awal

Salin profil Chrome yang sudah login (tutup Google Chrome dulu):
```bash
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload import-profile
```
Lalu cek sesi login (cukup 1x per akun):
```bash
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload login --account detik-live
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload login --account ruang-dengar
```

## Alur Harian (Cuma 2 Langkah)

1. Drop sepasang file hasil clipper ke `queue/detik-live/` atau `queue/ruang-dengar/`:
   - `clip_01_judul.mp4`
   - `clip_01_judul_post.txt` *(berisi `JUDUL`, `CAPTION`, dan opsional `PINNED COMMENT`)*
2. Jalankan uploader interaktif (**wajib 1 video & 1 platform per perintah**):
   ```bash
   /home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload run
   ```
   Terminal menanyakan: **Akun**, **1 Video**, **1 Platform**, **Mode** (`Schedule` + tanggal/jam WIB, `Publish Now`, atau `Draft`), lalu menampilkan **preview lengkap** (termasuk `PINNED COMMENT` siap salin) dan meminta konfirmasi `[y/N]`.
   Bot akan mengupload file, mengisi judul/caption/hashtag dan jadwal schedule, **menunggu upload selesai**, lalu **berhenti di halaman akhir tanpa mengklik tombol Upload/Schedule/Share/Post** supaya kamu yang klik sendiri di jendela Chrome. Setelah itu kembali ke terminal untuk konfirmasi `y` (tandai `done`) atau `N` (tetap `pending`).

## Perintah Berguna

```bash
# Cek isi antrean & status per platform
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload status

# Validasi isi _post.txt tanpa membuka browser
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload validate --account detik-live --video clip_01.mp4

# Tes aman (berhenti sebelum klik submit akhir)
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload run --dry-run

# Siapkan 1 video ke 1 platform tertentu (berhenti sebelum klik submit akhir)
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload run --account detik-live --video clip_01.mp4 --platforms youtube --mode schedule --at "2026-12-22 19:30"

# Catatan: mode `batch` dan `--platforms all` dinonaktifkan agar upload dilakukan satu per satu.

# Salin ulang profil Chrome (tutup Chrome dulu)
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload import-profile --overwrite
```

## Aturan Pengarsipan

- Status per platform dicatat di `<nama_video>.status.json`.
- Jika 1 platform gagal, file tetap tinggal di `queue/` agar bisa retry platform yang belum `done` saja tanpa double-upload.
- Video + `_post.txt` + `.status.json` otomatis dipindah ke `uploaded/<akun>/<YYYY-MM-DD>/` **hanya setelah semua 4 platform berstatus `done`**.
