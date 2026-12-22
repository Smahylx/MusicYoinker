"""XDG Base Directory paths and JSON configuration persistence for MusicYoinker."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from musicyoinker import __app_id__

CookieMode = Literal["none", "browser", "file"]
PlaylistFormat = Literal["m3u8", "m3u"]
PlaylistPlacement = Literal["subfolder", "top_level"]

SUPPORTED_BROWSERS: tuple[str, ...] = (
    "firefox",
    "chrome",
    "chromium",
    "brave",
    "edge",
    "vivaldi",
    "opera",
)
SUPPORTED_BITRATES: tuple[int, ...] = (48, 128, 192, 256, 320)
COVER_RESOLUTION_PRESETS: tuple[int, ...] = (300, 600, 1000)


def get_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".config"
    return root / __app_id__


def get_config_path() -> Path:
    return get_config_dir() / "config.json"


def get_data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".local" / "share"
    return root / __app_id__


def get_bin_dir() -> Path:
    return get_data_dir() / "bin"


def get_thumbnail_cache_dir() -> Path:
    """Phase 2 thumbnail cache directory following XDG specification."""
    base = os.environ.get("XDG_CACHE_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".cache"
    return root / __app_id__ / "thumbnails"


@dataclass
class PlaylistEntry:
    name: str
    url: str
    enabled: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlaylistEntry:
        return cls(
            name=str(data.get("name", "")).strip(),
            url=str(data.get("url", "")).strip(),
            enabled=bool(data.get("enabled", True)),
        )


@dataclass
class CookieSettings:
    mode: CookieMode = "none"
    browser: str = "firefox"
    browser_profile: str = ""
    cookie_file: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CookieSettings:
        raw_mode = str(data.get("mode", "none"))
        mode: CookieMode = raw_mode if raw_mode in ("none", "browser", "file") else "none"  # type: ignore[assignment]
        return cls(
            mode=mode,
            browser=str(data.get("browser", "firefox")).strip() or "firefox",
            browser_profile=str(data.get("browser_profile", "")).strip(),
            cookie_file=str(data.get("cookie_file", "")).strip(),
        )

    def to_yt_dlp_args(self) -> list[str]:
        if self.mode == "browser" and self.browser:
            spec = f"{self.browser}:{self.browser_profile}" if self.browser_profile else self.browser
            return ["--cookies-from-browser", spec]
        if self.mode == "file" and self.cookie_file:
            return ["--cookies", self.cookie_file]
        return []


@dataclass
class AppConfig:
    target_dir: str = ""
    playlists: list[PlaylistEntry] = field(default_factory=list)
    cookies: CookieSettings = field(default_factory=CookieSettings)
    cover_resolution: int = 600
    mp3_bitrate_kbps: int = 128
    playlist_format: PlaylistFormat = "m3u8"
    playlist_placement: PlaylistPlacement = "subfolder"
    top_level_playlists_dir: str = ""
    enable_search_fallback: bool = True
    link_selection: bool = True

    def resolved_top_level_playlists_dir(self, target_dir: Path | None = None) -> Path | None:
        """Resolve the top-level playlists directory (explicit override or <target>/../Playlists)."""
        if self.top_level_playlists_dir.strip():
            return Path(self.top_level_playlists_dir).expanduser()
        base = target_dir or (Path(self.target_dir).expanduser() if self.target_dir.strip() else None)
        if base is None:
            return None
        return base.parent / "Playlists"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppConfig:
        raw_playlists = data.get("playlists", [])
        playlists = [
            PlaylistEntry.from_dict(item)
            for item in raw_playlists
            if isinstance(item, dict) and item.get("url")
        ]

        raw_cookies = data.get("cookies", {})
        cookies = CookieSettings.from_dict(raw_cookies) if isinstance(raw_cookies, dict) else CookieSettings()

        try:
            cover_res = int(data.get("cover_resolution", 600))
        except (TypeError, ValueError):
            cover_res = 600
        cover_res = max(64, min(cover_res, 4096))

        try:
            bitrate = int(data.get("mp3_bitrate_kbps", 128))
        except (TypeError, ValueError):
            bitrate = 128
        if bitrate not in SUPPORTED_BITRATES:
            bitrate = 128

        raw_fmt = str(data.get("playlist_format", "m3u8"))
        playlist_format: PlaylistFormat = "m3u" if raw_fmt == "m3u" else "m3u8"

        raw_placement = str(data.get("playlist_placement", "subfolder"))
        playlist_placement: PlaylistPlacement = "top_level" if raw_placement == "top_level" else "subfolder"

        return cls(
            target_dir=str(data.get("target_dir", "")).strip(),
            playlists=playlists,
            cookies=cookies,
            cover_resolution=cover_res,
            mp3_bitrate_kbps=bitrate,
            playlist_format=playlist_format,
            playlist_placement=playlist_placement,
            top_level_playlists_dir=str(data.get("top_level_playlists_dir", "")).strip(),
            enable_search_fallback=bool(data.get("enable_search_fallback", True)),
            link_selection=bool(data.get("link_selection", True)),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_config(path: Path | None = None) -> AppConfig:
    config_path = path or get_config_path()
    if not config_path.exists():
        return AppConfig()
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return AppConfig()
        return AppConfig.from_dict(raw)
    except (OSError, json.JSONDecodeError):
        return AppConfig()


def save_config(config: AppConfig, path: Path | None = None) -> Path:
    config_path = path or get_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(config.to_dict(), indent=2, ensure_ascii=False) + "\n"

    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=config_path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, config_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return config_path
