"""Persistent Google Chrome profile launcher for Playwright."""

from __future__ import annotations

import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from playwright.sync_api import BrowserContext, sync_playwright
from rich.console import Console

from uploader.config import AccountConfig

console = Console()

SKIP_PROFILE_NAMES = {
    "Cache",
    "Code Cache",
    "GPUCache",
    "DawnCache",
    "DawnGraphiteCache",
    "DawnWebGPUCache",
    "ShaderCache",
    "GrShaderCache",
    "Service Worker",
    "Crash Reports",
    "SingletonLock",
    "SingletonSocket",
    "SingletonCookie",
}


def _is_chrome_running() -> bool:
    res = subprocess.run(
        ["pgrep", "-f", "/opt/google/chrome/chrome"],
        capture_output=True,
        text=True,
    )
    return res.returncode == 0 and bool(res.stdout.strip())


def import_chrome_profile(
    account: AccountConfig,
    *,
    source_root: Path | None = None,
    overwrite: bool = False,
) -> Path:
    """Copy the user's own Chrome profile subfolder into the bot's isolated user-data-dir."""
    if not account.source_chrome_profile:
        raise ValueError(
            f"source_chrome_profile belum diatur untuk '{account.key}' di config/accounts.yaml."
        )
    if _is_chrome_running():
        raise RuntimeError(
            "Google Chrome masih berjalan. Tutup semua jendela Chrome dulu sebelum menyalin profil agar database tidak rusak."
        )

    chrome_root = source_root or Path("~/.config/google-chrome").expanduser()
    src_profile = chrome_root / account.source_chrome_profile
    if not src_profile.exists():
        raise FileNotFoundError(f"Folder profil Chrome tidak ditemukan: {src_profile}")

    target_root = account.chrome_profile_dir
    target_default = target_root / "Default"
    if target_default.exists() and not overwrite:
        raise FileExistsError(
            f"Profil bot sudah ada di {target_default}. Pakai --overwrite jika ingin menyalin ulang."
        )

    if target_default.exists() and overwrite:
        shutil.rmtree(target_default)
    target_root.mkdir(parents=True, exist_ok=True)

    def _ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in SKIP_PROFILE_NAMES}

    shutil.copytree(src_profile, target_default, ignore=_ignore, symlinks=True)

    local_state = chrome_root / "Local State"
    if local_state.exists():
        shutil.copy2(local_state, target_root / "Local State")

    # Bersihkan lock file jika terbawa
    for lock_name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        lp = target_root / lock_name
        if lp.exists() or lp.is_symlink():
            lp.unlink()

    return target_default


@contextmanager
def open_account_browser(
    account: AccountConfig,
    *,
    browser_channel: str = "chrome",
    headless: bool = False,
) -> Iterator[BrowserContext]:
    """Launch a persistent Chrome context dedicated to this account profile."""
    account.chrome_profile_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        context = pw.chromium.launch_persistent_context(
            user_data_dir=str(account.chrome_profile_dir),
            channel=browser_channel,
            headless=headless,
            no_viewport=True,
            ignore_default_args=[
                "--enable-automation",
                "--password-store=basic",
                "--use-mock-keychain",
            ],
            args=[
                "--profile-directory=Default",
                "--start-maximized",
                "--no-first-run",
                "--no-default-browser-check",
            ],
        )
        try:
            yield context
        finally:
            try:
                context.close()
            except Exception:
                pass


def run_login_session(account: AccountConfig, *, browser_channel: str = "chrome") -> None:
    """Open Chrome profile with all 4 platform tabs so the user can log in once."""
    urls = [
        ("YouTube Studio", account.urls.get("youtube_studio", "https://studio.youtube.com/")),
        ("TikTok Studio", account.urls.get("tiktok_studio", "https://www.tiktok.com/tiktokstudio/upload")),
        (
            "Meta Business Suite (IG & FB)",
            account.urls.get("instagram_mbs", "https://business.facebook.com/latest/reels_composer"),
        ),
    ]
    fb_url = account.urls.get("facebook_reels", "")
    if fb_url and fb_url != urls[-1][1]:
        urls.append(("Facebook Reels", fb_url))

    console.print(
        f"\n[bold cyan]Membuka Chrome profil bot untuk akun:[/bold cyan] [bold]{account.display_name}[/bold]\n"
        f"Folder profil: [dim]{account.chrome_profile_dir}[/dim]\n"
        "Silakan login manual ke semua platform di tab yang terbuka.\n"
        "[yellow]Jangan tutup jendela browser dulu[/yellow] — kalau semua sudah login, kembali ke terminal dan tekan Enter."
    )

    with open_account_browser(account, browser_channel=browser_channel, headless=False) as ctx:
        for idx, (label, url) in enumerate(urls):
            page = ctx.pages[0] if idx == 0 and ctx.pages else ctx.new_page()
            console.print(f"  • Membuka {label}: [dim]{url}[/dim]")
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
            except Exception as exc:
                console.print(f"    [yellow]Gagal memuat cepat ({exc}) — kamu tetap bisa buka manual di tab.[/yellow]")
        try:
            input("\nTekan Enter setelah selesai login di semua tab untuk menyimpan sesi & menutup Chrome bot... ")
        except EOFError:
            pass
    console.print(f"[green]Sesi Chrome bot untuk {account.display_name} tersimpan.[/green]")
