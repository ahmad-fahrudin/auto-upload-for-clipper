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
from uploader.status import archive_if_complete, archive_video, load_status, mark_platform_result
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


_PLATFORM_ALIASES = {
    "yt": "youtube",
    "youtube": "youtube",
    "tt": "tiktok",
    "tiktok": "tiktok",
    "ig": "instagram",
    "instagram": "instagram",
    "fb": "facebook",
    "facebook": "facebook",
}


def _parse_platform_list(raw: str) -> tuple[str, ...]:
    cleaned = raw.strip().lower()
    if cleaned == "all":
        return PLATFORMS
    items = [p.strip().lower() for p in cleaned.split(",") if p.strip()]
    resolved: list[str] = []
    invalid: list[str] = []
    for item in items:
        mapped = _PLATFORM_ALIASES.get(item)
        if mapped is None:
            invalid.append(item)
        elif mapped not in resolved:
            resolved.append(mapped)
    if invalid:
        raise ValueError(
            f"Platform tidak dikenal: {', '.join(invalid)}. "
            "Pilihan: youtube (yt), tiktok (tt), instagram (ig), facebook (fb), atau all."
        )
    if not resolved:
        raise ValueError("Pilih minimal 1 platform.")
    return tuple(resolved)


def _select_platforms(video: Path, raw_platforms: str | None) -> tuple[str, ...]:
    if raw_platforms:
        try:
            return _parse_platform_list(raw_platforms)
        except ValueError as exc:
            raise SystemExit(str(exc))

    st = load_status(video)
    pending = [p for p in PLATFORMS if st["platforms"].get(p, {}).get("state") != "done"]
    pending_label = ", ".join(pending) if pending else "semua sudah done"

    mode_key = _prompt_choice(
        "Pilih platform untuk video ini (bisa 1 atau beberapa):",
        [
            ("custom", "Pilih manual (contoh: ig,tt atau youtube,instagram)"),
            ("pending", f"Semua yang belum done ({pending_label})"),
            ("all", "Semua 4 platform (youtube, tiktok, instagram, facebook)"),
        ],
        default_idx=1,
    )
    if mode_key == "all":
        return PLATFORMS
    if mode_key == "pending":
        return tuple(pending) if pending else PLATFORMS

    while True:
        raw = input("Ketik platform dipisah koma (contoh: yt,tt,ig,fb atau ig,tt): ").strip()
        try:
            return _parse_platform_list(raw)
        except ValueError as exc:
            console.print(f"[yellow]{exc}[/yellow]")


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
    console.print(
        "[bold red]Mode batch (banyak video sekaligus) dinonaktifkan.[/bold red]\n"
        "Gunakan [bold]auto-upload run[/bold] untuk menyiapkan [bold]1 video[/bold] per perintah terminal (bisa 1 atau beberapa platform, mis. [bold]--platforms ig,tt[/bold]).\n"
        "Bot akan menunggu upload selesai dan berhenti sebelum klik submit akhir agar kamu yang klik sendiri di Chrome."
    )
    return 1


