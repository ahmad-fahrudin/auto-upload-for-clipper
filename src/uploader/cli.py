"""Interactive CLI for clipper auto-uploader."""

from __future__ import annotations

import argparse
import random
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from uploader import PLATFORMS
from uploader.browser import import_chrome_profile, open_account_browser, run_login_session
from uploader.config import AccountConfig, AppConfig, load_config
from uploader.metadata import (
    count_hashtags,
    list_queue_videos,
    load_metadata,
    metadata_source_label,
    yt_char_len,
)
from uploader.platforms import UPLOADERS
from uploader.platforms.base import UploadRequest, save_screenshot
from uploader.status import archive_if_complete, load_status, mark_platform_result
from uploader.transcribe import transcribe_video_cuda

console = Console()


def _prompt_choice(title: str, options: list[tuple[str, str]], default_idx: int = 1) -> str:
    console.print(f"\n[bold cyan]{title}[/bold cyan]")
    for idx, (_, label) in enumerate(options, start=1):
        marker = " [dim](default)[/dim]" if idx == default_idx else ""
        console.print(f"  {idx}) {label}{marker}")
    while True:
        raw = input(f"Pilih nomor [default {default_idx}]: ").strip()
        if not raw:
            return options[default_idx - 1][0]
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1][0]
        console.print("[yellow]Pilihan tidak valid, masukkan nomor yang tersedia.[/yellow]")


def _select_account(cfg: AppConfig, raw_account: str | None) -> AccountConfig:
    if raw_account:
        if raw_account not in cfg.accounts:
            valid = ", ".join(cfg.accounts.keys())
            raise SystemExit(f"Akun '{raw_account}' tidak ditemukan di config/accounts.yaml (tersedia: {valid}).")
        return cfg.accounts[raw_account]
    opts = [(k, f"{acc.display_name} ({k})") for k, acc in cfg.accounts.items()]
    chosen = _prompt_choice("Pilih akun channel:", opts, default_idx=1)
    return cfg.accounts[chosen]


def _select_video(account: AccountConfig, raw_video: str | None) -> Path:
    if raw_video:
        p = Path(raw_video)
        if not p.is_absolute():
            p = account.queue_dir / raw_video
        if not p.exists():
            raise SystemExit(f"Video tidak ditemukan: {p}")
        return p

    videos = list_queue_videos(account.queue_dir)
    if not videos:
        raise SystemExit(
            f"Folder antrean kosong: {account.queue_dir}\n"
            "Drop file .mp4 terlebih dahulu ke folder tersebut."
        )

    opts: list[tuple[str, str]] = []
    for v in videos:
        st = load_status(v)
        done = [p for p in PLATFORMS if st["platforms"].get(p, {}).get("state") == "done"]
        src_label = metadata_source_label(v)
        status_label = f"done:{len(done)}/4"
        opts.append((str(v), f"{v.name} [teks:{src_label}, {status_label}]"))

    chosen = _prompt_choice(f"Pilih video di queue/{account.key}/:", opts, default_idx=1)
    return Path(chosen)


def _select_platforms(video: Path, raw_platforms: str | None) -> tuple[str, ...]:
    if raw_platforms:
        if raw_platforms.strip().lower() == "all":
            return PLATFORMS
        items = [p.strip().lower() for p in raw_platforms.split(",") if p.strip()]
        invalid = [p for p in items if p not in PLATFORMS]
        if invalid:
            raise SystemExit(f"Platform tidak dikenal: {', '.join(invalid)}. Pilihan: {', '.join(PLATFORMS)}")
        return tuple(dict.fromkeys(items))

    st = load_status(video)
    pending = [p for p in PLATFORMS if st["platforms"].get(p, {}).get("state") != "done"]
    pending_label = ", ".join(pending) if pending else "semua sudah done"

    mode_key = _prompt_choice(
        "Pilih platform tujuan:",
        [
            ("pending", f"Semua yang belum done ({pending_label})"),
            ("all", "Semua 4 platform (youtube, tiktok, instagram, facebook)"),
            ("custom", "Pilih manual (ketik dipisah koma, mis. youtube,tiktok)"),
        ],
        default_idx=1,
    )
    if mode_key == "all":
        return PLATFORMS
    if mode_key == "pending":
        return tuple(pending) if pending else PLATFORMS

    while True:
        raw = input("Ketik platform (youtube,tiktok,instagram,facebook): ").strip().lower()
        items = [p.strip() for p in raw.split(",") if p.strip()]
        if items and all(p in PLATFORMS for p in items):
            return tuple(dict.fromkeys(items))
        console.print("[yellow]Input tidak valid. Contoh: youtube,instagram[/yellow]")


