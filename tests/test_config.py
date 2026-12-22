"""Unit tests for XDG path resolution and JSON config persistence."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from musicyoinker.core.config import (
    AppConfig,
    CookieSettings,
    PlaylistEntry,
    get_bin_dir,
    get_config_dir,
    get_thumbnail_cache_dir,
    load_config,
    save_config,
)


class TestConfig(unittest.TestCase):
    def test_xdg_paths_respect_env_vars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "XDG_CONFIG_HOME": f"{tmp}/cfg",
                "XDG_DATA_HOME": f"{tmp}/data",
                "XDG_CACHE_HOME": f"{tmp}/cache",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                self.assertEqual(get_config_dir(), Path(f"{tmp}/cfg/musicyoinker"))
                self.assertEqual(get_bin_dir(), Path(f"{tmp}/data/musicyoinker/bin"))
                self.assertEqual(get_thumbnail_cache_dir(), Path(f"{tmp}/cache/musicyoinker/thumbnails"))

    def test_save_and_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            original = AppConfig(
                target_dir="/media/user/Y1/Music",
                playlists=[
                    PlaylistEntry(name="Synthwave", url="https://music.youtube.com/playlist?list=PL1", enabled=True),
                    PlaylistEntry(name="Chill", url="https://music.youtube.com/playlist?list=PL2", enabled=False),
                ],
                cookies=CookieSettings(mode="browser", browser="brave", browser_profile="Default"),
                cover_resolution=600,
                mp3_bitrate_kbps=256,
                playlist_format="m3u8",
                playlist_placement="top_level",
                top_level_playlists_dir="/media/user/Y1/Playlists",
            )

            save_config(original, cfg_path)
            loaded = load_config(cfg_path)
            self.assertEqual(loaded, original)
            self.assertEqual(
                loaded.cookies.to_yt_dlp_args(),
                ["--cookies-from-browser", "brave:Default"],
            )

    def test_corrupt_and_missing_config_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            default_cfg = load_config(missing)
            self.assertEqual(default_cfg, AppConfig())
            self.assertEqual(default_cfg.mp3_bitrate_kbps, 128)
            self.assertEqual(default_cfg.cover_resolution, 600)

            corrupt = Path(tmp) / "corrupt.json"
            corrupt.write_text("{not valid json", encoding="utf-8")
            self.assertEqual(load_config(corrupt), AppConfig())

    def test_resolved_top_level_playlists_dir_default(self) -> None:
        cfg = AppConfig(target_dir="/media/user/Y1/Music")
        self.assertEqual(cfg.resolved_top_level_playlists_dir(), Path("/media/user/Y1/Playlists"))

    def test_48kbps_bitrate_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            save_config(AppConfig(mp3_bitrate_kbps=48), cfg_path)
            self.assertEqual(load_config(cfg_path).mp3_bitrate_kbps, 48)


if __name__ == "__main__":
    unittest.main()
