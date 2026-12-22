"""Instagram Reels uploader via Meta Business Suite (true 9:16 Reels wizard: Create -> Edit -> Share)."""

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
    format_date_human,
    is_locator_disabled,
    pause_or_fail_noninteractive,
    save_screenshot,
    wait_for_file_input,
)

console = Console()

CREATE_REEL_SELECTORS = [
    'div[role="button"]:has-text("Create reel")',
    'button:has-text("Create reel")',
    'a:has-text("Create reel")',
    'div[role="button"]:has-text("Create Reel")',
    'button:has-text("Create Reel")',
    'div[role="button"]:has-text("Buat reel")',
    'button:has-text("Buat reel")',
]
ADD_VIDEO_SELECTORS = [
    'div[role="button"]:has-text("Add video")',
    'button:has-text("Add video")',
    'div[role="button"]:has-text("Tambahkan video")',
    'button:has-text("Tambahkan video")',
]
TEXT_BOX_SELECTORS = [
    'div[role="textbox"][contenteditable="true"]',
    'div[contenteditable="true"][aria-label*="Describe" i]',
    'div[contenteditable="true"][aria-label*="caption" i]',
    'div[contenteditable="true"][aria-label*="Jelaskan" i]',
    'textarea[placeholder*="Describe" i]',
    'textarea[placeholder*="Jelaskan" i]',
    'div[contenteditable="true"]',
    'textarea',
]
NEXT_BTN_SELECTORS = [
    'div[role="button"]:has-text("Next")',
    'button:has-text("Next")',
    'div[role="button"]:has-text("Berikutnya")',
    'button:has-text("Berikutnya")',
]
SCHEDULE_OPTION_SELECTORS = [
    'div[role="button"]:has-text("Schedule")',
    'button:has-text("Schedule")',
    'span:has-text("Schedule")',
    'label:has-text("Schedule")',
    'div[role="button"]:has-text("Jadwalkan")',
    'span:has-text("Jadwalkan")',
]
DRAFT_BTN_SELECTORS = [
    'div[role="button"]:has-text("Save as draft")',
    'button:has-text("Save as draft")',
    'div[role="button"]:has-text("Finish later")',
    'button:has-text("Finish later")',
    'div[role="button"]:has-text("Simpan sebagai draf")',
    'button:has-text("Simpan sebagai draf")',
]
PUBLISH_BTN_SELECTORS = [
    'div[role="button"]:has-text("Share")',
    'button:has-text("Share")',
    'div[role="button"]:has-text("Publish")',
    'button:has-text("Publish")',
    'div[role="button"]:has-text("Bagikan")',
]
SCHEDULE_SUBMIT_SELECTORS = [
    'div[role="button"]:has-text("Schedule")',
    'button:has-text("Schedule")',
    'div[role="button"]:has-text("Jadwalkan")',
]


def _enter_reels_composer(page: Page) -> bool:
    if first_visible(page, ADD_VIDEO_SELECTORS, timeout_ms=2500) is not None:
        return True
    create_btn = first_visible(page, CREATE_REEL_SELECTORS, timeout_ms=45000)
    if create_btn is None:
        return False
    create_btn.click()
    return first_visible(page, ADD_VIDEO_SELECTORS, timeout_ms=25000) is not None


def _pick_reel_video(page: Page, req: UploadRequest, platform: str) -> bool:
    add_btn = first_visible(page, ADD_VIDEO_SELECTORS, timeout_ms=15000)
    if add_btn is not None:
        try:
            with page.expect_file_chooser(timeout=12000) as fc_info:
                add_btn.click()
            fc_info.value.set_files(str(req.video_path))
            return True
        except Exception as exc:
            console.print(f"[yellow][Instagram MBS][/yellow] File chooser gagal ({exc}), coba input[type=file]...")
    file_input = wait_for_file_input(page, timeout_ms=6000)
    if file_input is not None:
        file_input.set_input_files(str(req.video_path))
        return True
    pause_or_fail_noninteractive(
        page, req, platform,
        f"Tombol 'Add video' belum ketemu di Create reel ({req.video_path}).",
        tag="manual_file_pick",
    )
    return True


def _fill_text_mbs(page: Page, caption: str) -> bool:
    box = first_visible(page, TEXT_BOX_SELECTORS, timeout_ms=20000)
    if box is None:
        return False
    try:
        box.scroll_into_view_if_needed(timeout=4000)
    except Exception:
        pass
    tag = box.evaluate("el => el.tagName.toLowerCase()")
    if tag == "textarea":
        box.fill(caption)
    else:
        fill_contenteditable_with_hashtags(box, caption, escape_after_tag=False)
    dismiss_autocomplete_popup(page)
    return True