def _wait_until_browser_closed(ctx: Any) -> None:
    """Keep Chrome open until the user closes all tabs/windows themselves."""
    try:
        while True:
            try:
                open_pages = [p for p in ctx.pages if not p.is_closed()]
                if not open_pages:
                    return
            except Exception:
                return
            time.sleep(1.0)
    except KeyboardInterrupt:
        console.print("\n[yellow]Terminal dihentikan (Ctrl+C).[/yellow]")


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
        ans = input("\nLanjut buka semua tab & isi form (bot TIDAK klik submit akhir)? [y/N]: ").strip().lower()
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

    results: dict[str, tuple[str, str, str | None]] = {}
    with open_account_browser(account, browser_channel=channel, headless=False) as ctx:
        # Jika Instagram termasuk dalam beberapa platform, mulai upload & caption IG duluan
        # agar proses upload IG jalan paralel saat YT/TT/FB dibuka & diisi.
        defer_ig = "instagram" in platforms and len(platforms) > 1
        ig_page = None
        ig_uploader = UPLOADERS["instagram"]

        if defer_ig:
            ig_page = ctx.pages[0] if ctx.pages else ctx.new_page()
            console.print(f"\n[bold magenta]=== [1/{len(platforms)}] INSTAGRAM (mulai upload & caption duluan) ===[/bold magenta]")
            try:
                early = ig_uploader.start_upload_and_caption(ig_page, req)  # type: ignore[attr-defined]
                if early is not None:
                    st_name = early.state or ("ready" if early.success else "failed")
                    results["instagram"] = (st_name, early.detail, early.screenshot)
                    ig_page = None
            except Exception as exc:
                shot = save_screenshot(ig_page, cfg.logs_dir, account.key, "instagram", "exception")
                msg = f"{type(exc).__name__}: {exc}"
                results["instagram"] = ("failed", msg, str(shot))
                console.print(f"[red]INSTAGRAM -> ERROR: {msg} (screenshot: {shot})[/red]")
                ig_page = None

        run_order = [p for p in platforms if not (defer_ig and p == "instagram")]
        base_idx = 2 if defer_ig else 1
        for offset, plat in enumerate(run_order):
            step_num = base_idx + offset
            use_first = (not defer_ig and offset == 0 and bool(ctx.pages))
            page = ctx.pages[0] if use_first else ctx.new_page()
            uploader = UPLOADERS[plat]
            console.print(f"\n[bold magenta]=== [{step_num}/{len(platforms)}] {plat.upper()} ===[/bold magenta]")
            try:
                res = uploader.upload(page, req)
                state = res.state or ("ready" if res.success else "failed")
                results[plat] = (state, res.detail, res.screenshot)
            except Exception as exc:
                shot = save_screenshot(page, cfg.logs_dir, account.key, plat, "exception")
                msg = f"{type(exc).__name__}: {exc}"
                results[plat] = ("failed", msg, str(shot))
                console.print(f"[red]{plat.upper()} -> ERROR: {msg} (screenshot: {shot})[/red]")

        if ig_page is not None:
            console.print("\n[bold magenta]=== [FINAL] INSTAGRAM (lanjut Share / Schedule) ===[/bold magenta]")
            try:
                ig_page.bring_to_front()
                res = ig_uploader.finish_to_share_and_schedule(ig_page, req)  # type: ignore[attr-defined]
                state = res.state or ("ready" if res.success else "failed")
                results["instagram"] = (state, res.detail, res.screenshot)
            except Exception as exc:
                shot = save_screenshot(ig_page, cfg.logs_dir, account.key, "instagram", "exception")
                msg = f"{type(exc).__name__}: {exc}"
                results["instagram"] = ("failed", msg, str(shot))
                console.print(f"[red]INSTAGRAM -> ERROR: {msg} (screenshot: {shot})[/red]")

        # Ringkasan semua tab yang sudah disiapkan
        summary_table = Table(title=f"Ringkasan Tab Siap: {video.name}", show_lines=True)
        summary_table.add_column("Platform", style="cyan", width=12)
        summary_table.add_column("Status", width=10)
        summary_table.add_column("Catatan")
        for plat in platforms:
            state, detail, _ = results.get(plat, ("pending", "-", None))
            color = {"ready": "green", "done": "green", "pending": "yellow", "failed": "red"}.get(state, "yellow")
            summary_table.add_row(plat, f"[{color}]{state.upper()}[/{color}]", detail)
        console.print()
        console.print(summary_table)

        pinned = str(metadata.get("pinned_comment", "")).strip()
        if pinned:
            console.print(Panel(pinned, title="Pinned Comment (siap salin)", border_style="dim"))

        console.print(
            Panel(
                "Tugas bot selesai! Semua tab yang dipilih sudah dibuka dan diisi.\n"
                "Bot [bold]TIDAK menunggu upload[/bold] dan [bold]TIDAK menutup Chrome[/bold].\n"
                "Silakan cek progres upload & klik tombol akhir sendiri di tiap tab, lalu [bold]tutup jendela Chrome[/bold] jika sudah selesai semua.",
                title="Chrome Dibiarkan Terbuka",
                border_style="green",
            )
        )
        _wait_until_browser_closed(ctx)

    # Catat error nyata saja ke status.json; lalu konfirmasi selesai & pindahkan dari queue/ ke uploaded/
    if not args.dry_run:
        sched_iso = scheduled_at.isoformat(timespec="minutes") if scheduled_at else None
        for plat, (state, detail, shot) in results.items():
            if state == "failed":
                mark_platform_result(
                    video,
                    plat,
                    "failed",
                    mode=mode,
                    scheduled_at=sched_iso,
                    detail=detail,
                    screenshot=shot,
                )

        if sys.stdin.isatty():
            plat_label = ", ".join(platforms)
            action = _prompt_choice(
                f"Selesai upload {video.name}?",
                [
                    ("finish_move", f"Selesai semua & pindahkan ke uploaded/ (tandai {plat_label} done)"),
                    ("mark_only", f"Tandai {plat_label} done saja (tetap di queue/ jika belum 4/4)"),
                    ("keep", "Belum selesai — biarkan tetap di queue/"),
                ],
                default_idx=1,
            )
            if action in ("finish_move", "mark_only"):
                for plat in platforms:
                    _, detail, shot = results.get(plat, ("ready", "", None))
                    mark_platform_result(
                        video,
                        plat,
                        "done",
                        mode=mode,
                        scheduled_at=sched_iso,
                        detail=detail,
                        screenshot=shot,
                    )

            if action == "finish_move":
                archived = archive_video(video, account.uploaded_dir)
                console.print(
                    f"\n[bold green]Selesai![/bold green] File dipindahkan dari queue/ ke: [dim]{archived}[/dim]"
                )
            elif action == "mark_only":
                if cfg.defaults.get("archive_after_all_done", True):
                    archived = archive_if_complete(video, account.uploaded_dir, required_platforms=PLATFORMS)
                    if archived is not None:
                        console.print(
                            f"\n[bold green]Semua 4 platform selesai![/bold green] File diarsipkan ke: [dim]{archived}[/dim]"
                        )
                    else:
                        console.print(
                            "\n[yellow]Sebagian platform belum done — file tetap di queue/ agar bisa dilanjut nanti.[/yellow]"
                        )
            else:
                console.print("\n[yellow]File tetap di queue/ agar bisa dilanjut nanti.[/yellow]")
        elif cfg.defaults.get("archive_after_all_done", True):
            archived = archive_if_complete(video, account.uploaded_dir, required_platforms=PLATFORMS)
            if archived is not None:
                console.print(
                    f"\n[bold green]Semua 4 platform selesai![/bold green] File diarsipkan ke: [dim]{archived}[/dim]"
                )

    return 0 if all(state != "failed" for state, _, _ in results.values()) else 1


