"""Per-platform upload status tracker & auto-archiving."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from uploader import PLATFORMS
from uploader.metadata import (
    find_sidecar_paths,
    meta_path_for,
    status_path_for,
    transcript_path_for,
)


def load_status(video_path: Path) -> dict[str, Any]:
    sp = status_path_for(video_path)
    if not sp.exists():
        return {
            "video_file": video_path.name,
            "platforms": {p: {"state": "pending"} for p in PLATFORMS},
        }
    try:
        data = json.loads(sp.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        data = {"video_file": video_path.name, "platforms": {}}
    plats = data.setdefault("platforms", {})
    for p in PLATFORMS:
        plats.setdefault(p, {"state": "pending"})
    return data


def save_status(video_path: Path, status: dict[str, Any]) -> Path:
    sp = status_path_for(video_path)
    sp.write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return sp


def mark_platform_result(
    video_path: Path,
    platform: str,
    state: str,
    *,
    mode: str,
    scheduled_at: str | None = None,
    detail: str = "",
    screenshot: str | None = None,
) -> dict[str, Any]:
    status = load_status(video_path)
    entry: dict[str, Any] = {
        "state": state,
        "mode": mode,
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    if scheduled_at:
        entry["scheduled_at"] = scheduled_at
    if detail:
        entry["detail"] = detail
    if screenshot:
        entry["screenshot"] = screenshot
    status["platforms"][platform] = entry
    save_status(video_path, status)
    return status


def all_platforms_done(video_path: Path, platforms: tuple[str, ...] = PLATFORMS) -> bool:
    status = load_status(video_path)
    return all(status["platforms"].get(p, {}).get("state") == "done" for p in platforms)


def archive_video(
    video_path: Path,
    uploaded_root: Path,
) -> Path:
    """Move video + companion files directly to uploaded/<akun>/<YYYY-MM-DD>/."""
    day_dir = uploaded_root / datetime.now().strftime("%Y-%m-%d")
    day_dir.mkdir(parents=True, exist_ok=True)

    files_to_move: list[Path] = [video_path]
    for extra in (
        meta_path_for(video_path),
        status_path_for(video_path),
        transcript_path_for(video_path),
        *find_sidecar_paths(video_path),
    ):
        if extra.exists() and extra not in files_to_move:
            files_to_move.append(extra)

    for src in files_to_move:
        dest = day_dir / src.name
        if dest.exists():
            stamp = datetime.now().strftime("%H%M%S")
            dest = day_dir / f"{src.stem}_{stamp}{src.suffix}"
        shutil.move(str(src), str(dest))

    return day_dir


def archive_if_complete(
    video_path: Path,
    uploaded_root: Path,
    *,
    required_platforms: tuple[str, ...] = PLATFORMS,
) -> Path | None:
    """Move video + companion files to uploaded/<akun>/<YYYY-MM-DD>/ if all platforms done."""
    if not all_platforms_done(video_path, required_platforms):
        return None
    return archive_video(video_path, uploaded_root)
