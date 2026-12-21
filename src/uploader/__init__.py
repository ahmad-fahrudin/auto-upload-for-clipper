"""Hybrid Python + Playwright auto-uploader for clipper videos."""

from pathlib import Path

__version__ = "0.1.0"

PLATFORMS = ("youtube", "tiktok", "instagram", "facebook")
VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm")


def find_project_root() -> Path:
    return Path(__file__).resolve().parents[2]