def _cmd_archive(cfg: AppConfig, args: argparse.Namespace) -> int:
    account = _select_account(cfg, args.account)
    if args.all:
        targets = list_queue_videos(account.queue_dir)
        if not targets:
            console.print(f"[dim]Folder antrean kosong: {account.queue_dir}[/dim]")
            return 0
    else:
        targets = [_select_video(account, args.video)]

    console.print(f"\n[bold cyan]Video yang akan dipindahkan dari queue/{account.key}/ ke uploaded/{account.key}/:[/bold cyan]")
    for v in targets:
        console.print(f"  • {v.name}")

    if not args.yes and sys.stdin.isatty():
        ans = input("\nLanjut tandai selesai & pindahkan ke uploaded/? [Y/n]: ").strip().lower()
        if ans not in ("", "y", "ya", "yes"):
            console.print("[yellow]Dibatalkan oleh user.[/yellow]")
            return 0

    for v in targets:
        st = load_status(v)
        for plat in PLATFORMS:
            if st["platforms"].get(plat, {}).get("state") != "done":
                mark_platform_result(v, plat, "done", mode="manual", detail="Archived via CLI")
        dest = archive_video(v, account.uploaded_dir)
        console.print(f"[green]Dipindahkan:[/green] {v.name} → [dim]{dest}[/dim]")
    return 0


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

    p_run = sub.add_parser("run", help="Siapkan 1 video ke 1 atau beberapa platform (bot berhenti sebelum klik submit akhir)")
    p_run.add_argument("--account", help="detik-live atau ruang-dengar")
    p_run.add_argument("--video", help="Nama file video di queue/<akun>/")
    p_run.add_argument("--platforms", help="all atau daftar dipisah koma (youtube/yt, tiktok/tt, instagram/ig, facebook/fb)")
    p_run.add_argument("--mode", choices=["schedule", "publish", "draft"], help="Mode publikasi")
    p_run.add_argument("--at", help='Waktu schedule "YYYY-MM-DD HH:MM" (WIB)')
    p_run.add_argument("--dry-run", action="store_true", help="Isi form saja tanpa menunggu klik manual / ubah status")
    p_run.add_argument("--yes", action="store_true", help="Lewati konfirmasi awal sebelum membuka Chrome (tidak pernah auto-submit)")

    p_arch = sub.add_parser(
        "archive",
        aliases=["done"],
        help="Tandai selesai & pindahkan video dari queue/<akun>/ ke uploaded/<akun>/<YYYY-MM-DD>/",
    )
    p_arch.add_argument("--account", help="detik-live atau ruang-dengar")
    p_arch.add_argument("--video", help="Nama file video di queue/<akun>/")
    p_arch.add_argument("--all", action="store_true", help="Pindahkan semua video di queue/<akun>/")
    p_arch.add_argument("--yes", action="store_true", help="Lewati konfirmasi sebelum memindahkan")

    p_batch = sub.add_parser("batch", help="Dinonaktifkan (wajib 1 video per perintah)")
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
        "archive": _cmd_archive,
        "done": _cmd_archive,
        "batch": _cmd_batch,
    }
    return dispatch[args.command](cfg, args)


if __name__ == "__main__":
    sys.exit(main())
