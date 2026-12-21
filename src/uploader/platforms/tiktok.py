"""TikTok Studio uploader (fixes custom radio click & automates Schedule date/time)."""

from __future__ import annotations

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
    dismiss_autocomplete_popup,
    fill_contenteditable_with_hashtags,
    first_visible,
    format_date_human,
    pause_or_fail_noninteractive,
    save_screenshot,
    wait_for_file_input,
    wait_until_enabled,
)

console = Console()

CAPTION_SELECTORS = [
    'div[contenteditable="true"][role="combobox"]',
    'div.public-DraftEditor-content[contenteditable="true"]',
    'div[contenteditable="true"]',
]
DRAFT_BTN_SELECTORS = [
    'button:has-text("Save draft")',
    'button:has-text("Simpan draf")',
    'button:has-text("Simpan ke draf")',
]
POST_BTN_SELECTORS = [
    'button[data-e2e="post_video_button"]',
    'button:has-text("Post")',
    'button:has-text("Posting")',
]
# Klik label (bukan input radio yang tertutup span.Radio__innerCircle!)
SCHEDULE_LABEL_SELECTORS = [
    'label:has-text("Schedule")',
    'span:has-text("Schedule")',
    'label:has-text("Jadwalkan")',
    'span:has-text("Jadwalkan")',
]
SCHEDULE_SUBMIT_SELECTORS = [
    'button[data-e2e="post_video_button"]',
    'button:has-text("Schedule")',
    'button:has-text("Jadwalkan")',
]
# TikTok confirmation popup when scheduling first time
ALLOW_MODAL_SELECTORS = [
    'button:has-text("Allow")',
    'button:has-text("Izinkan")',
]


def _set_tiktok_schedule(page: Page, dt: datetime) -> tuple[bool, str]:
    """Set TikTok Studio date & time pickers (supports button/div/input controls on EN UI)."""
    import re as _re

    date_re = _re.compile(r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},\s+\d{4}$")
    time_re = _re.compile(r"^\d{2}:\d{2}$")

    date_box = None
    time_box = None

    # 1. Try inputs first
    picker_inputs = page.locator('input.TUXTextInputCore-input, input[readonly], input[type="text"]')
    for i in range(picker_inputs.count()):
        el = picker_inputs.nth(i)
        try:
            if not el.is_visible(timeout=150):
                continue
            val = (el.input_value() or "").strip()
            if date_re.match(val):
                date_box = el
            elif time_re.match(val):
                time_box = el
        except Exception:
            continue

    # 2. Fallback: TikTok Studio renders date/time pickers as div/button text elements
    if date_box is None:
        cand = page.get_by_text(date_re).first
        try:
            if cand.is_visible(timeout=1500):
                date_box = cand
        except Exception:
            pass
    if time_box is None:
        cand = page.get_by_text(time_re).first
        try:
            if cand.is_visible(timeout=1500):
                time_box = cand
        except Exception:
            pass

    if date_box is None or time_box is None:
        return False, f"Picker tanggal/jam TikTok tidak ditemukan (date={date_box is not None}, time={time_box is not None})."

    def _read_val(loc) -> str:
        try:
            tag = loc.evaluate("el => el.tagName.toLowerCase()")
            return ((loc.input_value() if tag == "input" else loc.inner_text()) or "").strip()
        except Exception:
            return ""

    # 1. Pick Date (day number in calendar popup)
    cur_date = _read_val(date_box)
    if f" {dt.day}," not in cur_date:
        date_box.click()
        page.wait_for_timeout(700)
        clicked_day = False
        for sel in (
            f'span.day:text-is("{dt.day}")',
            f'div[class*="calendar"] span:text-is("{dt.day}")',
            f'div[class*="Calendar"] span:text-is("{dt.day}")',
            f'button:text-is("{dt.day}")',
            f'div[role="button"]:text-is("{dt.day}")',
        ):
            cand = page.locator(sel).last
            try:
                if cand.is_visible(timeout=800):
                    cand.click()
                    clicked_day = True
                    break
            except Exception:
                continue
        if not clicked_day:
            # Klik elemen teks angka hari yang berada dalam popover kalender (biasanya elemen terakhir/terbuka)
            alt = page.get_by_text(str(dt.day), exact=True).last
            try:
                if alt.is_visible(timeout=1000):
                    alt.click()
                    clicked_day = True
            except Exception:
                pass
        if not clicked_day:
            return False, f"Tanggal {dt.day} tidak ketemu di kalender TikTok."
        page.wait_for_timeout(600)

    # 2. Pick Time (verified DOM: div.TimePicker__column -> button.TimePicker__item)
    hour_str = f"{dt.hour:02d}"
    min_str = f"{dt.minute:02d}"
    time_box.click()
    page.wait_for_timeout(800)
    try:
        cols = page.locator('.TimePicker__column')
        if cols.count() >= 2:
            hr_btn = cols.nth(0).locator(f'button.TimePicker__item:text-is("{hour_str}")').first
            mn_btn = cols.nth(1).locator(f'button.TimePicker__item:text-is("{min_str}")').first
            hr_btn.scroll_into_view_if_needed(timeout=4000)
            hr_btn.click()
            page.wait_for_timeout(400)
            mn_btn.scroll_into_view_if_needed(timeout=4000)
            mn_btn.click()
            page.wait_for_timeout(400)
        else:
            hr_opts = page.locator(f'button.TimePicker__item:text-is("{hour_str}"), span.tiktok-timepicker-option-text.tiktok-timepicker-left:text-is("{hour_str}")')
            mn_opts = page.locator(f'button.TimePicker__item:text-is("{min_str}"), span.tiktok-timepicker-option-text.tiktok-timepicker-right:text-is("{min_str}")')
            hr_opts.first.scroll_into_view_if_needed(timeout=4000)
            hr_opts.first.click()
            page.wait_for_timeout(400)
            mn_opts.last.scroll_into_view_if_needed(timeout=4000)
            mn_opts.last.click()
            page.wait_for_timeout(400)
    except Exception as exc:
        return False, f"Gagal klik jam TikTok: {exc}"

    # Tutup dropdown dengan klik label "Settings" (bukan Escape yg kadang ganggu)
    try:
        page.get_by_text("When to post", exact=True).first.click(timeout=1500)
    except Exception:
        pass
    page.wait_for_timeout(500)

    final_date = _read_val(date_box)
    final_time = _read_val(time_box)
    if str(dt.day) in final_date and hour_str in final_time and min_str in final_time:
        return True, f"{final_date} {final_time}"
    return False, f"Verifikasi gagal (date='{final_date}', time='{final_time}', target='{dt.day} {hour_str}:{min_str}')."