def _wait_for_mbs_upload_complete(page: Page, timeout_s: int = 420) -> None:
    """Wait until MBS Reels Media progress hits 100%."""
    import re as _re
    page.wait_for_timeout(4000)
    deadline = time.monotonic() + timeout_s
    last_log = 0.0
    while time.monotonic() < deadline:
        try:
            body_txt = page.evaluate("() => document.body.innerText || ''")
        except Exception:
            body_txt = ""
        if "100%" in body_txt:
            page.wait_for_timeout(1200)
            return
        m = _re.search(r"\b(\d{1,2})%", body_txt)
        pct_str = m.group(0) if m else "processing"
        now = time.monotonic()
        if now - last_log > 15.0:
            console.print(f"[dim][Instagram MBS] Upload video berjalan ({pct_str})...[/dim]")
            last_log = now
        page.wait_for_timeout(2000)


def _is_on_mbs_share_step(page: Page, timeout_ms: int = 1200) -> bool:
    """Return True when the MBS Create reel wizard is actually on the Share step."""
    for name in ("Schedule", "Share", "Save as draft"):
        try:
            btn = page.get_by_role("button", name=name, exact=True).first
            if btn.is_visible(timeout=timeout_ms):
                return True
        except Exception:
            continue
    return first_visible(page, SCHEDULE_OPTION_SELECTORS, timeout_ms=timeout_ms) is not None


def _wait_enabled_next_mbs(page: Page, timeout_ms: int = 6000):
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    while time.monotonic() < deadline:
        try:
            nb = page.get_by_role("button", name="Next", exact=True).last
            if nb.count() > 0 and nb.is_visible(timeout=250) and not is_locator_disabled(nb):
                return nb
        except Exception:
            pass
        nb2 = first_visible(page, NEXT_BTN_SELECTORS, timeout_ms=300)
        if nb2 is not None and not is_locator_disabled(nb2):
            return nb2
        page.wait_for_timeout(300)
    return None


def _advance_mbs_to_share(page: Page, *, timeout_ms: int = 8000) -> bool:
    """Advance Create -> Edit -> Share and verify the Share step actually mounted."""
    for _ in range(4):
        if _is_on_mbs_share_step(page, timeout_ms=800):
            return True
        nb = _wait_enabled_next_mbs(page, timeout_ms=timeout_ms)
        if nb is None:
            return _is_on_mbs_share_step(page, timeout_ms=1000)
        try:
            nb.click(timeout=timeout_ms)
        except Exception:
            return _is_on_mbs_share_step(page, timeout_ms=1000)
        page.wait_for_timeout(2000)
    return _is_on_mbs_share_step(page, timeout_ms=3000)


def _set_mbs_schedule(page: Page, dt: datetime) -> tuple[bool, str]:
    """Set verified MBS Share-step Schedule fields (dd/mm/yyyy + 24h spinbutton hours/minutes)."""
    date_inp = page.locator('input[placeholder="dd/mm/yyyy"], input[placeholder*="mm/" i], input[placeholder*="yyyy" i]').first
    hr_inp = page.locator('input[role="spinbutton"][aria-label="hours"], input[aria-label*="hours" i], input[aria-label*="jam" i]').first
    mn_inp = page.locator('input[role="spinbutton"][aria-label="minutes"], input[aria-label*="minutes" i], input[aria-label*="menit" i]').first

    try:
        if not date_inp.is_visible(timeout=5000):
            return False, "Input tanggal dd/mm/yyyy tidak terlihat."
        placeholder = (date_inp.get_attribute("placeholder") or "").lower()
        target_d = dt.strftime("%m/%d/%Y") if placeholder.startswith("mm") else dt.strftime("%d/%m/%Y")
        date_inp.click()
        date_inp.press("Control+a")
        date_inp.fill(target_d)
        date_inp.press("Enter")
        page.wait_for_timeout(500)

        if not (hr_inp.is_visible(timeout=3000) and mn_inp.is_visible(timeout=3000)):
            return False, "Spinbutton hours/minutes tidak ditemukan."

        hr_inp.click()
        hr_inp.press("Control+a")
        hr_inp.type(f"{dt.hour:02d}")
        page.wait_for_timeout(300)

        mn_inp.click()
        mn_inp.press("Control+a")
        mn_inp.type(f"{dt.minute:02d}")
        mn_inp.press("Tab")
        page.wait_for_timeout(500)

        final_d = (date_inp.input_value() or "").strip()
        final_h = (hr_inp.input_value() or "").strip()
        final_m = (mn_inp.input_value() or "").strip()
        date_ok = str(dt.day) in final_d and str(dt.year) in final_d
        if date_ok:
            shown_time = f"{final_h}:{final_m}" if final_h and final_m else f"{dt.hour:02d}:{dt.minute:02d}"
            return True, f"{final_d} {shown_time}"
        return False, f"Verifikasi tanggal MBS gagal (date='{final_d}', target='{target_d}')."
    except Exception as exc:
        return False, f"Error input tanggal/jam MBS: {exc}"


