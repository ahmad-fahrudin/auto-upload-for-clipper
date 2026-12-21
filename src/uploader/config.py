"""Configuration loader for accounts.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from uploader import find_project_root


@dataclass
class AccountConfig:
    key: str
    display_name: str
    chrome_profile_dir: Path
    queue_dir: Path
    uploaded_dir: Path
    persona: dict[str, Any] = field(default_factory=dict)
    urls: dict[str, str] = field(default_factory=dict)
    platform_hints: dict[str, Any] = field(default_factory=dict)
    source_chrome_profile: str = ""


@dataclass
class AppConfig:
    root: Path
    defaults: dict[str, Any]
    accounts: dict[str, AccountConfig]

    @property
    def logs_dir(self) -> Path:
        p = self.root / "logs"
        p.mkdir(parents=True, exist_ok=True)
        return p


def _resolve_path(root: Path, raw: str) -> Path:
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (root / p).resolve()


def load_config(config_path: Path | None = None) -> AppConfig:
    root = find_project_root()
    path = config_path or (root / "config" / "accounts.yaml")
    if not path.exists():
        raise FileNotFoundError(f"File konfigurasi tidak ditemukan: {path}")

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    defaults = raw.get("defaults", {}) or {}
    accounts_raw = raw.get("accounts", {}) or {}

    accounts: dict[str, AccountConfig] = {}
    for key, item in accounts_raw.items():
        accounts[key] = AccountConfig(
            key=key,
            display_name=item.get("display_name", key),
            chrome_profile_dir=_resolve_path(root, item["chrome_profile_dir"]),
            queue_dir=_resolve_path(root, item["queue_dir"]),
            uploaded_dir=_resolve_path(root, item["uploaded_dir"]),
            persona=item.get("persona", {}) or {},
            urls=item.get("urls", {}) or {},
            platform_hints=item.get("platform_hints", {}) or {},
            source_chrome_profile=str(item.get("source_chrome_profile", "") or ""),
        )
    return AppConfig(root=root, defaults=defaults, accounts=accounts)
