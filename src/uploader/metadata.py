"""Metadata loader: reads `<stem>_post.txt` (from video-clipper) or `<stem>.meta.json` directly."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from uploader import PLATFORMS, VIDEO_EXTENSIONS

HASHTAG_RE = re.compile(r"#[\w\u00C0-\u024F]+")

_SECTION_HEADER_RE = re.compile(
    r"^(JUDUL|TITLE|CAPTION|DESKRIPSI|DESCRIPTION|PINNED COMMENT|KOMENTAR TERSEMAT)\b.*:\s*$",
    re.IGNORECASE,
)


@dataclass
class ValidationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def meta_path_for(video_path: Path) -> Path:
    return video_path.with_suffix(".meta.json")


def status_path_for(video_path: Path) -> Path:
    return video_path.with_suffix(".status.json")


def transcript_path_for(video_path: Path) -> Path:
    return video_path.with_suffix(".transcript.json")


def post_txt_path_for(video_path: Path) -> Path:
    return video_path.with_name(f"{video_path.stem}_post.txt")


def find_post_txt_path(video_path: Path) -> Path | None:
    """Find `<stem>_post.txt` (default video-clipper output) or fallback `<stem>.txt`."""
    preferred = post_txt_path_for(video_path)
    if preferred.exists():
        return preferred
    alt = video_path.with_suffix(".txt")
    if alt.exists():
        return alt
    return None


def find_sidecar_paths(video_path: Path) -> list[Path]:
    """Cari semua file pendamping (_post.txt, .txt, .md, atau .json non-internal)."""
    candidates: list[Path] = []
    stem = video_path.stem
    for path in (
        video_path.with_name(f"{stem}_post.txt"),
        video_path.with_name(f"{stem}.txt"),
        video_path.with_name(f"{stem}.md"),
        video_path.with_name(f"{stem}.json"),
    ):
        if not path.exists():
            continue
        if path.name.endswith((".meta.json", ".status.json", ".transcript.json")):
            continue
        candidates.append(path)
    return candidates


def list_queue_videos(queue_dir: Path) -> list[Path]:
    if not queue_dir.exists():
        return []
    return [
        p
        for p in sorted(queue_dir.iterdir())
        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
    ]


def count_hashtags(text: str) -> int:
    return len(HASHTAG_RE.findall(text or ""))


def yt_char_len(text: str) -> int:
    """Measure string length the way YouTube counts characters (UTF-16 code units)."""
    return len((text or "").encode("utf-16-le")) // 2


def parse_post_txt(post_path: Path) -> dict[str, Any]:
    """Parse video-clipper's `<stem>_post.txt` format into unified uploader metadata."""
    raw = post_path.read_text(encoding="utf-8")
    sections: dict[str, list[str]] = {}
    current_key: str | None = None

    for line in raw.splitlines():
        m = _SECTION_HEADER_RE.match(line.strip())
        if m:
            label = m.group(1).upper()
            if label in ("JUDUL", "TITLE"):
                current_key = "title"
            elif label in ("CAPTION", "DESKRIPSI", "DESCRIPTION"):
                current_key = "caption"
            else:
                current_key = "pinned_comment"
            sections.setdefault(current_key, [])
            continue
        if current_key is not None:
            sections[current_key].append(line)

    title = "\n".join(sections.get("title", [])).strip()
    caption = "\n".join(sections.get("caption", [])).strip()
    pinned_comment = "\n".join(sections.get("pinned_comment", [])).strip()

    # Fallback jika file .txt biasa tanpa header section
    if not sections:
        plain = raw.strip()
        first_line = plain.splitlines()[0].strip() if plain else ""
        title = first_line[:100]
        caption = plain

    # Jika hanya ada CAPTION tanpa JUDUL, ambil baris pertama sebagai title fallback
    if not title and caption:
        title = caption.splitlines()[0].strip()[:100]
    # Jika hanya ada JUDUL tanpa CAPTION, gunakan title sebagai caption fallback
    if not caption and title:
        caption = title

    return {
        "source_file": post_path.name,
        "source_type": "post_txt",
        "pinned_comment": pinned_comment,
        "platforms": {
            "youtube": {
                "title": title,
                "description": "",
                "made_for_kids": False,
            },
            "tiktok": {"caption": caption},
            "instagram": {"caption": caption},
            "facebook": {"caption": caption},
        },
    }


