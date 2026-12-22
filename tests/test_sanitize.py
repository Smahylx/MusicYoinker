"""Unit tests for filename sanitization, collision handling, and artist cleanup."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from musicyoinker.core.sanitize import clean_artist_name, resolve_track_path, sanitize_filename


class TestSanitize(unittest.TestCase):
    def test_drops_colon_and_fat32_forbidden_chars(self) -> None:
        raw = 'Track 1: Live <Remix> "Deluxe" / Part \\ 2 | Best? *Ever*...'
        sanitized = sanitize_filename(raw)
        self.assertNotIn(":", sanitized)
        for bad in '<>:"/\\|?*':
            self.assertNotIn(bad, sanitized)
        self.assertEqual(sanitized, "Track 1 Live Remix Deluxe Part 2 Best Ever")

    def test_windows_reserved_names_and_empty_fallback(self) -> None:
        self.assertEqual(sanitize_filename("CON"), "CON_")
        self.assertEqual(sanitize_filename("nul"), "nul_")
        self.assertEqual(sanitize_filename("   :::...   "), "Untitled")

    def test_title_collision_appends_video_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            first = resolve_track_path(folder, "Intro: Chapter 1", "abc123XYZ")
            self.assertEqual(first.name, "Intro Chapter 1.mp3")
            first.write_bytes(b"mp3")

            # Case-insensitive collision should also trigger [video_id] suffix for FAT32 safety.
            second = resolve_track_path(folder, "intro: chapter 1", "zzz999YYY")
            self.assertEqual(second.name, "intro chapter 1 [zzz999YYY].mp3")

    def test_clean_artist_strips_topic_suffix(self) -> None:
        self.assertEqual(clean_artist_name("Daft Punk - Topic"), "Daft Punk")
        self.assertEqual(clean_artist_name(None, "Perturbator - topic "), "Perturbator")
        self.assertEqual(clean_artist_name("Carpenter Brut", "Carpenter Brut - Topic"), "Carpenter Brut")
        self.assertEqual(clean_artist_name("", ""), "")


if __name__ == "__main__":
    unittest.main()