def _fill_tiktok_caption(page: Page, caption_box, caption: str) -> None:
    """Insert caption cleanly into TikTok DraftJS editor with guaranteed spacing between #hashtags."""
    fill_contenteditable_with_hashtags(caption_box, caption, escape_after_tag=False)


def _wait_for_tiktok_upload_complete(page: Page, timeout_s: int = 420) -> None:
    deadline = time.monotonic() + timeout_s
    last_log = 0.0
    while time.monotonic() < deadline:
        try:
            body_head = page.evaluate("""() => {
                const top = document.querySelector('[class*="upload-progress"], [class*="info-progress"], main');
                return top ? (top.innerText || '').slice(0, 400) : '';
            }""")
        except Exception:
            body_head = ""
        low = body_head.lower()
        if "uploaded" in low and "uploading" not in low:
            return
        if "uploading" not in low and "%" not in low:
            return
        now = time.monotonic()
        if now - last_log > 20.0:
            console.print("[dim][TikTok] Menunggu upload video selesai 100%...[/dim]")
            last_log = now
        page.wait_for_timeout(2000)


class TikTokUploader(BaseUploader):
    platform = "tiktok"

    def upload(self, page: Page, req: UploadRequest) -> UploadResult:
        caption = str(req.metadata["platforms"]["tiktok"]["caption"]).strip()
        url = req.account.urls.get(
            "tiktok_studio",
            "https://www.tiktok.com/tiktokstudio/upload?from=webapp&lang=en&tab=video",
        )

        console.print(f"[cyan][TikTok][/cyan] Membuka TikTok Studio: [dim]{url}[/dim]")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3500)
        check_login_or_challenge(page, req, self.platform)

        file_input = wait_for_file_input(page, timeout_ms=15000)
        if file_input is None:
            pause_or_fail_noninteractive(
                page, req, self.platform,
                "Input upload TikTok belum terlihat.",
                tag="no_file_input",
            )
            file_input = wait_for_file_input(page, timeout_ms=10000)
        if file_input is None:
            shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "file_input_failed")
            return UploadResult(False, "Input file upload TikTok tidak ditemukan.", str(shot))

        console.print(f"[cyan][TikTok][/cyan] Upload file: [dim]{req.video_path.name}[/dim]")
        file_input.set_input_files(str(req.video_path))
        page.wait_for_timeout(5000)

        caption_box = first_visible(page, CAPTION_SELECTORS, timeout_ms=25000)
        if caption_box is None:
            pause_or_fail_noninteractive(
                page, req, self.platform,
                "Kolom caption TikTok belum muncul.",
                tag="no_caption_box",
            )
            caption_box = first_visible(page, CAPTION_SELECTORS, timeout_ms=10000)
        if caption_box is None:
            shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "caption_failed")
            return UploadResult(False, "Kolom caption TikTok tidak ditemukan.", str(shot))

        _fill_tiktok_caption(page, caption_box, caption)
        dismiss_autocomplete_popup(page)
        page.wait_for_timeout(800)
        save_screenshot(page, req.logs_dir, req.account.key, self.platform, "caption_check")
        console.print("[cyan][TikTok][/cyan] Caption & hashtag diisi.")

        schedule_info = ""
        if req.mode == "schedule":
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            page.wait_for_timeout(800)
            if not click_first_visible(page, SCHEDULE_LABEL_SELECTORS, timeout_ms=8000):
                pause_or_fail_noninteractive(
                    page, req, self.platform,
                    "Toggle 'Schedule' TikTok tidak ditemukan.",
                    tag="no_schedule_toggle",
                )
            page.wait_for_timeout(600)
            # Handle optional "Allow" scheduling confirmation dialog
            click_first_visible(page, ALLOW_MODAL_SELECTORS, timeout_ms=1500)
            page.wait_for_timeout(800)
            if req.scheduled_at is not None:
                ok, info = _set_tiktok_schedule(page, req.scheduled_at)
                if ok:
                    schedule_info = info
                    console.print(f"[cyan][TikTok][/cyan] Schedule diset otomatis: [bold]{info}[/bold]")
                else:
                    pause_or_fail_noninteractive(
                        page, req, self.platform,
                        f"Gagal set Schedule TikTok otomatis ({info}). Target: {format_date_human(req.scheduled_at)} WIB.",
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

        _wait_for_tiktok_upload_complete(page)
        if req.mode == "draft":
            btn_selectors = DRAFT_BTN_SELECTORS
        elif req.mode == "schedule":
            btn_selectors = SCHEDULE_SUBMIT_SELECTORS
        else:
            btn_selectors = POST_BTN_SELECTORS

        submit_btn = wait_until_enabled(page, btn_selectors, timeout_ms=90_000, label=f"tombol {req.mode} TikTok")
        if submit_btn is None:
            shot = pause_or_fail_noninteractive(
                page, req, self.platform,
                f"Tombol submit TikTok (mode={req.mode}) tidak aktif.",
                tag="manual_submit",
            )
            return UploadResult(True, f"Submit TikTok dikonfirmasi manual (mode={req.mode}).", str(shot))

        submit_btn.click()
        page.wait_for_timeout(2000)

        # Handle TikTok "Continue to post?" confirmation modal (copyright check incomplete)
        # Button label says "Post now" even when Schedule radio is selected!
        try:
            continue_btn = page.locator('div[role="dialog"] button:has-text("Post now"), button:has-text("Post now")').first
            if continue_btn.is_visible(timeout=5000):
                console.print("[cyan][TikTok][/cyan] Konfirmasi modal 'Continue to post?' → klik 'Post now'...")
                continue_btn.click()
                page.wait_for_timeout(4000)
        except Exception:
            pass

        # Tunggu toast konfirmasi / redirect keluar dari halaman /upload
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline:
            url_now = (page.url or "").lower()
            if "/tiktokstudio/upload" not in url_now:
                break
            try:
                txt = (page.evaluate("() => document.body.innerText || ''") or "").lower()
                if any(k in txt for k in ("your video has been scheduled", "scheduled for", "manage your posts", "upload another video")):
                    break
            except Exception:
                pass
            page.wait_for_timeout(1000)

        shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "done")
        extra = f" ({schedule_info})" if schedule_info else ""
        return UploadResult(True, f"Upload TikTok selesai mode={req.mode}{extra}.", str(shot))
