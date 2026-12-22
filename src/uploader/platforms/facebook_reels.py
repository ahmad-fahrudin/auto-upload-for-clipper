"""Facebook Reels uploader (independent from IG MBS; automates Scheduling options modal)."""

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
    finish_ready_tab,
    first_visible,
    format_date_en,
    format_date_human,
    format_time_12h,
    is_locator_disabled,
    pause_or_fail_noninteractive,
    save_screenshot,
    wait_for_file_input,
    wait_until_enabled,
)

console = Console()

# Verified live from Facebook Professional Dashboard & Create reel Scheduling options DOM.
FB_CREATE_REEL_SELECTORS = [
    'div[role="button"]:has-text("Create reel")',
    'a:has-text("Create reel")',
    'button:has-text("Create reel")',
    'div[role="button"]:has-text("Buat reel")',
    'a:has-text("Buat reel")',
    'button:has-text("Buat reel")',
    'div[role="button"]:has-text("Create")',
    'div[role="button"]:has-text("Buat")',
]
FB_ADD_VIDEO_SELECTORS = [
    'div[role="button"]:has-text("Add video")',
    'button:has-text("Add video")',
    'div[role="button"]:has-text("Tambahkan video")',
    'button:has-text("Tambahkan video")',
    'div[role="button"]:has-text("Upload video")',
    'div[role="button"]:has-text("Unggah video")',
    'span:text-is("Add video")',
    'span:text-is("Tambahkan video")',
]
FB_NEXT_BTN_SELECTORS = [
    'div[role="button"]:has-text("Next")',
    'button:has-text("Next")',
    'div[role="button"]:has-text("Berikutnya")',
    'button:has-text("Berikutnya")',
]
FB_CAPTION_SELECTORS = [
    'div[contenteditable="true"][aria-label*="Describe" i]',
    'div[contenteditable="true"][aria-label*="Jelaskan" i]',
    'div[contenteditable="true"][role="textbox"]',
    'div[contenteditable="true"]',
    'textarea',
]
FB_DRAFT_BTN_SELECTORS = [
    'div[role="button"]:has-text("Save draft")',
    'button:has-text("Save draft")',
    'div[role="button"]:has-text("Save as draft")',
    'div[role="button"]:has-text("Simpan draf")',
    'button:has-text("Simpan draf")',
]
FB_OPEN_SCHEDULE_BTN_SELECTORS = [
    'div[role="button"]:has-text("Schedule")',
    'button:has-text("Schedule")',
    'div[role="button"]:has-text("Jadwalkan")',
    'button:has-text("Jadwalkan")',
]
FB_SCHEDULE_DONE_BTN_SELECTORS = [
    'div[role="button"][aria-label="Done"]',
    'div[role="button"]:has-text("Done")',
    'button:has-text("Done")',
    'div[role="button"][aria-label="Selesai"]',
    'div[role="button"]:has-text("Selesai")',
]
FB_PUBLISH_BTN_SELECTORS = [
    'div[role="button"][aria-label="Post"]',
    'div[role="button"]:has-text("Post")',
    'button:has-text("Post")',
    'div[role="button"]:has-text("Publish")',
    'div[role="button"]:has-text("Bagikan")',
]
FB_FINAL_SCHEDULE_SELECTORS = [
    'div[role="button"]:has-text("Schedule post")',
    'button:has-text("Schedule post")',
    'div[role="button"]:has-text("Schedule")',
    'button:has-text("Schedule")',
    'div[role="button"]:has-text("Jadwalkan")',
]


def _is_fb_video_attached(page: Page) -> bool:
    """Return True once the Create reel dropzone is gone or a video preview/progress is visible."""
    try:
        body_txt = (page.evaluate("() => document.body.innerText || ''") or "").lower()
    except Exception:
        return False
    if "upload a video in order to see a preview here" in body_txt:
        return False
    if "add video" in body_txt and "or drag and drop" in body_txt:
        return False
    return True


