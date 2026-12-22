"""Unit tests for playlist comparison (intersection & diff) logic."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from musicyoinker.core.compare import compare_playlist
from musicyoinker.core.config import PlaylistEntry
from musicyoinker.core.sync import PlaylistMetadata, RemoteTrack


class TestCompare(unittest.TestCase):
    def test_intersection_matches_archive_filename_artist_prefix_and_finds_diffs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            pl_dir = music_dir / "Favorites"
            pl_dir.mkdir(parents=True)

            # 1. Synced via archive.txt + matching title file.
            (pl_dir / "archive.txt").write_text("youtube id_synced\nyoutube id_missing_file\n", encoding="utf-8")
            (pl_dir / "Nightcall.mp3").write_bytes(b"1")
            # 2. Downloaded earlier without archive.txt using "Artist - Title.flac" naming.
            (pl_dir / "Kavinsky - Odd Look.flac").write_bytes(b"2")
            # 3. Local-only file not present on YouTube playlist anymore.
            (pl_dir / "Removed Track.m4a").write_bytes(b"3")

            playlist = PlaylistEntry(name="Favorites", url="https://music.youtube.com/playlist?list=PLFAV")
            remote = PlaylistMetadata(
                title="Favorites",
                tracks=[
                    RemoteTrack("id_synced", "Nightcall", "https://www.youtube.com/watch?v=id_synced"),
                    RemoteTrack("id_missing_file", "Deleted Locally", "https://www.youtube.com/watch?v=id_missing_file"),
                    RemoteTrack("id_by_name", "Odd Look", "https://www.youtube.com/watch?v=id_by_name"),
                    RemoteTrack("id_new", "Brand New Song", "https://www.youtube.com/watch?v=id_new"),
                ],
            )

            comp = compare_playlist(playlist=playlist, target_dir=music_dir, remote_meta=remote)

            self.assertEqual(comp.remote_count, 4)
            self.assertEqual(comp.local_file_count, 3)
            self.assertEqual(comp.archive_count, 2)

            # Intersection (3 items: archive+file, archive_only, filename match)
            self.assertEqual(len(comp.in_both), 3)
            sources = {item.video_id: item.match_source for item in comp.in_both}
            self.assertEqual(
                sources,
                {
                    "id_synced": "archive+file",
                    "id_missing_file": "archive_only",
                    "id_by_name": "filename",
                },
            )

            # Remote-only (1 item)
            self.assertEqual([item.video_id for item in comp.remote_only], ["id_new"])

            # Local-only (1 item)
            self.assertEqual([item.local_file.name for item in comp.local_only if item.local_file], ["Removed Track.m4a"])

    def test_compare_when_local_folder_does_not_exist_yet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            music_dir.mkdir()
            playlist = PlaylistEntry(name="NewList", url="https://music.youtube.com/playlist?list=PLNEW")
            remote = PlaylistMetadata(
                title="NewList",
                tracks=[RemoteTrack("v1", "Track 1", "https://www.youtube.com/watch?v=v1")],
            )
            comp = compare_playlist(playlist=playlist, target_dir=music_dir, remote_meta=remote)
            self.assertEqual(len(comp.in_both), 0)
            self.assertEqual(len(comp.remote_only), 1)
            self.assertEqual(len(comp.local_only), 0)

    def test_compare_matches_recovered_parenthetical_variant_titles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            pl_dir = music_dir / "ElectronicMix"
            pl_dir.mkdir(parents=True)
            (pl_dir / "archive.txt").write_text("youtube vid_demo_01\nyoutube live123\n", encoding="utf-8")
            (pl_dir / "MIDNIGHT CITY (REMIX).mp3").write_bytes(b"mp3")

            playlist = PlaylistEntry(name="ElectronicMix", url="https://music.youtube.com/playlist?list=PLDEMO")
            remote = PlaylistMetadata(
                title="ElectronicMix",
                tracks=[RemoteTrack("vid_demo_01", "Midnight City", "https://www.youtube.com/watch?v=vid_demo_01")],
            )
            comp = compare_playlist(playlist=playlist, target_dir=music_dir, remote_meta=remote)
            self.assertEqual(len(comp.in_both), 1)
            self.assertEqual(comp.in_both[0].match_source, "archive+file")
            self.assertEqual(comp.in_both[0].local_file, pl_dir / "MIDNIGHT CITY (REMIX).mp3")
            self.assertEqual(len(comp.local_only), 0)

    def test_compare_labels_duplicate_playlist_entries_clearly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            pl_dir = music_dir / "ElectronicMix"
            pl_dir.mkdir(parents=True)
            (pl_dir / "archive.txt").write_text("youtube vid_dup_01\n", encoding="utf-8")
            (pl_dir / "Sample Track.mp3").write_bytes(b"mp3")

            playlist = PlaylistEntry(name="ElectronicMix", url="https://music.youtube.com/playlist?list=PLDEMO")
            remote = PlaylistMetadata(
                title="ElectronicMix",
                tracks=[
                    RemoteTrack("vid_dup_01", "Sample Track", "https://www.youtube.com/watch?v=vid_dup_01"),
                    RemoteTrack("vid_dup_01", "Sample Track", "https://www.youtube.com/watch?v=vid_dup_01"),
                ],
            )
            comp = compare_playlist(playlist=playlist, target_dir=music_dir, remote_meta=remote)
            self.assertEqual([item.match_source for item in comp.in_both], ["archive+file", "duplicate"])

    def test_compare_supports_folder_override_for_renamed_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            renamed = music_dir / "RenamedMixFolder"
            renamed.mkdir(parents=True)
            (renamed / "Neon Horizon.mp3").write_bytes(b"mp3")

            playlist = PlaylistEntry(name="ElectronicMix", url="https://music.youtube.com/playlist?list=PLDEMO")
            remote = PlaylistMetadata(
                title="ElectronicMix",
                tracks=[RemoteTrack("id1", "Neon Horizon", "https://www.youtube.com/watch?v=id1")],
            )
            comp = compare_playlist(
                playlist=playlist,
                target_dir=music_dir,
                remote_meta=remote,
                folder_override=renamed,
            )
            self.assertEqual(comp.folder_path, renamed)
            self.assertEqual(len(comp.in_both), 1)
            self.assertEqual(comp.in_both[0].match_source, "filename")


if __name__ == "__main__":
    unittest.main()
