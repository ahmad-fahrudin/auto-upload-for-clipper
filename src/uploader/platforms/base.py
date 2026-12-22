"""Shared helpers for Playwright platform uploaders."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from playwright.sync_api import Locator, Page
from rich.console import Console

from uploader.config import AccountConfig

console = Console()

CHALLENGE_URL_PATTERNS = (
    "accounts.google.com/signin",
    "accounts.google.com/v3/signin",
    "accounts.google.com/challenge",
    "tiktok.com/login",
    "facebook.com/login",
    "facebook.com/checkpoint",
    "business.facebook.com/business/loginpage",
    "instagram.com/accounts/login",
    "two_step_verification",
)

CHALLENGE_TEXT_PATTERNS = re.compile(
    r"(captcha|verify you are human|verifikasi bahwa anda manusia|"
    r"security check|pemeriksaan keamanan|unusual activity|aktivitas tidak biasa|"
    r"enter the code|masukkan kode|two-factor|autentikasi dua faktor)",
    re.IGNORECASE,
)


@dataclass
class UploadRequest:
    account: AccountConfig
    video_path: Path
    metadata: dict[str, Any]
    mode: str  # "schedule" | "publish" | "draft"
    scheduled_at: datetime | None
    dry_run: bool
    logs_dir: Path


@dataclass
class UploadResult:
    success: bool
    detail: str = ""
    screenshot: str | None = None
    state: str | None = None  # "done" | "pending" | "failed" (None = infer from success)


def save_screenshot(
    page: Page,
    logs_dir: Path,
    account_key: str,
    platform: str,
    tag: str,
) -> Path:
    logs_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = logs_dir / f"{ts}_{account_key}_{platform}_{tag}.png"
    try:
        page.screenshot(path=str(path), full_page=False)
    except Exception as exc:
        console.print(f"[yellow]Gagal menyimpan screenshot: {exc}[/yellow]")
    return path


def pause_for_user(
    page: Page,
    req: UploadRequest,
    platform: str,
    reason: str,
    tag: str = "pause",
) -> Path:
    """Save screenshot and pause so the user can handle popups/CAPTCHA/UI changes manually."""
    shot = save_screenshot(page, req.logs_dir, req.account.key, platform, tag)
    console.print(
        f"\n[bold yellow]PAUSE [{platform.upper()}][/bold yellow]: {reason}\n"
        f"Screenshot disimpan: [dim]{shot}[/dim]\n"
        "Silakan selesaikan/cek langsung di jendela Chrome yang terbuka."
    )
    try:
        input("Tekan Enter di terminal kalau sudah beres dan siap lanjut... ")
    except EOFError:
        pass
    return shot


def check_login_or_challenge(page: Page, req: UploadRequest, platform: str) -> None:
    """Never bypass CAPTCHA/login gates — pause and let the user handle them directly."""
    url_lower = (page.url or "").lower()
    if any(pat in url_lower for pat in CHALLENGE_URL_PATTERNS):
        pause_for_user(
            page,
            req,
            platform,
            f"Terdeteksi halaman login / verifikasi keamanan ({page.url}).",
            tag="login_or_challenge",
        )
        return

    try:
        body_text = page.locator("body").inner_text(timeout=3000)[:3000]
    except Exception:
        body_text = ""

    if CHALLENGE_TEXT_PATTERNS.search(body_text):
        pause_for_user(
            page,
            req,
            platform,
            "Terdeteksi CAPTCHA / verifikasi keamanan di halaman.",
            tag="challenge",
        )


def first_visible(page: Page, selectors: Iterable[str], timeout_ms: int = 12000) -> Locator | None:
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    sel_list = list(selectors)
    while time.monotonic() < deadline:
        for sel in sel_list:
            loc = page.locator(sel).first
            try:
                if loc.is_visible(timeout=250):
                    return loc
            except Exception:
                continue
        page.wait_for_timeout(300)
    return None


def click_first_visible(page: Page, selectors: Iterable[str], timeout_ms: int = 10000) -> bool:
    loc = first_visible(page, selectors, timeout_ms=timeout_ms)
    if loc is None:
        return False
    loc.click()
    return True


def fill_contenteditable(loc: Locator, text: str) -> None:
    loc.click()
    loc.press("Control+a")
    loc.press("Backspace")
    if text:
        loc.page.keyboard.insert_text(text)


def fill_contenteditable_with_hashtags(
    loc: Locator,
    text: str,
    *,
    escape_after_tag: bool = False,
) -> None:
    """Insert caption into rich-text editors (DraftJS/Lexical), entering each #hashtag individually."""
    loc.click()
    loc.press("Control+a")
    loc.press("Backspace")
    page = loc.page
    page.wait_for_timeout(200)
    if not text:
        return

    parts = re.split(r"(#[A-Za-z0-9_]+)", text)
    for part in parts:
        if not part:
            continue
        if part.startswith("#"):
            page.keyboard.insert_text(part)
            page.wait_for_timeout(300)
            page.keyboard.press("Space")
            page.wait_for_timeout(180)
            if escape_after_tag:
                page.keyboard.press("Escape")
                page.wait_for_timeout(120)
        else:
            # Skip single leading space directly after a hashtag (we already pressed Space)
            cleaned = part[1:] if part.startswith(" ") else part
            if cleaned:
                page.keyboard.insert_text(cleaned)
                page.wait_for_timeout(80)
    page.wait_for_timeout(200)


