"""YouTube Studio Shorts uploader (title <= 100 UTF-16 chars, empty desc, auto Schedule)."""

from __future__ import annotations

import re
import time
from datetime import datetime

from playwright.sync_api import Page
from rich.console import Console

from uploader.platforms.base import (
    BaseUploader,
    UploadRequest,
    UploadResult,
    check_login_or_challenge,
    click_first_visible,
    fill_contenteditable,
    first_visible,
    format_date_en,
    format_date_human,
    format_date_id,
    pause_for_user,
    pause_or_fail_noninteractive,
    save_screenshot,
    wait_for_file_input,
    wait_until_enabled,
)

console = Console()

# Centralized selectors (EN + ID UI labels)
CREATE_BTN_SELECTORS = [
    '#create-icon',
    'ytcp-button#create-icon',
    'button:has-text("Create")',
    'button:has-text("Buat")',
]
UPLOAD_MENU_SELECTORS = [
    'tp-yt-paper-item:has-text("Upload videos")',
    'tp-yt-paper-item:has-text("Upload video")',
    'tp-yt-paper-item:has-text("Unggah video")',
]
TITLE_SELECTORS = [
    '#title-textarea #textbox[contenteditable="true"]',
    'ytcp-social-suggestions-textbox#title-textarea #textbox',
]
DESC_SELECTORS = [
    '#description-textarea #textbox[contenteditable="true"]',
    'ytcp-social-suggestions-textbox#description-textarea #textbox',
]
NOT_MFK_SELECTORS = [
    'tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]',
    'tp-yt-paper-radio-button:has-text("No, it\'s not made for kids")',
    'tp-yt-paper-radio-button:has-text("Tidak, video ini tidak dibuat untuk anak-anak")',
]
MFK_SELECTORS = [
    'tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_MFK"]',
]
NEXT_BTN_SELECTORS = [
    '#next-button',
    'ytcp-button#next-button',
    'button:has-text("Next")',
    'button:has-text("Berikutnya")',
]
PUBLIC_RADIO_SELECTORS = [
    'tp-yt-paper-radio-button[name="PUBLIC"]',
    'tp-yt-paper-radio-button:has-text("Public")',
    'tp-yt-paper-radio-button:has-text("Publik")',
]
SCHEDULE_EXPAND_SELECTORS = [
    '#second-container-expand-button',
    'tp-yt-paper-radio-button[name="SCHEDULE"]',
    'text="Schedule"',
    'text="Jadwalkan"',
]
DATE_TRIGGER_SELECTORS = [
    'ytcp-text-dropdown-trigger#datepicker-trigger',
    'ytcp-datetime-picker ytcp-dropdown-trigger',
    'ytcp-dropdown-trigger:has-text("202")',
]
DATE_POPUP_INPUT_SELECTORS = [
    'ytcp-date-picker tp-yt-paper-input input',
    'ytcp-date-picker input',
]
TIME_INPUT_SELECTORS = [
    'ytcp-datetime-picker input',
    '#time-of-day-container input',
    'tp-yt-paper-input#time-of-day-input input',
]
DONE_BTN_SELECTORS = [
    '#done-button',
    'ytcp-button#done-button',
    'button[aria-label="Jadwalkan"]',
    'button[aria-label="Schedule"]',
]
CLOSE_DIALOG_SELECTORS = [
    '#close-button',
    'ytcp-icon-button[aria-label="Close"]',
    'ytcp-icon-button[aria-label="Tutup"]',
]