class InstagramMBSUploader(BaseUploader):
    platform = "instagram"

    def start_upload_and_caption(self, page: Page, req: UploadRequest) -> UploadResult | None:
        """Open MBS Create reel, start video upload, and fill caption (non-blocking)."""
        caption = str(req.metadata["platforms"]["instagram"]["caption"]).strip()
        url = req.account.urls.get("instagram_mbs", "https://business.facebook.com/latest/home")
        ig_only = bool(req.account.platform_hints.get("instagram_only_mbs", True))
        ig_handle = str(req.account.platform_hints.get("instagram_handle", "")).strip()

        console.print(f"[cyan][Instagram MBS][/cyan] Membuka Meta Business Suite: [dim]{url}[/dim]")
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)
        check_login_or_challenge(page, req, self.platform)

        if not _enter_reels_composer(page):
            check_login_or_challenge(page, req, self.platform)
            pause_or_fail_noninteractive(
                page, req, self.platform,
                "Halaman 'Create reel' belum terbuka.",
                tag="no_create_reel",
            )

        if not ig_only:
            target_label = ig_handle or req.account.display_name
            pause_or_fail_noninteractive(
                page, req, self.platform,
                f"Pastikan HANYA akun Instagram '{target_label}' yang dicentang.",
                tag="select_ig_only",
            )

        console.print(f"[cyan][Instagram MBS][/cyan] Upload video Reel: [dim]{req.video_path.name}[/dim]")
        _pick_reel_video(page, req, self.platform)
        page.wait_for_timeout(4000)

        if _fill_text_mbs(page, caption):
            save_screenshot(page, req.logs_dir, req.account.key, self.platform, "caption_check")
            console.print("[cyan][Instagram MBS][/cyan] Caption & hashtag Reels diisi.")
        else:
            pause_or_fail_noninteractive(
                page, req, self.platform,
                "Kolom 'Caption reel' tidak ketemu otomatis.",
                tag="manual_caption",
            )

        if req.dry_run and req.mode != "schedule":
            page.wait_for_timeout(2000)
            shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "dry_run")
            return UploadResult(True, f"DRY-RUN mode={req.mode} berhenti di Create reel.", str(shot))

        return None

    def finish_to_share_and_schedule(self, page: Page, req: UploadRequest) -> UploadResult:
        """Advance to Share & fill Schedule if Next is already enabled (never blocks waiting for 100%)."""
        if not _advance_mbs_to_share(page, timeout_ms=4000):
            target_label = (
                "Next → Edit → Share → Schedule"
                if req.mode == "schedule"
                else ("Next → Edit → Share → Save as draft" if req.mode == "draft" else "Next → Edit → Share")
            )
            sched_note = f" (target: {format_date_human(req.scheduled_at)} WIB)" if (req.mode == "schedule" and req.scheduled_at) else ""
            return finish_ready_tab(
                page, req, self.platform,
                submit_label=target_label,
                summary=f"Instagram Reels upload & caption sudah jalan{sched_note}",
                schedule_info="",
                partial=True,
            )

        schedule_info = ""
        if req.mode == "schedule":
            # Tab segmented control Schedule (bukan tombol biru bawah -> .first!)
            try:
                page.get_by_role("button", name="Schedule", exact=True).first.click(timeout=8000)
            except Exception:
                click_first_visible(page, SCHEDULE_OPTION_SELECTORS, timeout_ms=6000)
            page.wait_for_timeout(1000)
            if req.scheduled_at is not None:
                ok, info = _set_mbs_schedule(page, req.scheduled_at)
                if ok:
                    schedule_info = info
                    console.print(f"[cyan][Instagram MBS][/cyan] Schedule diset otomatis: [bold]{info}[/bold]")
                else:
                    return finish_ready_tab(
                        page, req, self.platform,
                        submit_label="Set jadwal & klik Schedule",
                        summary=f"Instagram Reels di halaman Share (gagal set otomatis: {info})",
                        schedule_info="",
                        partial=True,
                    )

        if req.dry_run:
            shot = save_screenshot(page, req.logs_dir, req.account.key, self.platform, "dry_run")
            extra = f" [{schedule_info}]" if schedule_info else ""
            return UploadResult(True, f"DRY-RUN mode={req.mode}{extra} berhenti sebelum klik submit akhir.", str(shot))

        if req.mode == "draft":
            try:
                page.get_by_role("button", name="Save as draft", exact=True).first.click(timeout=6000)
                page.wait_for_timeout(800)
            except Exception:
                pass
            label = "Save as draft"
        elif req.mode == "schedule":
            label = "Schedule"
        else:
            label = "Share"

        extra = f" ({schedule_info})" if schedule_info else ""
        return finish_ready_tab(
            page, req, self.platform,
            submit_label=label,
            summary=f"Instagram Reels (MBS) mode={req.mode}{extra}",
            schedule_info=schedule_info,
        )

    def upload(self, page: Page, req: UploadRequest) -> UploadResult:
        early = self.start_upload_and_caption(page, req)
        if early is not None:
            return early
        return self.finish_to_share_and_schedule(page, req)