def _upload_video_fb(page: Page, req: UploadRequest, platform: str) -> bool:
    if "professional_dashboard" in (page.url or ""):
        create_btn = first_visible(page, FB_CREATE_REEL_SELECTORS, timeout_ms=15000)
        if create_btn is not None:
            try:
                with page.expect_file_chooser(timeout=4000) as fc_info:
                    create_btn.click()
                fc_info.value.set_files(str(req.video_path))
                page.wait_for_timeout(1500)
                if _is_fb_video_attached(page):
                    return True
            except Exception:
                page.wait_for_timeout(2500)

    # 1. Utamakan klik tombol "Add video" (file chooser resmi milik Create reel)
    add_btn = first_visible(page, FB_ADD_VIDEO_SELECTORS, timeout_ms=12000)
    if add_btn is not None:
        try:
            with page.expect_file_chooser(timeout=12000) as fc_info:
                add_btn.click()
            fc_info.value.set_files(str(req.video_path))
            page.wait_for_timeout(2000)
            if _is_fb_video_attached(page):
                return True
        except Exception as exc:
            console.print(f"[yellow][Facebook Reels][/yellow] File chooser Add video gagal ({exc}), coba input video...")

    # 2. Cari input[type="file"] khusus video (hindari input foto/avatar tersembunyi di DOM)
    video_inputs = page.locator('input[type="file"][accept*="video"]')
    try:
        cnt = video_inputs.count()
        for idx in range(cnt - 1, -1, -1):
            try:
                video_inputs.nth(idx).set_input_files(str(req.video_path))
                page.wait_for_timeout(2000)
                if _is_fb_video_attached(page):
                    return True
            except Exception:
                continue
    except Exception:
        pass

    # 3. Fallback terakhir: generic input[type="file"]
    file_input = wait_for_file_input(page, timeout_ms=6000)
    if file_input is not None:
        try:
            file_input.set_input_files(str(req.video_path))
            page.wait_for_timeout(2000)
            if _is_fb_video_attached(page):
                return True
        except Exception:
            pass

    console.print("[yellow][Facebook Reels][/yellow] Video belum terdeteksi masuk otomatis di dropzone.")
    return False


def _fill_caption_fb(page: Page, caption: str) -> bool:
    box = first_visible(page, FB_CAPTION_SELECTORS, timeout_ms=20000)
    if box is None:
        return False
    tag = box.evaluate("el => el.tagName.toLowerCase()")
    if tag == "textarea":
        box.fill(caption)
    else:
        fill_contenteditable_with_hashtags(box, caption, escape_after_tag=False)
    dismiss_autocomplete_popup(page)
    return True