def _set_youtube_schedule(page: Page, dt: datetime) -> tuple[bool, str]:
    """Automatically set YouTube Studio Schedule date & time (supports ID & EN locales)."""
    date_trigger = first_visible(page, DATE_TRIGGER_SELECTORS, timeout_ms=8000)
    if date_trigger is None:
        return False, "Dropdown tanggal YouTube tidak ditemukan."

    cur_date_text = (date_trigger.inner_text() or "").strip()
    is_id_locale = any(m in cur_date_text for m in ("Mei", "Agu", "Okt", "Des")) or (
        cur_date_text and cur_date_text[0].isdigit()
    )
    target_date_str = format_date_id(dt) if is_id_locale else format_date_en(dt)

    # Set date only if different from current displayed date
    if not (str(dt.day) in cur_date_text and str(dt.year) in cur_date_text and target_date_str.lower() in cur_date_text.lower()):
        date_trigger.click()
        page.wait_for_timeout(600)
        date_inp = first_visible(page, DATE_POPUP_INPUT_SELECTORS, timeout_ms=4000)
        if date_inp is not None:
            date_inp.click()
            date_inp.press("Control+a")
            date_inp.fill(target_date_str)
            date_inp.press("Enter")
            page.wait_for_timeout(600)
        else:
            day_cell = page.locator(f'ytcp-date-picker span.calendar-day:text-is("{dt.day}")').first
            if day_cell.is_visible(timeout=2000):
                day_cell.click()
                page.wait_for_timeout(600)
        # JANGAN tekan Escape di YouTube Studio karena menutup seluruh dialog upload!
        try:
            page.locator('h1:has-text("Visibilitas"), h1:has-text("Visibility")').first.click(timeout=1500)
        except Exception:
            pass
        page.wait_for_timeout(400)

    # Set time input (ID uses HH.MM, EN uses HH:MM)
    time_inp = first_visible(page, TIME_INPUT_SELECTORS, timeout_ms=6000)
    if time_inp is None:
        for cand in page.locator('input').all():
            try:
                if cand.is_visible(timeout=150):
                    val = (cand.input_value() or "").strip()
                    if re.match(r"^\d{1,2}[.:]\d{2}", val):
                        time_inp = cand
                        break
            except Exception:
                continue
    if time_inp is None:
        return False, "Kolom jam YouTube tidak ditemukan."

    cur_time_val = (time_inp.input_value() or "").strip()
    sep = "." if "." in cur_time_val else ":"
    target_time_str = f"{dt.hour:02d}{sep}{dt.minute:02d}"

    time_inp.click()
    time_inp.press("Control+a")
    time_inp.fill(target_time_str)
    time_inp.press("Enter")
    page.wait_for_timeout(500)
    # Klik heading Visibilitas (bukan Escape!) untuk commit input tanpa menutup modal
    try:
        page.locator('h1:has-text("Visibilitas"), h1:has-text("Visibility")').first.click(timeout=1500)
    except Exception:
        pass
    page.wait_for_timeout(400)

    # Re-read and verify both values (handles 24h "19:30"/"19.30" and 12h "7:30\u202fPM")
    final_date = (date_trigger.inner_text() or "").strip()
    final_time = (time_inp.input_value() or "").strip()
    date_ok = str(dt.day) in final_date and str(dt.year) in final_date
    time_ok = _matches_target_time(final_time, dt)
    if not (date_ok and time_ok):
        return False, f"Verifikasi gagal (tanggal='{final_date}', jam='{final_time}', target='{target_date_str} {target_time_str}')."
    return True, f"{final_date} {final_time}"


def _matches_target_time(raw_time: str, dt: datetime) -> bool:
    """Return True if raw_time (24h '19:30'/'19.30' or 12h '7:30\u202fPM') matches dt."""
    norm = re.sub(r"[\s\u00a0\u202f]+", " ", raw_time).strip().upper()
    m = re.match(r"^(\d{1,2})[.:](\d{2})(?:\s*(AM|PM))?$", norm)
    if not m:
        return False
    hour = int(m.group(1))
    minute = int(m.group(2))
    meridiem = m.group(3)
    if meridiem == "PM" and hour != 12:
        hour += 12
    elif meridiem == "AM" and hour == 12:
        hour = 0
    return hour == dt.hour and minute == dt.minute


def _wait_for_yt_upload_complete(page: Page, timeout_s: int = 420) -> None:
    """Ensure video upload reaches 100% before leaving the dialog/tab."""
    deadline = time.monotonic() + timeout_s
    last_log = 0.0
    while time.monotonic() < deadline:
        try:
            progress = page.evaluate("""() => {
                const el = document.querySelector('ytcp-video-upload-progress');
                return el ? (el.innerText || '').replace(/\\s+/g, ' ').trim() : '';
            }""")
        except Exception:
            progress = ""
        low = progress.lower()
        if not progress:
            return
        still_uploading = any(k in low for k in ("mengupload", "uploading")) and "selesai" not in low and "complete" not in low
        if not still_uploading:
            return
        now = time.monotonic()
        if now - last_log > 15.0:
            console.print(f"[dim][YouTube] {progress}[/dim]")
            last_log = now
        page.wait_for_timeout(2000)


