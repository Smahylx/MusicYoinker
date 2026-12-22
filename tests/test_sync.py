"""End-to-end tests for the staged playlist sync engine (mocked yt-dlp, real ffmpeg/Pillow/mutagen)."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from mutagen.id3 import ID3
from PIL import Image

from musicyoinker.core.config import AppConfig, CookieSettings, PlaylistEntry
from musicyoinker.core.sync import (
    PlaylistMetadata,
    RemoteTrack,
    SyncCanceledError,
    SyncEtaTracker,
    _run_cancellable,
    find_verified_search_match,
    format_duration,
    sync_playlist,
)


def _make_real_mp3(dest: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise unittest.SkipTest("ffmpeg not installed")
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t",
            "0.2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            str(dest),
        ],
        check=True,
        capture_output=True,
    )


class TestSyncEngine(unittest.TestCase):
    def test_sync_handles_collisions_tagging_archive_and_incremental_skip(self) -> None:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            self.skipTest("ffmpeg not installed")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Y1"
            music_dir = root / "Music"
            music_dir.mkdir(parents=True)

            config = AppConfig(
                target_dir=str(music_dir),
                cover_resolution=600,
                mp3_bitrate_kbps=128,
                playlist_format="m3u8",
                playlist_placement="subfolder",
            )
            playlist = PlaylistEntry(name="Synth: Mix", url="https://music.youtube.com/playlist?list=PLTEST")

            fake_meta = PlaylistMetadata(
                title="Synth: Mix",
                tracks=[
                    RemoteTrack("vid001", "Sunset: Drive", "https://www.youtube.com/watch?v=vid001", "Artist One - Topic"),
                    # Second track has the exact same title to exercise [video_id] collision suffixing.
                    RemoteTrack("vid002", "Sunset: Drive", "https://www.youtube.com/watch?v=vid002", "Artist Two - Topic"),
                ],
            )

            download_calls: list[str] = []

            def fake_run_cancellable(cmd: list[str], cancel_event=None, timeout=None):
                self.assertIn("--force-ipv4", cmd)
                self.assertIn("--download-archive", cmd)
                self.assertIn("--no-write-playlist-metafiles", cmd)
                self.assertIn("--remote-components", cmd)
                self.assertIn("ejs:github", cmd)
                arch_idx = cmd.index("--download-archive") + 1
                staged_archive = Path(cmd[arch_idx])

                out_idx = cmd.index("-o") + 1
                staging_dir = Path(cmd[out_idx]).parent
                self.assertEqual(staged_archive.parent, staging_dir)

                url = cmd[-1]
                vid = url.split("v=")[-1]
                download_calls.append(vid)

                _make_real_mp3(staging_dir / "track.mp3")
                Image.new("RGB", (1000, 600), (15, 180, 90)).save(staging_dir / "track.webp", format="WEBP")
                info = {
                    "id": vid,
                    "extractor_key": "Youtube",
                    "title": "Sunset: Drive",
                    "uploader": "Artist One - Topic" if vid == "vid001" else "Artist Two - Topic",
                    "release_year": 2024,
                }
                (staging_dir / "track.info.json").write_text(json.dumps(info), encoding="utf-8")
                # Simulate yt-dlp natively appending its canonical archive line.
                with staged_archive.open("a", encoding="utf-8") as handle:
                    handle.write(f"youtube {vid}\n")
                return 0, "", ""

            with (
                mock.patch("musicyoinker.core.sync.fetch_playlist_metadata", return_value=fake_meta),
                mock.patch("musicyoinker.core.sync._run_cancellable", side_effect=fake_run_cancellable),
            ):
                progress_messages: list[str] = []
                res1 = sync_playlist(
                    playlist=playlist,
                    config=config,
                    yt_dlp_path=Path("/usr/bin/yt-dlp"),
                    ffmpeg_path=Path(ffmpeg_bin),
                    progress_cb=lambda cur, tot, msg: progress_messages.append(msg),
                )

                self.assertEqual(res1.downloaded, 2)
                self.assertTrue(any("remaining)" in msg for msg in progress_messages))
                self.assertEqual(res1.skipped_archived, 0)
                self.assertEqual(res1.failed, [])
                self.assertEqual(res1.folder_path.name, "Synth Mix")

                f1 = res1.folder_path / "Sunset Drive.mp3"
                f2 = res1.folder_path / "Sunset Drive [vid002].mp3"
                self.assertTrue(f1.is_file())
                self.assertTrue(f2.is_file())

                # Verify native ID3v2.3 tags + stripped "- Topic" + embedded cover art.
                tags1 = ID3(f1)
                self.assertEqual(tags1.version, (2, 3, 0))
                self.assertEqual(str(tags1["TPE1"]), "Artist One")
                self.assertEqual(str(tags1["TIT2"]), "Sunset: Drive")
                self.assertEqual(len(tags1.getall("APIC")), 1)

                # Verify archive.txt and .m3u8 generated cleanly.
                archive_lines = (res1.folder_path / "archive.txt").read_text(encoding="utf-8").splitlines()
                self.assertEqual(archive_lines, ["youtube vid001", "youtube vid002"])
                self.assertIsNotNone(res1.playlist_file)
                assert res1.playlist_file is not None
                self.assertEqual(
                    res1.playlist_file.read_text(encoding="utf-8").splitlines(),
                    ["#EXTM3U", "Sunset Drive.mp3", "Sunset Drive [vid002].mp3"],
                )

                # Second sync should skip both tracks via archive.txt without invoking downloads.
                download_calls.clear()
                res2 = sync_playlist(
                    playlist=playlist,
                    config=config,
                    yt_dlp_path=Path("/usr/bin/yt-dlp"),
                    ffmpeg_path=Path(ffmpeg_bin),
                )
                self.assertEqual(res2.downloaded, 0)
                self.assertEqual(res2.skipped_archived, 2)
                self.assertEqual(download_calls, [])

    def test_sync_respects_cancel_event_cleanly(self) -> None:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            self.skipTest("ffmpeg not installed")

        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            music_dir.mkdir()
            config = AppConfig(target_dir=str(music_dir))
            playlist = PlaylistEntry(name="CancelTest", url="https://music.youtube.com/playlist?list=PLCANCEL")
            fake_meta = PlaylistMetadata(
                title="CancelTest",
                tracks=[RemoteTrack("vid999", "NeverDownloaded", "https://www.youtube.com/watch?v=vid999")],
            )
            cancel = threading.Event()
            cancel.set()

            with mock.patch("musicyoinker.core.sync.fetch_playlist_metadata", return_value=fake_meta):
                res = sync_playlist(
                    playlist=playlist,
                    config=config,
                    yt_dlp_path=Path("/usr/bin/yt-dlp"),
                    ffmpeg_path=Path(ffmpeg_bin),
                    cancel_event=cancel,
                )
            self.assertTrue(res.canceled)
            self.assertEqual(res.downloaded, 0)

    def test_failed_move_does_not_commit_staged_archive_and_ytdlp_archive_skip_is_handled(self) -> None:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            self.skipTest("ffmpeg not installed")

        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            music_dir.mkdir()
            config = AppConfig(target_dir=str(music_dir))
            playlist = PlaylistEntry(name="Atomicity", url="https://music.youtube.com/playlist?list=PLATOMIC")
            fake_meta = PlaylistMetadata(
                title="Atomicity",
                tracks=[
                    RemoteTrack("vid_fail_move", "Unplugged Track", "https://www.youtube.com/watch?v=vid_fail_move"),
                    RemoteTrack("vid_legacy", "Legacy Archived", "https://www.youtube.com/watch?v=vid_legacy"),
                ],
            )

            def fake_run(cmd: list[str], cancel_event=None):
                staged_archive = Path(cmd[cmd.index("--download-archive") + 1])
                staging_dir = Path(cmd[cmd.index("-o") + 1]).parent
                vid = cmd[-1].split("v=")[-1]
                if vid == "vid_legacy":
                    return 0, "[download] vid_legacy: has already been recorded in the archive\n", ""
                _make_real_mp3(staging_dir / "track.mp3")
                (staging_dir / "track.info.json").write_text(
                    json.dumps({"id": vid, "title": "Unplugged Track", "extractor_key": "Youtube"}),
                    encoding="utf-8",
                )
                # yt-dlp writes to the staged archive before move happens.
                with staged_archive.open("a", encoding="utf-8") as handle:
                    handle.write(f"youtube {vid}\n")
                return 0, "", ""

            with (
                mock.patch("musicyoinker.core.sync.fetch_playlist_metadata", return_value=fake_meta),
                mock.patch("musicyoinker.core.sync._run_cancellable", side_effect=fake_run),
                mock.patch("musicyoinker.core.sync.shutil.move", side_effect=OSError("Device disconnected")),
            ):
                res = sync_playlist(
                    playlist=playlist,
                    config=config,
                    yt_dlp_path=Path("/usr/bin/yt-dlp"),
                    ffmpeg_path=Path(ffmpeg_bin),
                )

            self.assertEqual(res.downloaded, 0)
            self.assertEqual(res.skipped_archived, 1)
            self.assertEqual(len(res.failed), 1)
            # Player archive.txt must NOT contain vid_fail_move because shutil.move failed.
            player_archive = res.folder_path / "archive.txt"
            self.assertFalse(player_archive.exists())

    def test_eta_tracker_and_duration_formatting(self) -> None:
        self.assertEqual(format_duration(42.4), "42s")
        self.assertEqual(format_duration(125), "2m 5s")
        self.assertEqual(format_duration(3720), "1h 2m")

        tracker = SyncEtaTracker(alpha=0.5)
        self.assertIsNone(tracker.estimate_remaining(5))
        self.assertEqual(tracker.format_remaining(5), "")

        tracker.record_track(10.0)
        self.assertAlmostEqual(tracker.estimate_remaining(4) or 0.0, 40.0)
        self.assertEqual(tracker.format_remaining(4), "~40s remaining")

        tracker.record_track(20.0)  # EMA with alpha=0.5 -> 15.0s/track
        self.assertAlmostEqual(tracker.estimate_remaining(10) or 0.0, 150.0)
        self.assertEqual(tracker.format_remaining(10), "~2m 30s remaining")
        self.assertEqual(tracker.format_remaining(0), "")

    def test_fallback_retries_recover_from_tv_downgraded_and_cookie_failures(self) -> None:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            self.skipTest("ffmpeg not installed")

        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            music_dir.mkdir()
            config = AppConfig(
                target_dir=str(music_dir),
                cookies=CookieSettings(mode="browser", browser="brave"),
            )
            playlist = PlaylistEntry(name="ElectronicMix", url="https://music.youtube.com/playlist?list=PLDEMO")
            fake_meta = PlaylistMetadata(
                title="ElectronicMix",
                tracks=[
                    RemoteTrack("vid_web_fix", "Solar Drift", "https://www.youtube.com/watch?v=vid_web_fix"),
                    RemoteTrack("vid_nocookie_fix", "Public Track", "https://www.youtube.com/watch?v=vid_nocookie_fix"),
                ],
            )

            seen_cmds: list[list[str]] = []

            def fake_run(cmd: list[str], cancel_event=None):
                seen_cmds.append(list(cmd))
                staged_archive = Path(cmd[cmd.index("--download-archive") + 1])
                staging_dir = Path(cmd[cmd.index("-o") + 1]).parent
                vid = cmd[-1].split("v=")[-1]
                has_web_fallback = "youtube:player_client=web" in cmd
                has_cookies = "--cookies-from-browser" in cmd

                # Track 1 fails on default & music.youtube.com, succeeds on single web client fallback.
                if vid == "vid_web_fix" and not has_web_fallback:
                    return 1, "", "ERROR: [youtube] vid_web_fix: Video unavailable."
                # Track 2 fails whenever cookies are passed, succeeds on cookie-less fallback.
                if vid == "vid_nocookie_fix" and has_cookies:
                    return 1, "", "ERROR: [youtube] vid_nocookie_fix: Video unavailable."

                _make_real_mp3(staging_dir / "track.mp3")
                (staging_dir / "track.info.json").write_text(
                    json.dumps({"id": vid, "title": "Recovered " + vid, "extractor_key": "Youtube"}),
                    encoding="utf-8",
                )
                with staged_archive.open("a", encoding="utf-8") as handle:
                    handle.write(f"youtube {vid}\n")
                return 0, "", ""

            with (
                mock.patch("musicyoinker.core.sync.fetch_playlist_metadata", return_value=fake_meta),
                mock.patch("musicyoinker.core.sync._run_cancellable", side_effect=fake_run),
            ):
                res = sync_playlist(
                    playlist=playlist,
                    config=config,
                    yt_dlp_path=Path("/usr/bin/yt-dlp"),
                    ffmpeg_path=Path(ffmpeg_bin),
                    retry_delay_seconds=0.0,
                )

            self.assertEqual(res.downloaded, 2)
            self.assertEqual(res.failed, [])
            # 3 attempts for vid_web_fix (default, ytm, web) + 4 attempts for vid_nocookie_fix = 7 calls total.
            self.assertEqual(len(seen_cmds), 7)
            # Final attempt for vid_nocookie_fix had no --cookies-from-browser flag.
            self.assertNotIn("--cookies-from-browser", seen_cmds[-1])

    def test_find_verified_search_match_strict_validation(self) -> None:
        orig = RemoteTrack(
            video_id="vid_dead_01",
            title="Neon Horizon",
            url="https://www.youtube.com/watch?v=vid_dead_01",
            uploader="SampleArtist - Topic",
            duration=150.0,
        )

        # Rejects: slowed+reverb, 1 hour loop, wrong artist, wrong duration, missing title words, same dead ID.
        bad_candidates = [
            RemoteTrack("vid_dead_01", "Neon Horizon", "https://www.youtube.com/watch?v=vid_dead_01", "SampleArtist - Topic", 150.0),
            RemoteTrack("bad_slowed", "SampleArtist - Neon Horizon (Slowed + Reverb)", "https://www.youtube.com/watch?v=bad_slowed", "Slowed Channel", 152.0),
            RemoteTrack("bad_loop", "SampleArtist - Neon Horizon (1 Hour)", "https://www.youtube.com/watch?v=bad_loop", "SampleArtist", 3600.0),
            RemoteTrack("bad_artist", "Neon Horizon", "https://www.youtube.com/watch?v=bad_artist", "Some Random DJ", 150.0),
            RemoteTrack("bad_dur", "SampleArtist - Neon Horizon", "https://www.youtube.com/watch?v=bad_dur", "SampleArtist", 40.0),
            RemoteTrack("bad_title", "SampleArtist - Different Track", "https://www.youtube.com/watch?v=bad_title", "SampleArtist - Topic", 150.0),
        ]
        self.assertIsNone(find_verified_search_match(orig, bad_candidates))

        # Accepts exact verified match and prefers official Topic channel over re-upload.
        good_reupload = RemoteTrack("good_reup", "SampleArtist - Neon Horizon (Club Edit)", "https://www.youtube.com/watch?v=good_reup", "Music Archive", 151.0)
        good_topic = RemoteTrack("vid_match_02", "Neon Horizon", "https://www.youtube.com/watch?v=vid_match_02", "SampleArtist - Topic", 150.0)
        best = find_verified_search_match(orig, [*bad_candidates, good_reupload, good_topic])
        self.assertIsNotNone(best)
        assert best is not None
        self.assertEqual(best.video_id, "vid_match_02")

    def test_verified_search_fallback_downloads_verified_and_rejects_unverified(self) -> None:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            self.skipTest("ffmpeg not installed")

        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            music_dir.mkdir()
            config = AppConfig(target_dir=str(music_dir), enable_search_fallback=True)
            playlist = PlaylistEntry(name="ElectronicMix", url="https://music.youtube.com/playlist?list=PLDEMO")
            fake_meta = PlaylistMetadata(
                title="ElectronicMix",
                tracks=[
                    RemoteTrack("dead_good", "Neon Horizon", "https://www.youtube.com/watch?v=dead_good", "SampleArtist - Topic", 150.0),
                    RemoteTrack("dead_nomatch", "Midnight City", "https://www.youtube.com/watch?v=dead_nomatch", "Demo Artist - Topic", 180.0),
                ],
            )

            def fake_fetch(url: str, yt_dlp_path: Path, cookies=None, timeout: int = 60, cancel_event=None):
                if url == playlist.url:
                    return fake_meta
                if "Neon Horizon" in url:
                    return PlaylistMetadata(
                        title="search",
                        tracks=[
                            RemoteTrack("bad_live", "SampleArtist - Neon Horizon (Live)", "https://www.youtube.com/watch?v=bad_live", "SampleArtist", 150.0),
                            RemoteTrack("vid_match_02", "Neon Horizon", "https://www.youtube.com/watch?v=vid_match_02", "SampleArtist - Topic", 150.0),
                        ],
                    )
                if "Midnight City" in url:
                    # Only a slowed version exists -> must be rejected rather than downloading wrong track!
                    return PlaylistMetadata(
                        title="search",
                        tracks=[
                            RemoteTrack("wrong_slowed", "Demo Artist - Midnight City (Slowed)", "https://www.youtube.com/watch?v=wrong_slowed", "Slowed", 210.0),
                        ],
                    )
                return PlaylistMetadata(title="empty", tracks=[])

            def fake_run(cmd: list[str], cancel_event=None):
                staged_archive = Path(cmd[cmd.index("--download-archive") + 1])
                staging_dir = Path(cmd[cmd.index("-o") + 1]).parent
                target = cmd[-1]

                if "dead_good" in target or "dead_nomatch" in target:
                    return 1, "", "ERROR: [youtube] Video unavailable."

                if "vid_match_02" in target:
                    _make_real_mp3(staging_dir / "track.mp3")
                    (staging_dir / "track.info.json").write_text(
                        json.dumps({"id": "vid_match_02", "title": "Neon Horizon", "artist": "SampleArtist", "extractor_key": "Youtube"}),
                        encoding="utf-8",
                    )
                    with staged_archive.open("a", encoding="utf-8") as handle:
                        handle.write("youtube vid_match_02\n")
                    return 0, "", ""
                return 1, "", "Unexpected target"

            with (
                mock.patch("musicyoinker.core.sync.fetch_playlist_metadata", side_effect=fake_fetch),
                mock.patch("musicyoinker.core.sync._run_cancellable", side_effect=fake_run),
            ):
                res = sync_playlist(
                    playlist=playlist,
                    config=config,
                    yt_dlp_path=Path("/usr/bin/yt-dlp"),
                    ffmpeg_path=Path(ffmpeg_bin),
                    retry_delay_seconds=0.0,
                )

            self.assertEqual(res.downloaded, 1)
            self.assertEqual(len(res.failed), 1)
            self.assertEqual(res.failed[0].video_id, "dead_nomatch")
            archive_lines = (res.folder_path / "archive.txt").read_text(encoding="utf-8").splitlines()
            self.assertIn("youtube vid_match_02", archive_lines)
            self.assertIn("youtube dead_good", archive_lines)
            self.assertNotIn("youtube dead_nomatch", archive_lines)

    def test_verified_search_fallback_skipped_when_disabled_in_config(self) -> None:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            self.skipTest("ffmpeg not installed")

        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            music_dir.mkdir()
            config = AppConfig(target_dir=str(music_dir), enable_search_fallback=False)
            playlist = PlaylistEntry(name="ElectronicMix", url="https://music.youtube.com/playlist?list=PLNOSEARCH")
            fake_meta = PlaylistMetadata(
                title="ElectronicMix",
                tracks=[RemoteTrack("dead_track", "Neon Horizon", "https://www.youtube.com/watch?v=dead_track", "SampleArtist - Topic", 150.0)],
            )

            with (
                mock.patch("musicyoinker.core.sync.fetch_playlist_metadata", return_value=fake_meta),
                mock.patch("musicyoinker.core.sync._run_cancellable", return_value=(1, "", "ERROR: [youtube] Video unavailable.")),
                mock.patch("musicyoinker.core.sync.search_verified_replacement") as mock_search,
            ):
                res = sync_playlist(
                    playlist=playlist,
                    config=config,
                    yt_dlp_path=Path("/usr/bin/yt-dlp"),
                    ffmpeg_path=Path(ffmpeg_bin),
                    retry_delay_seconds=0.0,
                )

            mock_search.assert_not_called()
            self.assertEqual(res.downloaded, 0)
            self.assertEqual(len(res.failed), 1)

    def test_sync_fails_fast_on_read_only_target_filesystem(self) -> None:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            self.skipTest("ffmpeg not installed")

        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            music_dir.mkdir()
            config = AppConfig(target_dir=str(music_dir))
            playlist = PlaylistEntry(name="ElectronicMix", url="https://music.youtube.com/playlist?list=PLRO")

            with mock.patch(
                "musicyoinker.core.sync.Path.write_bytes",
                side_effect=OSError(30, "Read-only file system"),
            ):
                with self.assertRaises(OSError) as ctx:
                    sync_playlist(
                        playlist=playlist,
                        config=config,
                        yt_dlp_path=Path("/usr/bin/yt-dlp"),
                        ffmpeg_path=Path(ffmpeg_bin),
                    )
            self.assertIn("read-only", str(ctx.exception).lower())

    def test_run_cancellable_drains_large_stdout_without_deadlock(self) -> None:
        # Emit >128 KB to stdout (exceeding Linux's 64 KB pipe buffer) to verify no deadlock.
        rc, stdout, stderr = _run_cancellable(
            ["python3", "-c", "import sys; sys.stdout.write('x' * 200000); sys.stderr.write('y' * 100000)"]
        )
        self.assertEqual(rc, 0)
        self.assertEqual(len(stdout), 200000)
        self.assertEqual(len(stderr), 100000)

    def test_run_cancellable_supports_fast_cancel_and_timeout_partial_output(self) -> None:
        cancel = threading.Event()
        timer = threading.Timer(0.2, cancel.set)
        timer.start()
        try:
            rc, _out, err = _run_cancellable(
                ["python3", "-c", "import time; time.sleep(10)"],
                cancel_event=cancel,
                timeout=5.0,
            )
        finally:
            timer.cancel()
        self.assertEqual(rc, -1)
        self.assertIn("Canceled", err)

        rc_to, _out_to, err_to = _run_cancellable(
            [
                "python3",
                "-c",
                "import sys, time; sys.stderr.write('hanging on ipv6\\n'); sys.stderr.flush(); time.sleep(10)",
            ],
            timeout=0.3,
        )
        self.assertEqual(rc_to, -2)
        self.assertIn("Timed out", err_to)
        self.assertIn("hanging on ipv6", err_to)

    def test_sync_returns_canceled_when_metadata_fetch_is_canceled(self) -> None:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            self.skipTest("ffmpeg not installed")

        with tempfile.TemporaryDirectory() as tmp:
            music_dir = Path(tmp) / "Music"
            music_dir.mkdir()
            config = AppConfig(target_dir=str(music_dir))
            playlist = PlaylistEntry(name="CancelMeta", url="https://music.youtube.com/playlist?list=PLCANCELMETA")

            with mock.patch("musicyoinker.core.sync.fetch_playlist_metadata", side_effect=SyncCanceledError("Canceled")):
                res = sync_playlist(
                    playlist=playlist,
                    config=config,
                    yt_dlp_path=Path("/usr/bin/yt-dlp"),
                    ffmpeg_path=Path(ffmpeg_bin),
                )
            self.assertTrue(res.canceled)
            self.assertEqual(res.downloaded, 0)


if __name__ == "__main__":
    unittest.main()
