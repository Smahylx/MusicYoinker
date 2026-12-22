"""Unit tests for M3U/M3U8 playlist generation, placement toggle, and auto-migration."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from musicyoinker.core.playlists import (
    detect_and_migrate_playlists,
    generate_playlist_file,
    resolve_playlist_file_path,
)


class TestPlaylists(unittest.TestCase):
    def test_generate_and_roundtrip_migration_between_subfolder_and_top_level(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            player_root = Path(tmp) / "Y1"
            music_dir = player_root / "Music"
            rock_dir = music_dir / "Rock"
            rock_dir.mkdir(parents=True)
            t1 = rock_dir / "Alpha.mp3"
            t2 = rock_dir / "Beta.flac"
            t1.write_bytes(b"a")
            t2.write_bytes(b"b")
            (rock_dir / "archive.txt").write_text("youtube id1\n", encoding="utf-8")
            (rock_dir / "cover.jpg").write_bytes(b"img")

            # 1. Generate in subfolder mode.
            sub_m3u = resolve_playlist_file_path(music_dir, "Rock", "subfolder", "m3u8")
            generate_playlist_file(rock_dir, sub_m3u)
            self.assertTrue(sub_m3u.is_file())
            self.assertEqual(
                sub_m3u.read_text(encoding="utf-8").splitlines(),
                ["#EXTM3U", "Alpha.mp3", "Beta.flac"],
            )

            # 2. Toggle to top-level (<Music>/../Playlists/Rock.m3u8) -> auto-move & rewrite relative paths.
            mig1 = detect_and_migrate_playlists(
                target_dir=music_dir,
                old_placement="subfolder",
                new_placement="top_level",
                fmt="m3u8",
            )
            self.assertEqual(len(mig1.moved), 1)
            self.assertEqual(mig1.errors, [])
            self.assertFalse(sub_m3u.exists())

            top_m3u = player_root / "Playlists" / "Rock.m3u8"
            self.assertTrue(top_m3u.is_file())
            top_lines = top_m3u.read_text(encoding="utf-8").splitlines()
            self.assertEqual(
                top_lines,
                ["#EXTM3U", "../Music/Rock/Alpha.mp3", "../Music/Rock/Beta.flac"],
            )
            # Verify rewritten relative paths resolve back to exact audio files.
            self.assertEqual((top_m3u.parent / top_lines[1]).resolve(), t1.resolve())
            self.assertEqual((top_m3u.parent / top_lines[2]).resolve(), t2.resolve())

            # 3. Toggle back to subfolder AND switch format to .m3u.
            mig2 = detect_and_migrate_playlists(
                target_dir=music_dir,
                old_placement="top_level",
                new_placement="subfolder",
                fmt="m3u",
            )
            self.assertEqual(len(mig2.moved), 1)
            self.assertFalse(top_m3u.exists())

            sub_m3u_plain = rock_dir / "Rock.m3u"
            self.assertTrue(sub_m3u_plain.is_file())
            self.assertEqual(
                sub_m3u_plain.read_text(encoding="utf-8").splitlines(),
                ["#EXTM3U", "Alpha.mp3", "Beta.flac"],
            )

    def test_generate_playlist_includes_nested_subfolders_and_ignores_hidden(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            player_root = Path(tmp) / "Y1"
            music_dir = player_root / "Music"
            custom_dir = music_dir / "Custom"
            nested_dir = custom_dir / "CD1"
            hidden_dir = custom_dir / ".Trash"
            nested_dir.mkdir(parents=True)
            hidden_dir.mkdir(parents=True)

            (custom_dir / "RootTrack.mp3").write_bytes(b"1")
            (nested_dir / "NestedTrack.flac").write_bytes(b"2")
            (custom_dir / ".hidden.mp3").write_bytes(b"3")
            (hidden_dir / "Trashed.mp3").write_bytes(b"4")

            top_m3u = resolve_playlist_file_path(music_dir, "Custom", "top_level", "m3u8")
            generate_playlist_file(custom_dir, top_m3u)
            self.assertEqual(
                top_m3u.read_text(encoding="utf-8").splitlines(),
                [
                    "#EXTM3U",
                    "../Music/Custom/CD1/NestedTrack.flac",
                    "../Music/Custom/RootTrack.mp3",
                ],
            )


if __name__ == "__main__":
    unittest.main()
