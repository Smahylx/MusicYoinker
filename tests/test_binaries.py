"""Unit tests for managed-only yt-dlp, LGPL ffmpeg, and Deno resolution & version readouts."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from musicyoinker.core.binaries import (
    BinaryStatus,
    clean_subprocess_env,
    fetch_latest_versions,
    parse_deno_version,
    parse_ffmpeg_version,
    resolve_ffmpeg,
    resolve_js_runtime,
    resolve_yt_dlp,
)


def _make_exec(path: Path) -> Path:
    path.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    os.chmod(path, 0o755)
    return path


class TestBinaries(unittest.TestCase):
    def test_resolvers_ignore_system_binaries_and_only_use_managed_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            managed_dir = tmp_path / "bin"
            managed_dir.mkdir()
            fake_sys = _make_exec(tmp_path / "sys_bin")

            # Even if system PATH has binaries, missing managed dir entries must report missing.
            with mock.patch("shutil.which", return_value=str(fake_sys)):
                self.assertFalse(resolve_yt_dlp(bin_dir=managed_dir).available)
                self.assertFalse(resolve_ffmpeg(bin_dir=managed_dir).available)
                self.assertFalse(resolve_js_runtime(bin_dir=managed_dir).available)

            # Once installed in managed bin_dir, all three resolve as managed.
            m_yt = _make_exec(managed_dir / "yt-dlp")
            m_ff = _make_exec(managed_dir / "ffmpeg")
            m_dn = _make_exec(managed_dir / "deno")

            yt = resolve_yt_dlp(bin_dir=managed_dir)
            ff = resolve_ffmpeg(bin_dir=managed_dir)
            dn = resolve_js_runtime(bin_dir=managed_dir)

            self.assertEqual((yt.source, yt.path), ("managed", m_yt))
            self.assertEqual((ff.source, ff.path), ("managed", m_ff))
            self.assertEqual((dn.source, dn.path), ("managed", m_dn))
            self.assertEqual(dn.to_yt_dlp_js_runtime_arg(), f"deno:{m_dn}")

    def test_version_parsers_and_status_readout_hide_paths(self) -> None:
        self.assertEqual(parse_ffmpeg_version("ffmpeg version N-118234-gabcdef Copyright (c)"), "N-118234-gabcdef")
        self.assertEqual(parse_deno_version("deno 2.6.1 (stable, release, x86_64-unknown-linux-gnu)"), "2.6.1")

        outdated = BinaryStatus(
            name="yt-dlp",
            path=Path("/home/user/.local/share/musicyoinker/bin/yt-dlp"),
            source="managed",
            version="2026.10.21",
            latest_version="2026.12.10",
        )
        self.assertTrue(outdated.update_available)
        text = outdated.format_status_text()
        self.assertIn("2026.10.21", text)
        self.assertIn("2026.12.10", text)
        self.assertIn("Update available", text)
        self.assertNotIn("/home/user", text)

        current = BinaryStatus(
            name="deno",
            path=Path("/home/user/.local/share/musicyoinker/bin/deno"),
            source="managed",
            version="2.6.1",
            latest_version="2.6.1",
        )
        self.assertFalse(current.update_available)
        self.assertIn("Up to date", current.format_status_text())

    def test_fetch_latest_versions_parses_github_payloads(self) -> None:
        def fake_fetch(url: str, timeout: int = 10):
            if "yt-dlp/yt-dlp" in url:
                return {"tag_name": "2026.12.10"}
            if "FFmpeg-Builds" in url:
                return {
                    "assets": [
                        {"name": "ffmpeg-master-latest-linux64-lgpl.tar.xz", "updated_at": "2026-12-11T08:00:00Z"},
                        {"name": "ffmpeg-master-latest-linuxarm64-lgpl.tar.xz", "updated_at": "2026-12-11T08:00:00Z"},
                    ]
                }
            if "denoland/deno" in url:
                return {"tag_name": "v2.6.1"}
            return {}

        with mock.patch("musicyoinker.core.binaries._fetch_github_json", side_effect=fake_fetch):
            latest = fetch_latest_versions()
        self.assertEqual(latest, {"yt_dlp": "2026.12.10", "ffmpeg": "2026-12-11", "deno": "2.6.1"})

    def test_clean_subprocess_env_strips_pyinstaller_paths_when_frozen(self) -> None:
        fake_env = {
            "PATH": "/usr/bin",
            "LD_LIBRARY_PATH": "/tmp/_MEI12345",
            "LD_LIBRARY_PATH_ORIG": "/usr/lib64",
            "PYTHONHOME": "/tmp/_MEI12345",
            "PYTHONPATH": "/tmp/_MEI12345",
            "QT_PLUGIN_PATH": "/tmp/_MEI12345/PySide6/Qt/plugins",
            "QML2_IMPORT_PATH": "/tmp/_MEI12345/PySide6/Qt/qml",
            "_MEIPASS2": "/tmp/_MEI12345",
        }
        with (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.dict(os.environ, fake_env, clear=True),
        ):
            cleaned = clean_subprocess_env()
        self.assertEqual(cleaned["LD_LIBRARY_PATH"], "/usr/lib64")
        self.assertNotIn("PYTHONHOME", cleaned)
        self.assertNotIn("PYTHONPATH", cleaned)
        self.assertNotIn("QT_PLUGIN_PATH", cleaned)
        self.assertNotIn("QML2_IMPORT_PATH", cleaned)
        self.assertNotIn("_MEIPASS2", cleaned)

        fake_env_no_orig = {"PATH": "/usr/bin", "LD_LIBRARY_PATH": "/tmp/_MEI12345"}
        with (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.dict(os.environ, fake_env_no_orig, clear=True),
        ):
            cleaned_no_orig = clean_subprocess_env()
        self.assertNotIn("LD_LIBRARY_PATH", cleaned_no_orig)


if __name__ == "__main__":
    unittest.main()