def _parse_datetime(raw: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(raw.strip(), fmt)
        except ValueError:
            continue
    raise ValueError("Format tanggal/jam harus YYYY-MM-DD HH:MM (contoh: 2026-12-21 19:00).")


def _select_mode(raw_mode: str | None, raw_at: str | None) -> tuple[str, datetime | None]:
    valid_modes = ("schedule", "publish", "draft")
    if raw_mode:
        mode = raw_mode.strip().lower()
        if mode not in valid_modes:
            raise SystemExit(f"Mode tidak valid: {mode}. Pilihan: schedule, publish, draft.")
    else:
        mode = _prompt_choice(
            "Pilih mode publikasi:",
            [
                ("schedule", "Schedule (jadwalkan tanggal & jam)"),
                ("publish", "Publish Now (langsung tayang)"),
                ("draft", "Draft (simpan sebagai draf dulu)"),
            ],
            default_idx=1,
        )

    scheduled_at: datetime | None = None
    if mode == "schedule":
        if raw_at:
            scheduled_at = _parse_datetime(raw_at)
        else:
            while True:
                val = input("Masukkan tanggal & jam schedule (YYYY-MM-DD HH:MM, WIB): ").strip()
                try:
                    scheduled_at = _parse_datetime(val)
                    break
                except ValueError as exc:
                    console.print(f"[yellow]{exc}[/yellow]")
    return mode, scheduled_at


def _print_metadata_preview(
    account: AccountConfig,
    video: Path,
    metadata: dict[str, Any],
    platforms: tuple[str, ...],
    mode: str,
    scheduled_at: datetime | None,
    dry_run: bool,
    warnings: list[str],
) -> None:
    schedule_text = scheduled_at.strftime("%Y-%m-%d %H:%M WIB") if scheduled_at else "-"
    src_file = metadata.get("source_file", "-")
    header = (
        f"[bold]Akun:[/bold] {account.display_name} ({account.key})\n"
        f"[bold]Video:[/bold] {video.name}\n"
        f"[bold]Sumber Teks:[/bold] {src_file}\n"
        f"[bold]Platform:[/bold] {', '.join(platforms)}\n"
        f"[bold]Mode:[/bold] {mode.upper()}"
        + (f" ({schedule_text})" if mode == "schedule" else "")
        + ("  [bold magenta][DRY-RUN][/bold magenta]" if dry_run else "")
    )
    console.print(Panel(header, title="Preview Rencana Upload", border_style="cyan"))

    table = Table(show_header=True, header_style="bold", show_lines=True)
    table.add_column("Platform", style="cyan", width=12)
    table.add_column("Konten Metadata", overflow="fold")
    table.add_column("Cek", width=20)

    plats = metadata.get("platforms", {})
    for plat in platforms:
        item = plats.get(plat, {})
        if plat == "youtube":
            title = str(item.get("title", ""))
            content = f"[bold]Title:[/bold] {title}\n[dim]Description: \"\" (kosong)[/dim]"
            check = f"{yt_char_len(title)}/100 UTF-16"
        else:
            caption = str(item.get("caption", ""))
            n_tags = count_hashtags(caption)
            content = caption
            check = f"{n_tags} hashtag"
        table.add_row(plat, content, check)

    console.print(table)
    pinned = str(metadata.get("pinned_comment", "")).strip()
    if pinned:
        console.print(Panel(pinned, title="Pinned Comment (siap salin)", border_style="dim"))
    for w in warnings:
        console.print(f"[yellow]⚠ {w}[/yellow]")


def _cmd_import_profile(cfg: AppConfig, args: argparse.Namespace) -> int:
    accounts = [cfg.accounts[args.account]] if args.account else list(cfg.accounts.values())
    for acc in accounts:
        console.print(
            f"[cyan]Menyalin profil Chrome '{acc.source_chrome_profile}' → "
            f"{acc.chrome_profile_dir / 'Default'}...[/cyan]"
        )
        dest = import_chrome_profile(acc, overwrite=args.overwrite)
        console.print(f"[green]Selesai:[/green] {dest}")
    console.print(
        "\n[yellow]Catatan:[/yellow] Kalau ada platform yang tetap minta verifikasi ulang (device-bound cookie), "
        "cukup jalankan `auto-upload login --account <akun>` untuk melengkapi login sekali saja."
    )
    return 0


def _cmd_login(cfg: AppConfig, args: argparse.Namespace) -> int:
    account = _select_account(cfg, args.account)
    channel = str(cfg.defaults.get("browser_channel", "chrome"))
    run_login_session(account, browser_channel=channel)
    return 0


def _cmd_status(cfg: AppConfig, args: argparse.Namespace) -> int:
    accounts = [cfg.accounts[args.account]] if args.account else list(cfg.accounts.values())
    for acc in accounts:
        table = Table(title=f"Antrean: {acc.display_name} ({acc.queue_dir})", show_lines=True)
        table.add_column("Video", style="bold")
        table.add_column("Sumber Teks", justify="center")
        table.add_column("Ukuran", justify="right")
        for p in PLATFORMS:
            table.add_column(p.capitalize(), justify="center")

        videos = list_queue_videos(acc.queue_dir)
        if not videos:
            console.print(f"[dim]{acc.display_name}: antrean kosong ({acc.queue_dir})[/dim]")
            continue

        for v in videos:
            st = load_status(v)
            src = metadata_source_label(v)
            src_disp = f"[green]{src}[/green]" if src != "BELUM" else f"[red]{src}[/red]"
            size_mb = f"{v.stat().st_size / (1024 * 1024):.1f} MB"
            row = [v.name, src_disp, size_mb]
            for p in PLATFORMS:
                state = st["platforms"].get(p, {}).get("state", "pending")
                color = {"done": "green", "failed": "red", "pending": "dim"}.get(state, "yellow")
                row.append(f"[{color}]{state}[/{color}]")
            table.add_row(*row)
        console.print(table)
    return 0


def _cmd_transcribe(cfg: AppConfig, args: argparse.Namespace) -> int:
    account = _select_account(cfg, args.account)
    if args.video:
        targets = [_select_video(account, args.video)]
    else:
        targets = list_queue_videos(account.queue_dir)
        if not targets:
            console.print(f"[dim]Tidak ada video di {account.queue_dir}[/dim]")
            return 0

    whisper_python = str(cfg.defaults.get("whisper_python", "~/.editorial-raea/venv/bin/python"))
    model = args.model or str(cfg.defaults.get("whisper_model", "small"))
    lang = args.language or str(cfg.defaults.get("whisper_language", "id"))

    for v in targets:
        console.print(f"[cyan]Transkripsi CUDA ({model}, lang={lang}):[/cyan] {v.name}")
        out = transcribe_video_cuda(
            v,
            whisper_python=whisper_python,
            model_name=model,
            language=lang,
            overwrite=args.overwrite,
        )
        console.print(f"[green]Tersimpan:[/green] {out}")
    return 0


def _cmd_validate(cfg: AppConfig, args: argparse.Namespace) -> int:
    account = _select_account(cfg, args.account)
    video = _select_video(account, args.video)
    data, res = load_metadata(video, cfg.defaults)
    for w in res.warnings:
        console.print(f"[yellow]⚠ {w}[/yellow]")
    if not res.ok:
        for e in res.errors:
            console.print(f"[red]✖ {e}[/red]")
        return 1
    _print_metadata_preview(account, video, data, PLATFORMS, "draft", None, True, [])
    console.print("[green]Metadata valid.[/green]")
    return 0


def _parse_range(raw: str, default: tuple[int, int]) -> tuple[int, int]:
    if not raw:
        return default
    if "-" in raw:
        a, b = raw.split("-", 1)
        lo, hi = int(a.strip()), int(b.strip())
    else:
        lo = hi = int(raw.strip())
    if lo < 0 or hi < lo:
        raise ValueError(f"Rentang jeda tidak valid: {raw}")
    return lo, hi


def _sleep_cooldown(seconds: int, label: str) -> None:
    if seconds <= 0:
        return
    console.print(f"[dim]Cooldown {label}: menunggu {seconds} detik agar ritme upload natural...[/dim]")
    time.sleep(seconds)


def _cmd_batch(cfg: AppConfig, args: argparse.Namespace) -> int:
    account = _select_account(cfg, args.account)
    videos = list_queue_videos(account.queue_dir)
    if not videos:
        console.print(f"[dim]Antrean kosong: {account.queue_dir}[/dim]")
        return 0

    default_date = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    if args.date:
        date_str = args.date.strip()
    else:
        raw_date = input(f"Tanggal schedule (YYYY-MM-DD) [default {default_date}]: ").strip()
        date_str = raw_date or default_date

    default_slots = "07:30,12:30,19:30"
    if args.slots:
        slots_raw = args.slots
    else:
        raw_slots = input(f"Slot jam WIB dipisah koma [default {default_slots}]: ").strip()
        slots_raw = raw_slots or default_slots
    slots = [s.strip() for s in slots_raw.split(",") if s.strip()]
    if len(slots) < len(videos):
        raise SystemExit(
            f"Jumlah slot jam ({len(slots)}) lebih sedikit dari jumlah video ({len(videos)}). "
            "Tambahkan slot jam atau pindahkan sebagian video keluar dari queue/."
        )

    if args.platforms:
        if args.platforms.strip().lower() == "all":
            selected_platforms = PLATFORMS
        else:
            items = [p.strip().lower() for p in args.platforms.split(",") if p.strip()]
            invalid = [p for p in items if p not in PLATFORMS]
            if invalid:
                raise SystemExit(f"Platform tidak dikenal: {', '.join(invalid)}.")
            selected_platforms = tuple(dict.fromkeys(items))
    else:
        selected_platforms = PLATFORMS

    plat_lo, plat_hi = _parse_range(args.delay_platform, (12, 25))
    vid_lo, vid_hi = _parse_range(args.delay_video, (90, 150))

    plan: list[tuple[Path, dict[str, Any], datetime, list[str]]] = []
    errors_found = False
    for idx, vid in enumerate(videos):
        metadata, res = load_metadata(vid, cfg.defaults)
        if not res.ok:
            console.print(f"[red]✖ {vid.name}:[/red] {'; '.join(res.errors)}")
            errors_found = True
            continue
        dt = _parse_datetime(f"{date_str} {slots[idx]}")
        st = load_status(vid)
        todo = [p for p in selected_platforms if st["platforms"].get(p, {}).get("state") != "done"]
        plan.append((vid, metadata, dt, todo))

    if errors_found or not plan:
        return 1

    table = Table(
        title=f"Rencana Batch Schedule: {account.display_name} ({len(plan)} klip)",
        show_lines=True,
    )
    table.add_column("#", justify="right", width=3)
    table.add_column("Video", style="bold")
    table.add_column("Jadwal (WIB)", style="cyan")
    table.add_column("YT Title", justify="center")
    table.add_column("Platform Todo")
    for idx, (vid, meta, dt, todo) in enumerate(plan, start=1):
        yt_title = str(meta["platforms"]["youtube"]["title"])
        table.add_row(
            str(idx),
            vid.name,
            dt.strftime("%Y-%m-%d %H:%M"),
            f"{yt_char_len(yt_title)}/100",
            ", ".join(todo) if todo else "[green]semua done[/green]",
        )
    console.print(table)
    console.print(
        f"[dim]Jeda natural: antar platform {plat_lo}–{plat_hi} dtk | "
        f"antar klip {vid_lo}–{vid_hi} dtk | "
        f"dry_run={args.dry_run}[/dim]"
    )

    if not args.yes:
        ans = input("\nMulai batch schedule semua klip di atas? [y/N]: ").strip().lower()
        if ans not in ("y", "ya", "yes"):
            console.print("[yellow]Dibatalkan oleh user.[/yellow]")
            return 0

    channel = str(cfg.defaults.get("browser_channel", "chrome"))
    overall_ok = True
    with open_account_browser(account, browser_channel=channel, headless=False) as ctx:
        for v_idx, (vid, meta, dt, todo) in enumerate(plan):
            if not todo:
                console.print(f"\n[green]Lewati {vid.name} (semua platform sudah done).[/green]")
                continue
            console.print(
                f"\n[bold cyan]######## [{v_idx + 1}/{len(plan)}] {vid.name} → "
                f"{dt.strftime('%Y-%m-%d %H:%M WIB')} ########[/bold cyan]"
            )
            req = UploadRequest(
                account=account,
                video_path=vid,
                metadata=meta,
                mode="schedule",
                scheduled_at=dt,
                dry_run=args.dry_run,
                logs_dir=cfg.logs_dir,
            )
            for p_idx, plat in enumerate(todo):
                page = ctx.pages[0] if (v_idx == 0 and p_idx == 0 and ctx.pages) else ctx.new_page()
                uploader = UPLOADERS[plat]
                console.print(f"\n[bold magenta]=== [{p_idx + 1}/{len(todo)}] {plat.upper()} ===[/bold magenta]")
                try:
                    res = uploader.upload(page, req)
                    state = "done" if res.success else "failed"
                    overall_ok = overall_ok and res.success
                    if not args.dry_run:
                        mark_platform_result(
                            vid,
                            plat,
                            state,
                            mode="schedule",
                            scheduled_at=dt.isoformat(timespec="minutes"),
                            detail=res.detail,
                            screenshot=res.screenshot,
                        )
                    color = "green" if res.success else "red"
                    console.print(f"[{color}]{plat.upper()} -> {state.upper()}: {res.detail}[/{color}]")
                except Exception as exc:
                    overall_ok = False
                    shot = save_screenshot(page, cfg.logs_dir, account.key, plat, "exception")
                    msg = f"{type(exc).__name__}: {exc}"
                    if not args.dry_run:
                        mark_platform_result(
                            vid,
                            plat,
                            "failed",
                            mode="schedule",
                            scheduled_at=dt.isoformat(timespec="minutes"),
                            detail=msg,
                            screenshot=str(shot),
                        )
                    console.print(f"[red]{plat.upper()} -> ERROR: {msg} (screenshot: {shot})[/red]")

                # Tutup tab ekstra setelah selesai agar RAM Chrome tetap ringan
                try:
                    if page != ctx.pages[0]:
                        page.close()
                except Exception:
                    pass

                if p_idx < len(todo) - 1:
                    _sleep_cooldown(random.randint(plat_lo, plat_hi), "antar platform")

            if not args.dry_run and cfg.defaults.get("archive_after_all_done", True):
                archived = archive_if_complete(vid, account.uploaded_dir, required_platforms=PLATFORMS)
                if archived is not None:
                    console.print(f"[bold green]✓ {vid.name} selesai & diarsipkan ke:[/bold green] [dim]{archived}[/dim]")
                else:
                    console.print(f"[yellow]⚠ {vid.name} belum semua done — tetap di queue/ untuk retry.[/yellow]")

            if v_idx < len(plan) - 1:
                _sleep_cooldown(random.randint(vid_lo, vid_hi), "antar klip")

    return 0 if overall_ok else 1


def _cmd_run(cfg: AppConfig, args: argparse.Namespace) -> int:
    account = _select_account(cfg, args.account)
    video = _select_video(account, args.video)
    metadata, validation = load_metadata(video, cfg.defaults)
    if not validation.ok:
        console.print("[bold red]Metadata belum siap / tidak valid:[/bold red]")
        for err in validation.errors:
            console.print(f"  • {err}")
        return 1

    platforms = _select_platforms(video, args.platforms)
    mode, scheduled_at = _select_mode(args.mode, args.at)

    _print_metadata_preview(
        account, video, metadata, platforms, mode, scheduled_at, args.dry_run, validation.warnings
    )

    if not args.yes:
        ans = input("\nLanjut upload ke browser sesuai preview di atas? [y/N]: ").strip().lower()
        if ans not in ("y", "ya", "yes"):
            console.print("[yellow]Dibatalkan oleh user.[/yellow]")
            return 0

    channel = str(cfg.defaults.get("browser_channel", "chrome"))
    req = UploadRequest(
        account=account,
        video_path=video,
        metadata=metadata,
        mode=mode,
        scheduled_at=scheduled_at,
        dry_run=args.dry_run,
        logs_dir=cfg.logs_dir,
    )

    results: dict[str, tuple[bool, str]] = {}
    with open_account_browser(account, browser_channel=channel, headless=False) as ctx:
        for idx, plat in enumerate(platforms):
            page = ctx.pages[0] if idx == 0 and ctx.pages else ctx.new_page()
            uploader = UPLOADERS[plat]
            console.print(f"\n[bold magenta]=== [{idx + 1}/{len(platforms)}] {plat.upper()} ===[/bold magenta]")
            try:
                res = uploader.upload(page, req)
                results[plat] = (res.success, res.detail)
                state = "done" if res.success else "failed"
                if not args.dry_run:
                    mark_platform_result(
                        video,
                        plat,
                        state,
                        mode=mode,
                        scheduled_at=scheduled_at.isoformat(timespec="minutes") if scheduled_at else None,
                        detail=res.detail,
                        screenshot=res.screenshot,
                    )
                color = "green" if res.success else "red"
                console.print(f"[{color}]{plat.upper()} -> {state.upper()}: {res.detail}[/{color}]")
            except Exception as exc:
                shot = save_screenshot(page, cfg.logs_dir, account.key, plat, "exception")
                msg = f"{type(exc).__name__}: {exc}"
                results[plat] = (False, msg)
                if not args.dry_run:
                    mark_platform_result(
                        video,
                        plat,
                        "failed",
                        mode=mode,
                        scheduled_at=scheduled_at.isoformat(timespec="minutes") if scheduled_at else None,
                        detail=msg,
                        screenshot=str(shot),
                    )
                console.print(f"[red]{plat.upper()} -> ERROR: {msg} (screenshot: {shot})[/red]")

    if not args.dry_run and cfg.defaults.get("archive_after_all_done", True):
        archived = archive_if_complete(video, account.uploaded_dir, required_platforms=PLATFORMS)
        if archived is not None:
            console.print(f"\n[bold green]Semua 4 platform selesai![/bold green] File diarsipkan ke: [dim]{archived}[/dim]")
        else:
            console.print("\n[yellow]Sebagian platform belum done — file tetap di queue/ agar bisa retry yang gagal saja.[/yellow]")

    return 0 if all(ok for ok, _ in results.values()) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="auto-upload",
        description="Hybrid Python + Playwright Auto-Uploader (YT Shorts, TikTok, IG Reels MBS, FB Reels)",
    )
    sub = parser.add_subparsers(dest="command")

    p_imp = sub.add_parser(
        "import-profile",
        help="Salin profil Chrome yang sudah login ke folder profil bot terpisah (tutup Chrome dulu)",
    )
    p_imp.add_argument("--account", help="detik-live atau ruang-dengar (kosong = keduanya)")
    p_imp.add_argument("--overwrite", action="store_true", help="Timpa profil bot yang sudah ada")

    p_login = sub.add_parser("login", help="Buka Chrome profil bot untuk login awal (1x per akun)")
    p_login.add_argument("--account", help="detik-live atau ruang-dengar")

    p_status = sub.add_parser("status", help="Lihat isi queue dan status upload per platform")
    p_status.add_argument("--account", help="Filter akun tertentu")

    p_tx = sub.add_parser("transcribe", help="Transkrip video di queue pakai faster-whisper GPU CUDA")
    p_tx.add_argument("--account", help="detik-live atau ruang-dengar")
    p_tx.add_argument("--video", help="Nama file video tertentu")
    p_tx.add_argument("--model", help="Nama model faster-whisper (default: small)")
    p_tx.add_argument("--language", help="Kode bahasa (default: id)")
    p_tx.add_argument("--overwrite", action="store_true", help="Tulis ulang file .transcript.json")

    p_val = sub.add_parser("validate", help="Cek validitas file _post.txt atau .meta.json")
    p_val.add_argument("--account", help="detik-live atau ruang-dengar")
    p_val.add_argument("--video", help="Nama file video tertentu")

    p_run = sub.add_parser("run", help="Jalankan upload interaktif ke 4 platform")
    p_run.add_argument("--account", help="detik-live atau ruang-dengar")
    p_run.add_argument("--video", help="Nama file video di queue/<akun>/")
    p_run.add_argument("--platforms", help="all atau daftar dipisah koma (youtube,tiktok,instagram,facebook)")
    p_run.add_argument("--mode", choices=["schedule", "publish", "draft"], help="Mode publikasi")
    p_run.add_argument("--at", help='Waktu schedule "YYYY-MM-DD HH:MM" (WIB)')
    p_run.add_argument("--dry-run", action="store_true", help="Isi form saja tanpa klik submit akhir")
    p_run.add_argument("--yes", action="store_true", help="Lewati konfirmasi [y/N] setelah preview")

    p_batch = sub.add_parser("batch", help="Schedule semua video di queue sekaligus dengan jeda cooldown natural")
    p_batch.add_argument("--account", help="detik-live atau ruang-dengar")
    p_batch.add_argument("--date", help='Tanggal schedule "YYYY-MM-DD" (default: besok)')
    p_batch.add_argument("--slots", help='Daftar jam WIB dipisah koma, mis. "07:30,12:30,19:30"')
    p_batch.add_argument("--platforms", help="all atau daftar dipisah koma (default: all)")
    p_batch.add_argument("--delay-platform", default="12-25", help="Jeda acak antar platform dalam detik (default: 12-25)")
    p_batch.add_argument("--delay-video", default="90-150", help="Jeda acak antar klip dalam detik (default: 90-150)")
    p_batch.add_argument("--dry-run", action="store_true", help="Preview/isi form saja tanpa klik submit akhir")
    p_batch.add_argument("--yes", action="store_true", help="Lewati konfirmasi [y/N] setelah preview")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        # Default interaktif = `run`
        args = parser.parse_args(["run"])

    cfg = load_config()
    dispatch = {
        "import-profile": _cmd_import_profile,
        "login": _cmd_login,
        "status": _cmd_status,
        "transcribe": _cmd_transcribe,
        "validate": _cmd_validate,
        "run": _cmd_run,
        "batch": _cmd_batch,
    }
    return dispatch[args.command](cfg, args)


if __name__ == "__main__":
    sys.exit(main())