def metadata_source_label(video_path: Path) -> str:
    """Return short source label for CLI status display."""
    post_txt = find_post_txt_path(video_path)
    mp = meta_path_for(video_path)
    if post_txt and mp.exists():
        return post_txt.name if post_txt.stat().st_mtime >= mp.stat().st_mtime else mp.name
    if post_txt:
        return "post.txt" if post_txt.name.endswith("_post.txt") else post_txt.suffix.lstrip(".")
    if mp.exists():
        return "meta.json"
    return "BELUM"


def _validate_and_normalize(
    data: dict[str, Any],
    source_name: str,
    defaults: dict[str, Any],
) -> tuple[dict[str, Any], ValidationResult]:
    yt_defaults = defaults.get("youtube", {}) or {}
    max_yt_title = int(yt_defaults.get("max_title_length", 100))
    force_empty_desc = bool(yt_defaults.get("force_empty_description", True))

    platforms = data.setdefault("platforms", {})
    errors: list[str] = []
    warnings: list[str] = []

    for plat in PLATFORMS:
        if plat not in platforms or not isinstance(platforms[plat], dict):
            errors.append(f"Bagian platforms.{plat} belum ada di {source_name}")

    yt = platforms.get("youtube")
    if isinstance(yt, dict):
        title = str(yt.get("title", "")).strip()
        yt_len = yt_char_len(title)
        if not title:
            errors.append("YouTube title kosong.")
        elif yt_len > max_yt_title:
            errors.append(
                f"YouTube title terlalu panjang: {yt_len}/{max_yt_title} karakter (UTF-16)."
            )
        yt["title"] = title
        if force_empty_desc:
            if str(yt.get("description", "")).strip():
                warnings.append("YouTube description otomatis dikosongkan sesuai aturan akun.")
            yt["description"] = ""
        yt.setdefault("made_for_kids", bool(yt_defaults.get("made_for_kids", False)))

    for plat in ("tiktok", "instagram", "facebook"):
        item = platforms.get(plat)
        if not isinstance(item, dict):
            continue
        caption = str(item.get("caption", "")).strip()
        if not caption:
            errors.append(f"{plat.capitalize()} caption kosong.")
            continue
        item["caption"] = caption
        n_tags = count_hashtags(caption)
        p_cfg = defaults.get(plat, {}) or {}
        lo = int(p_cfg.get("min_hashtags", 0))
        hi = int(p_cfg.get("max_hashtags", 99))
        if n_tags < lo or n_tags > hi:
            warnings.append(
                f"{plat.capitalize()} memiliki {n_tags} hashtag (rekomendasi: {lo}-{hi})."
            )

    return data, ValidationResult(ok=not errors, errors=errors, warnings=warnings)


def load_metadata(
    video_path: Path,
    defaults: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], ValidationResult]:
    """Load metadata directly from `<stem>_post.txt` (preferred) or `<stem>.meta.json`."""
    defaults = defaults or {}
    post_txt = find_post_txt_path(video_path)
    mp = meta_path_for(video_path)

    # Jika keduanya ada, pakai file yang paling baru diubah agar edit _post.txt langsung terbaca.
    use_post_txt = False
    if post_txt and not mp.exists():
        use_post_txt = True
    elif post_txt and mp.exists() and post_txt.stat().st_mtime >= mp.stat().st_mtime:
        use_post_txt = True

    if use_post_txt and post_txt is not None:
        data = parse_post_txt(post_txt)
        data["video_file"] = video_path.name
        return _validate_and_normalize(data, post_txt.name, defaults)

    if mp.exists():
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return {}, ValidationResult(ok=False, errors=[f"JSON tidak valid di {mp.name}: {exc}"])
        data.setdefault("source_file", mp.name)
        data.setdefault("source_type", "meta_json")
        return _validate_and_normalize(data, mp.name, defaults)

    return {}, ValidationResult(
        ok=False,
        errors=[
            f"Belum ada file teks pendamping untuk {video_path.name}. "
            f"Taruh '{post_txt_path_for(video_path).name}' (atau '{video_path.stem}.txt') di folder yang sama."
        ],
    )


def write_metadata(video_path: Path, data: dict[str, Any], force_empty_yt_desc: bool = True) -> Path:
    yt = data.get("platforms", {}).get("youtube")
    if isinstance(yt, dict) and force_empty_yt_desc:
        yt["description"] = ""
    mp = meta_path_for(video_path)
    mp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return mp