class YouTubeUploader(BaseUploader):
    platform = "youtube"

    def upload(self, page: Page, req: UploadRequest) -> UploadResult:
        yt_meta = req.metadata["platforms"]["youtube"]
        title = str(yt_meta["title"]).strip()[:100]
        made_for_kids = bool(yt_meta.get("made_for_kids", False))

        url = req.account.urls.get("youtube_studio", "https://studio.youtube.com/")
        console.print(f"[cyan][YouTube][/cyan] Membuka YouTube Studio: [dim]{url}[/dim]")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)
        check_login_or_challenge(page, req, self.platform)

        file_input = wait_for_file_input(page, timeout_ms=3000)
        if file_input is None:
            if not click_first_visible(page, CREATE_BTN_SELECTORS, timeout_ms=12000):
                pause_for_user(
                    page, req, self.platform,
                    "Tombol 'Create / Buat' tidak ditemukan. Buka dialog Upload video secara manual lalu tekan Enter.",
                    tag="no_create_btn",
                )
            else:
                page.wait_for_timeout(700)
                click_first_visible(page, UPLOAD_MENU_SELECTORS, timeout_ms=6000)
            file_input = wait_for_file_input(page, timeout_ms=15000)

        if file_input is None:
            shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "no_file_input")
            return UploadResult(False, "Input file upload YouTube tidak ditemukan.", str(shot))

        console.print(f"[cyan][YouTube][/cyan] Upload file: [dim]{req.video_path.name}[/dim]")
        file_input.set_input_files(str(req.video_path))
        page.wait_for_timeout(4000)

        title_box = first_visible(page, TITLE_SELECTORS, timeout_ms=25000)
        if title_box is None:
            pause_or_fail_noninteractive(
                page, req, self.platform,
                "Kolom judul YouTube belum muncul.",
                tag="no_title_box",
            )
            title_box = first_visible(page, TITLE_SELECTORS, timeout_ms=10000)
        if title_box is None:
            shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "title_failed")
            return UploadResult(False, "Kolom judul YouTube gagal ditemukan.", str(shot))

        # Cek batas upload harian YouTube sebelum mengisi judul (menghindari timeout 30s di scrim)
        try:
            body_low = (page.evaluate("() => document.body.innerText || ''") or "").lower()
            if "batas upload harian telah tercapai" in body_low or "daily upload limit reached" in body_low:
                shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "daily_limit")
                return UploadResult(
                    False,
                    "YouTube batas upload harian tercapai (verifikasi channel atau tunggu 24 jam).",
                    str(shot),
                )
        except Exception:
            pass

        fill_contenteditable(title_box, title)
        console.print(f"[cyan][YouTube][/cyan] Title diisi ({len(title)}/100): {title}")

        # Deskripsi selalu dikosongkan sesuai aturan user.
        desc_box = first_visible(page, DESC_SELECTORS, timeout_ms=6000)
        if desc_box is not None:
            fill_contenteditable(desc_box, "")
            console.print("[cyan][YouTube][/cyan] Description dikosongkan.")

        mfk_selectors = MFK_SELECTORS if made_for_kids else NOT_MFK_SELECTORS
        if not click_first_visible(page, mfk_selectors, timeout_ms=8000):
            console.print("[yellow][YouTube][/yellow] Radio 'Made for kids' tidak ketemu otomatis.")

        if req.mode == "draft":
            shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "draft_ready")
            if req.dry_run:
                return UploadResult(True, f"DRY-RUN draft siap (title {len(title)}/100, desc kosong).", str(shot))
            _wait_for_yt_upload_complete(page)
            click_first_visible(page, CLOSE_DIALOG_SELECTORS, timeout_ms=6000)
            page.wait_for_timeout(1500)
            return UploadResult(True, "Tersimpan sebagai Draft di YouTube Studio.", str(shot))

        for _ in range(3):
            if click_first_visible(page, NEXT_BTN_SELECTORS, timeout_ms=8000):
                page.wait_for_timeout(1200)
            else:
                break

        schedule_info = ""
        if req.mode == "publish":
            if not click_first_visible(page, PUBLIC_RADIO_SELECTORS, timeout_ms=8000):
                pause_or_fail_noninteractive(
                    page, req, self.platform,
                    "Opsi 'Public / Publik' tidak ditemukan.",
                    tag="pick_public",
                )
        elif req.mode == "schedule":
            click_first_visible(page, SCHEDULE_EXPAND_SELECTORS, timeout_ms=8000)
            page.wait_for_timeout(1000)
            if req.scheduled_at is not None:
                ok, info = _set_youtube_schedule(page, req.scheduled_at)
                if ok:
                    schedule_info = info
                    console.print(f"[cyan][YouTube][/cyan] Schedule diset otomatis: [bold]{info}[/bold]")
                else:
                    pause_or_fail_noninteractive(
                        page, req, self.platform,
                        f"Gagal set Schedule otomatis ({info}). Target: {format_date_human(req.scheduled_at)} WIB.",
                        tag="verify_schedule",
                    )

        if req.dry_run:
            shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "dry_run")
            extra = f" [{schedule_info}]" if schedule_info else ""
            return UploadResult(
                True,
                f"DRY-RUN mode={req.mode}{extra} berhenti sebelum klik submit akhir.",
                str(shot),
            )

        # Pastikan upload 100% selesai sebelum klik Jadwalkan & tutup tab!
        _wait_for_yt_upload_complete(page)
        done_btn = wait_until_enabled(page, DONE_BTN_SELECTORS, timeout_ms=60_000, label="tombol Jadwalkan/Publish")
        if done_btn is None:
            shot = pause_or_fail_noninteractive(
                page, req, self.platform,
                "Tombol Publish/Schedule akhir tidak aktif.",
                tag="manual_submit",
            )
            return UploadResult(True, f"Submit dikonfirmasi manual (mode={req.mode}).", str(shot))

        done_btn.click()
        page.wait_for_timeout(4000)
        shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "done")
        extra = f" ({schedule_info})" if schedule_info else ""
        return UploadResult(True, f"Upload YouTube selesai mode={req.mode}{extra}.", str(shot))
