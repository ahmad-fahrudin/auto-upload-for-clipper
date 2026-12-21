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
2. Jalankan uploader interaktif:
   ```bash
   /home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload run
   ```
   Terminal menanyakan: **Akun**, **Video**, **Platform**, **Mode** (`Schedule` + tanggal/jam WIB, `Publish Now`, atau `Draft`), lalu menampilkan **preview lengkap** (termasuk `PINNED COMMENT` siap salin) dan meminta konfirmasi `[y/N]`.

## Perintah Berguna

```bash
# Cek isi antrean & status per platform
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload status

# Validasi isi _post.txt tanpa membuka browser
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload validate --account detik-live --video clip_01.mp4

# Tes aman (berhenti sebelum klik submit akhir)
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload run --dry-run

# Schedule semua klip di queue sekaligus (default jeda natural: 12-25 dtk antar platform, 90-150 dtk antar klip)
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload batch --account detik-live --date 2026-12-21 --slots "07:30,12:30,19:30"

# Salin ulang profil Chrome (tutup Chrome dulu)
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload import-profile --overwrite
```

## Aturan Pengarsipan

- Status per platform dicatat di `<nama_video>.status.json`.
- Jika 1 platform gagal, file tetap tinggal di `queue/` agar bisa retry platform yang belum `done` saja tanpa double-upload.
- Video + `_post.txt` + `.status.json` otomatis dipindah ke `uploaded/<akun>/<YYYY-MM-DD>/` **hanya setelah semua 4 platform berstatus `done`**.