def _set_facebook_schedule_modal(page: Page, dt: datetime) -> tuple[bool, str]:
    """Fill Facebook's `Scheduling options` modal (Date + Time combobox inputs + Done)."""
    radio = page.locator('input[type="radio"][value="SCHEDULE_FOR_LATER"]').first
    try:
        if radio.count() > 0 and not radio.is_checked():
            radio.click(force=True)
            page.wait_for_timeout(400)
    except Exception:
        pass

    inputs = page.locator('input[type="text"][role="combobox"]')
    date_inp = None
    time_inp = None
    for i in range(inputs.count()):
        el = inputs.nth(i)
        try:
            if not el.is_visible(timeout=200):
                continue
            val = (el.input_value() or "").strip()
            if "AM" in val or "PM" in val or ":" in val:
                time_inp = el
            elif "202" in val or any(m in val for m in ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")):
                date_inp = el
        except Exception:
            continue

    if date_inp is None or time_inp is None:
        return False, f"Input Date/Time modal FB tidak ketemu (date={date_inp is not None}, time={time_inp is not None})."

    target_date = format_date_en(dt)
    target_time = format_time_12h(dt)

    # Fill Date
    date_inp.click()
    date_inp.press("Control+a")
    date_inp.fill(target_date)
    date_inp.press("Enter")
    page.wait_for_timeout(400)

    # Fill Time
    time_inp.click()
    time_inp.press("Control+a")
    time_inp.fill(target_time)
    time_inp.press("Enter")
    page.wait_for_timeout(400)

    final_date = (date_inp.input_value() or "").strip()
    final_time = (time_inp.input_value() or "").strip()
    hour12 = str(dt.hour % 12 or 12)
    ampm = "AM" if dt.hour < 12 else "PM"
    date_ok = str(dt.day) in final_date and str(dt.year) in final_date
    time_ok = hour12 in final_time and f"{dt.minute:02d}" in final_time and ampm in final_time.upper()
    if not (date_ok and time_ok):
        return False, f"Verifikasi modal gagal (date='{final_date}', time='{final_time}', target='{target_date} {target_time}')."

    if not click_first_visible(page, FB_SCHEDULE_DONE_BTN_SELECTORS, timeout_ms=5000):
        return False, "Tombol 'Done' di modal Scheduling options tidak ketemu."
    page.wait_for_timeout(1200)
    return True, f"{final_date} {final_time}"


def _wait_for_fb_upload_complete(page: Page, timeout_s: int = 420) -> None:
    import re as _re
    deadline = time.monotonic() + timeout_s
    last_log = 0.0
    while time.monotonic() < deadline:
        try:
            body_txt = page.evaluate("() => document.body.innerText || ''")
        except Exception:
            body_txt = ""
        m = _re.search(r"((?:Uploading|Mengunggah)[^\n]{0,40})", body_txt)
        if not m:
            return
        snippet = m.group(1).strip()
        # Ignore static headings/hints that are not active upload progress
        low = snippet.lower()
        if "100%" in snippet or "complete" in low or "selesai" in low:
            return
        if "%" not in snippet and "..." not in snippet:
            if "uploading video" not in low and "mengunggah video" not in low:
                return
        now = time.monotonic()
        if now - last_log > 20.0:
            console.print(f"[dim][Facebook Reels] Menunggu upload video selesai 100% ({snippet})...[/dim]")
            last_log = now
        page.wait_for_timeout(2000)


class FacebookReelsUploader(BaseUploader):
    platform = "facebook"

    def upload(self, page: Page, req: UploadRequest) -> UploadResult:
        caption = str(req.metadata["platforms"]["facebook"]["caption"]).strip()
        url = req.account.urls.get("facebook_reels", "https://www.facebook.com/professional_dashboard/")

        console.print(f"[cyan][Facebook Reels][/cyan] Membuka Facebook Professional Dashboard: [dim]{url}[/dim]")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4000)
        check_login_or_challenge(page, req, self.platform)

        console.print(f"[cyan][Facebook Reels][/cyan] Upload file: [dim]{req.video_path.name}[/dim]")
        video_attached = _upload_video_fb(page, req, self.platform)
        page.wait_for_timeout(3000)

        caption_filled = False
        for _ in range(3):
            if not caption_filled and first_visible(page, FB_CAPTION_SELECTORS, timeout_ms=3000) is not None:
                caption_filled = _fill_caption_fb(page, caption)
                if caption_filled:
                    save_screenshot(page, req.logs_dir, req.account.key, self.platform, "caption_check")
                    console.print("[cyan][Facebook Reels][/cyan] Caption & hashtag diisi.")
                    break
            next_btn = first_visible(page, FB_NEXT_BTN_SELECTORS, timeout_ms=4000)
            if next_btn is not None and not is_locator_disabled(next_btn):
                next_btn.click(timeout=8000)
                page.wait_for_timeout(1800)
            else:
                break

        if not caption_filled:
            if _fill_caption_fb(page, caption):
                console.print("[cyan][Facebook Reels][/cyan] Caption & hashtag diisi.")
            else:
                pause_or_fail_noninteractive(
                    page, req, self.platform,
                    "Kolom caption Facebook Reels tidak ketemu otomatis.",
                    tag="manual_caption",
                )

        if req.dry_run and req.mode != "schedule":
            shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "dry_run")
            return UploadResult(True, f"DRY-RUN mode={req.mode} berhenti di Edit.", str(shot))

        # Maju dari layar Edit -> Settings (hanya klik jika tombol Next aktif; jangan timeout 30s)
        next_btn = wait_until_enabled(
            page,
            FB_NEXT_BTN_SELECTORS,
            timeout_ms=20000 if video_attached else 4000,
            label="tombol Next Facebook Reels",
        )
        if next_btn is None:
            sched_note = (
                f" (target: {format_date_human(req.scheduled_at)} WIB)"
                if (req.mode == "schedule" and req.scheduled_at)
                else ""
            )
            reason = "video belum terpasang di Add video" if not _is_fb_video_attached(page) else "tombol Next masih nonaktif"
            return finish_ready_tab(
                page, req, self.platform,
                submit_label="Add video / Next → Schedule" if req.mode == "schedule" else "Add video / Next → Post",
                summary=f"Facebook Reels caption terisi ({reason}){sched_note}",
                schedule_info="",
                partial=True,
            )

        next_btn.click(timeout=8000)
        page.wait_for_timeout(2000)

        schedule_info = ""
        if req.mode == "schedule":
            if not click_first_visible(page, FB_OPEN_SCHEDULE_BTN_SELECTORS, timeout_ms=8000):
                pause_or_fail_noninteractive(
                    page, req, self.platform,
                    "Tombol 'Schedule' di Facebook Reels Settings tidak ditemukan.",
                    tag="no_schedule_btn",
                )
            page.wait_for_timeout(1000)
            if req.scheduled_at is not None:
                ok, info = _set_facebook_schedule_modal(page, req.scheduled_at)
                if ok:
                    schedule_info = info
                    console.print(f"[cyan][Facebook Reels][/cyan] Schedule modal diset: [bold]{info}[/bold]")
                else:
                    pause_or_fail_noninteractive(
                        page, req, self.platform,
                        f"Gagal set modal Schedule FB ({info}). Target: {format_date_human(req.scheduled_at)} WIB.",
                        tag="verify_schedule",
                    )

        if req.dry_run:
            shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "dry_run")
            extra = f" [{schedule_info}]" if schedule_info else ""
            return UploadResult(True, f"DRY-RUN mode={req.mode}{extra} berhenti sebelum submit akhir.", str(shot))

        # Langsung serahkan tab ke user tanpa menunggu upload selesai atau klik tombol akhir
        if req.mode == "draft":
            label = "Save draft / Simpan draf"
        elif req.mode == "schedule":
            label = "Schedule post / Jadwalkan"
        else:
            label = "Post / Publish / Bagikan"

        extra = f" ({schedule_info})" if schedule_info else ""
        return finish_ready_tab(
            page, req, self.platform,
            submit_label=label,
            summary=f"Facebook Reels mode={req.mode}{extra}",
            schedule_info=schedule_info,
        )