def dismiss_autocomplete_popup(page: Page) -> None:
    """Close hashtag/mention autocomplete popups so they never block Next/Post buttons."""
    try:
        page.wait_for_timeout(300)
        page.keyboard.press("Escape")
        page.evaluate("() => { if (document.activeElement && document.activeElement.blur) document.activeElement.blur(); }")
        page.wait_for_timeout(200)
    except Exception:
        pass


def wait_for_file_input(page: Page, timeout_ms: int = 15000) -> Locator | None:
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    while time.monotonic() < deadline:
        loc = page.locator('input[type="file"]').first
        try:
            if loc.count() > 0:
                return loc
        except Exception:
            pass
        page.wait_for_timeout(300)
    return None


def format_date_human(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


ID_MONTHS = ("", "Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")
EN_MONTHS = ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def format_date_id(dt: datetime) -> str:
    return f"{dt.day} {ID_MONTHS[dt.month]} {dt.year}"


def format_date_en(dt: datetime) -> str:
    return f"{EN_MONTHS[dt.month]} {dt.day}, {dt.year}"


def format_time_12h(dt: datetime) -> str:
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{hour}:{dt.minute:02d} {ampm}"


def is_locator_disabled(loc: Locator) -> bool:
    try:
        return bool(loc.evaluate("""el => {
            if (el.disabled) return true;
            if (el.getAttribute('aria-disabled') === 'true') return true;
            let p = el.parentElement;
            for (let i = 0; i < 2 && p; i++, p = p.parentElement) {
                if (p.getAttribute('aria-disabled') === 'true') return true;
            }
            return false;
        }"""))
    except Exception:
        return True


def wait_until_enabled(
    page: Page,
    selectors: Iterable[str],
    timeout_ms: int = 420_000,
    label: str = "tombol",
) -> Locator | None:
    """Wait until a matching button is visible AND truly enabled (upload complete)."""
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    sel_list = list(selectors)
    last_log = 0.0
    while time.monotonic() < deadline:
        for sel in sel_list:
            loc = page.locator(sel).first
            try:
                if loc.is_visible(timeout=200) and not is_locator_disabled(loc):
                    return loc
            except Exception:
                continue
        now = time.monotonic()
        if now - last_log > 20.0:
            console.print(f"[dim]Menunggu {label} aktif (upload masih berjalan)...[/dim]")
            last_log = now
        page.wait_for_timeout(1000)
    return None


def pause_or_fail_noninteractive(
    page: Page,
    req: UploadRequest,
    platform: str,
    reason: str,
    tag: str = "pause",
) -> Path:
    """Never silently proceed past an unverified Schedule/submit when running without stdin."""
    import sys
    shot = save_screenshot(page, req.logs_dir, req.account.key, platform, tag)
    if not sys.stdin.isatty():
        raise RuntimeError(f"[{platform.upper()}] {reason} (screenshot: {shot})")
    console.print(
        f"\n[bold yellow]PAUSE [{platform.upper()}][/bold yellow]: {reason}\n"
        f"Screenshot disimpan: [dim]{shot}[/dim]\n"
        "Silakan selesaikan/cek langsung di jendela Chrome yang terbuka."
    )
    input("Tekan Enter di terminal kalau sudah beres dan siap lanjut... ")
    return shot


def handoff_for_manual_submit(
    page: Page,
    req: UploadRequest,
    platform: str,
    *,
    submit_label: str,
    summary: str,
    schedule_info: str = "",
) -> UploadResult:
    """Stop on the final ready page and keep Chrome open so the user clicks submit manually."""
    import sys
    from rich.panel import Panel

    shot = save_screenshot(page, req.logs_dir, req.account.key, platform, "ready_manual")
    sched_line = f"\n[bold]Jadwal:[/bold] {schedule_info} WIB" if schedule_info else ""
    console.print(
        Panel(
            f"[bold]Platform:[/bold] {platform.upper()}\n"
            f"[bold]Video:[/bold] {req.video_path.name}\n"
            f"[bold]Mode:[/bold] {req.mode.upper()}"
            f"{sched_line}\n"
            f"[bold]Screenshot:[/bold] [dim]{shot}[/dim]\n\n"
            f"[bold yellow]Bot berhenti di sini dan TIDAK mengklik tombol '{submit_label}'.[/bold yellow]\n"
            f"1. Pastikan progres upload video di Chrome sudah [bold]100% selesai[/bold].\n"
            f"2. Cek kembali judul/caption/jadwal langsung di jendela Chrome.\n"
            f"3. Klik tombol [bold]{submit_label}[/bold] sendiri di Chrome.",
            title="Siap Klik Manual di Chrome",
            border_style="yellow",
        )
    )

    if not sys.stdin.isatty():
        return UploadResult(
            success=False,
            detail=f"Berhenti sebelum klik '{submit_label}' ({summary}) — menunggu klik manual user (non-interaktif, status tetap pending).",
            screenshot=str(shot),
            state="pending",
        )

    ans = input(
        f"Sudah selesai klik '{submit_label}' di Chrome? [y=tandai done / N=belum (tetap pending)]: "
    ).strip().lower()
    if ans in ("y", "ya", "yes"):
        return UploadResult(
            success=True,
            detail=f"Dikonfirmasi manual oleh user ({summary}).",
            screenshot=str(shot),
            state="done",
        )
    return UploadResult(
        success=False,
        detail=f"Belum dikonfirmasi selesai oleh user ({summary}) — status tetap pending.",
        screenshot=str(shot),
        state="pending",
    )


class BaseUploader:
    platform: str = "base"

    def upload(self, page: Page, req: UploadRequest) -> UploadResult:
        raise NotImplementedError
