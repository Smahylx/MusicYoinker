"""Unit tests for scanning player directories and reading/writing archive.txt."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from musicyoinker.core.scanner import (
    append_archive_entry,
    read_archive_video_ids,
    remove_archive_video_ids,
    scan_player_directory,
)


class TestScanner(unittest.TestCase):
    def test_archive_read_and_append(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "archive.txt"
            archive.write_text("youtube id1\nyoutube id2", encoding="utf-8")  # no trailing newline
            append_archive_entry(archive, "id3")

            ids = read_archive_video_ids(archive)
            self.assertEqual(ids, {"id1", "id2", "id3"})

            removed = remove_archive_video_ids(archive, {"id2", "missing_id"})
            self.assertEqual(removed, 1)
            self.assertEqual(read_archive_video_ids(archive), {"id1", "id3"})

    def test_scan_player_directory_detects_archive_mp3s_and_playlists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            music = root / "Music"
            playlists = root / "Playlists"
            (music / "Favorites").mkdir(parents=True)
            (music / "Unsynced").mkdir(parents=True)
            (music / ".hidden").mkdir(parents=True)
            playlists.mkdir(parents=True)

            (music / "Favorites" / "archive.txt").write_text("youtube a1\nyoutube a2\n", encoding="utf-8")
            (music / "Favorites" / "Track1.mp3").write_bytes(b"1")
            (music / "Favorites" / "Track2.flac").write_bytes(b"2")
            (music / "Favorites" / "Track3.m4a").write_bytes(b"3")
            (music / "Favorites" / "cover.jpg").write_bytes(b"img")
            (playlists / "Favorites.m3u8").write_text("#EXTM3U\n", encoding="utf-8")

            (music / "Unsynced" / "Manual.opus").write_bytes(b"4")
            (music / "Unsynced" / "Notes.txt").write_text("ignore", encoding="utf-8")

            results = scan_player_directory(music, top_level_playlists_dir=playlists)
            self.assertEqual([r.name for r in results], ["Favorites", "Unsynced"])

            fav = results[0]
            self.assertTrue(fav.has_archive)
            self.assertEqual(fav.archive_count, 2)
            self.assertEqual(fav.audio_count, 3)
            self.assertEqual(fav.mp3_count, 1)
            self.assertEqual(fav.playlist_file, playlists / "Favorites.m3u8")

            unsynced = results[1]
            self.assertFalse(unsynced.has_archive)
            self.assertEqual(unsynced.audio_count, 1)
            self.assertEqual(unsynced.mp3_count, 0)
            self.assertIsNone(unsynced.playlist_file)


if __name__ == "__main__":
    unittest.main()
