# Clipper Auto-Uploader

Bot lokal **Python + Playwright** untuk menyiapkan upload video (`.mp4` + `_post.txt`) ke **YouTube Shorts**, **TikTok**, **Instagram Reels** (Meta Business Suite), dan **Facebook Reels** (Professional Dashboard).

- **1 video** per perintah (`batch` multi-video dinonaktifkan), bisa pilih **1 atau beberapa platform** (mis. `ig,tt`).
- Bot langsung membuka semua tab yang dipilih, mengisi file/judul/caption/hashtag dan jadwal schedule **tanpa menunggu upload selesai** dan **tanpa klik submit akhir**.
- Browser Chrome **dibiarkan terbuka** sampai kamu tutup sendiri.

## Setup Awal (1x)

```bash
# Salin profil Chrome yang sudah login (tutup Chrome dulu)
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload import-profile

# Cek sesi login per akun
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload login --account detik-live
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload login --account ruang-dengar
```

## Format File di `queue/<akun>/`

Taruh pasangan `<nama_video>.mp4` dan `<nama_video>_post.txt`:

```text
JUDUL (YouTube Shorts, max 100 char):
Judul video maks 100 karakter UTF-16

CAPTION (TikTok / Reels):
Caption dan #hashtag

PINNED COMMENT:
Komentar tersemat (opsional)
```

*(Deskripsi YouTube selalu dikosongkan otomatis.)*

## Perintah

```bash
# Jalankan interaktif (pilih akun → 1 video → 1 atau beberapa platform → mode)
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload run

# Langsung 1 video ke beberapa platform (alias: yt, tt, ig, fb, atau all)
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload run \
  --account detik-live \
  --video clip_01.mp4 \
  --platforms ig,tt \
  --mode schedule \
  --at "2026-12-22 19:30"

# Cek antrean & status
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload status

# Validasi _post.txt tanpa buka browser
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload validate --account detik-live --video clip_01.mp4

# Tes isi form tanpa mengubah status
/home/fahrudin/clipper/auto-uploads/.venv/bin/auto-upload run --dry-run
```

## Alur Selesai & Arsip

- Cek progres upload & klik tombol `Schedule` / `Publish` / `Share` / `Post` sendiri di tiap tab, lalu **tutup jendela Chrome** jika sudah selesai semua.
- Setelah Chrome ditutup, terminal langsung menanyakan: `Pindahkan '<video>' dari queue/ ke uploaded/ sekarang? [y/N]:` — jawab `y` untuk langsung memindahkan video + `_post.txt` + `.status.json` ke `uploaded/<akun>/<YYYY-MM-DD>/`, atau `n`/Enter untuk membiarkannya di `queue/`.
- Untuk memindahkan video yang sudah terlanjur selesai upload di luar sesi `run`, gunakan:
  ```bash
  .venv/bin/auto-upload done --account ruang-dengar
  # atau sekaligus semua video di queue akun tersebut:
  .venv/bin/auto-upload done --account ruang-dengar --all
  ```
