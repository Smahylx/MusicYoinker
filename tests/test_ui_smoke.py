"""Headless PySide6 offscreen smoke tests for MainWindow and dialogs."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from musicyoinker.app import get_app_icon_path
from musicyoinker.core.binaries import BinaryStatus, ResolvedBinaries
from musicyoinker.core.compare import ComparisonItem, PlaylistComparison, compare_playlist
from musicyoinker.core.config import AppConfig, CookieSettings, PlaylistEntry, load_config, save_config
from musicyoinker.core.scanner import read_archive_video_ids
from musicyoinker.core.sync import PlaylistMetadata, RemoteTrack
from musicyoinker.ui.add_playlist_dialog import AddPlaylistDialog
from musicyoinker.ui.compare_dialog import ComparePlaylistDialog
from musicyoinker.ui.main_window import MainWindow
from musicyoinker.ui.settings_dialog import SettingsDialog


class TestUISmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_main_window_scans_player_and_persists_playlist_checkbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            music = root / "Music"
            (music / "Synthwave").mkdir(parents=True)
            (music / "Synthwave" / "archive.txt").write_text("youtube id1\n", encoding="utf-8")
            (music / "Synthwave" / "Track.mp3").write_bytes(b"mp3")
            (music / "Synthwave" / "Lossless.flac").write_bytes(b"flac")

            cfg_path = root / "config.json"
            save_config(
                AppConfig(
                    target_dir=str(music),
                    playlists=[
                        PlaylistEntry(name="Synthwave", url="https://music.youtube.com/playlist?list=PL1", enabled=True)
                    ],
                ),
                cfg_path,
            )

            win = MainWindow(config_path=cfg_path, check_updates_on_startup=False)
            self.assertEqual(win.player_tree.topLevelItemCount(), 1)
            self.assertEqual(win.player_tree.topLevelItem(0).text(0), "Synthwave")
            self.assertEqual(win.player_tree.topLevelItem(0).text(1), "2")
            self.assertEqual(win.playlists_tree.topLevelItemCount(), 1)

            # Uncheck playlist and confirm persistence to config.json.
            item = win.playlists_tree.topLevelItem(0)
            item.setCheckState(0, Qt.CheckState.Unchecked)
            reloaded = load_config(cfg_path)
            self.assertFalse(reloaded.playlists[0].enabled)
            win.close()

    def test_add_playlist_and_settings_dialogs_roundtrip(self) -> None:
        add_dlg = AddPlaylistDialog(cookies=CookieSettings(), yt_dlp_path=None)
        add_dlg.url_edit.setText("https://music.youtube.com/playlist?list=PL99")
        add_dlg.name_edit.setText("Road: Trip")
        entry = add_dlg.get_playlist_entry()
        self.assertEqual(entry.name, "Road Trip")
        self.assertEqual(entry.url, "https://music.youtube.com/playlist?list=PL99")
        add_dlg.close()

        cfg = AppConfig(cover_resolution=300, playlist_placement="subfolder")
        cached_bins = ResolvedBinaries(
            yt_dlp=BinaryStatus("yt-dlp", Path("/tmp/yt-dlp"), "managed", "2026.10.21", "2026.12.10"),
            ffmpeg=BinaryStatus("ffmpeg", Path("/tmp/ffmpeg"), "managed", "N-1234", "2026-12-11", "2026-12-11"),
            js_runtime=BinaryStatus("deno", None, "missing", "", "2.6.1"),
        )
        settings_dlg = SettingsDialog(
            cfg,
            binary_inventory=cached_bins,
            latest_versions={"yt_dlp": "2026.12.10", "ffmpeg": "2026-12-11", "deno": "2.6.1"},
        )
        # Settings must render cached versions immediately without launching a network worker or showing paths.
        self.assertIsNone(settings_dlg._binary_worker)
        self.assertIn("2026.10.21", settings_dlg.ytdlp_status_label.text())
        self.assertIn("Update available", settings_dlg.ytdlp_status_label.text())
        self.assertNotIn("/tmp/yt-dlp", settings_dlg.ytdlp_status_label.text())
        self.assertIn("Up to date", settings_dlg.ffmpeg_status_label.text())
        self.assertIn("Latest: 2.6.1", settings_dlg.js_status_label.text())

        # Default config should select the 600x600 preset automatically.
        default_settings_dlg = SettingsDialog(AppConfig(), binary_inventory=cached_bins)
        self.assertEqual(default_settings_dlg.cover_preset_combo.currentData(), 600)
        self.assertEqual(default_settings_dlg.cover_spin.value(), 600)
        self.assertEqual(
            [default_settings_dlg.cover_preset_combo.itemData(i) for i in range(default_settings_dlg.cover_preset_combo.count())],
            [300, 600, 1000, -1],
        )
        default_settings_dlg.close()

        settings_dlg.cover_preset_combo.setCurrentIndex(settings_dlg.cover_preset_combo.findData(1000))
        settings_dlg.place_toplevel_radio.setChecked(True)
        settings_dlg.search_fallback_cb.setChecked(False)
        self.assertTrue(settings_dlg.link_selection_cb.isChecked())
        settings_dlg.link_selection_cb.setChecked(False)
        settings_dlg._on_save()
        updated = settings_dlg.get_updated_config()
        self.assertEqual(updated.cover_resolution, 1000)
        self.assertEqual(updated.playlist_placement, "top_level")
        self.assertFalse(updated.enable_search_fallback)
        self.assertFalse(updated.link_selection)
        settings_dlg.close()

    def test_compare_dialog_populates_tabs_and_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            music = Path(tmp) / "Music"
            music.mkdir()
            entry = PlaylistEntry(name="Favorites", url="https://music.youtube.com/playlist?list=PL1")
            dlg = ComparePlaylistDialog(
                playlist=entry,
                target_dir=music,
                yt_dlp_path=Path("/usr/bin/yt-dlp"),
                cookies=CookieSettings(),
                auto_fetch=False,
            )
            comp = PlaylistComparison(
                playlist_name="Favorites",
                playlist_url=entry.url,
                folder_path=music / "Favorites",
                remote_count=2,
                local_file_count=2,
                archive_count=1,
                in_both=[
                    ComparisonItem("both", "archive+file", "Nightcall", "id1", local_file=music / "Favorites" / "Nightcall.mp3")
                ],
                remote_only=[ComparisonItem("remote_only", "remote_only", "New Song", "id2")],
                local_only=[ComparisonItem("local_only", "local_only", "Old Local", local_file=music / "Favorites" / "Old Local.flac")],
            )
            dlg.set_comparison(comp)
            self.assertEqual(dlg.all_tree.topLevelItemCount(), 3)
            self.assertEqual(dlg.both_tree.topLevelItemCount(), 1)
            self.assertEqual(dlg.remote_tree.topLevelItemCount(), 1)
            self.assertEqual(dlg.local_tree.topLevelItemCount(), 1)

            dlg.filter_edit.setText("nightcall")
            self.assertEqual(dlg.all_tree.topLevelItemCount(), 1)
            self.assertEqual(dlg.remote_tree.topLevelItemCount(), 0)
            dlg.close()

    def test_compare_dialog_requeue_removes_selected_id_from_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            music = Path(tmp) / "Music"
            pl_dir = music / "Favorites"
            pl_dir.mkdir(parents=True)
            archive = pl_dir / "archive.txt"
            archive.write_text("youtube id_missing\n", encoding="utf-8")

            entry = PlaylistEntry(name="Favorites", url="https://music.youtube.com/playlist?list=PL1")
            remote = PlaylistMetadata(
                title="Favorites",
                tracks=[RemoteTrack("id_missing", "Lost Track", "https://www.youtube.com/watch?v=id_missing")],
            )
            comp = compare_playlist(playlist=entry, target_dir=music, remote_meta=remote)

            dlg = ComparePlaylistDialog(
                playlist=entry,
                target_dir=music,
                yt_dlp_path=Path("/usr/bin/yt-dlp"),
                cookies=CookieSettings(),
                auto_fetch=False,
            )
            dlg.set_comparison(comp)
            self.assertEqual(dlg.both_tree.topLevelItemCount(), 1)
            self.assertEqual(dlg.remote_tree.topLevelItemCount(), 0)

            dlg.all_tree.topLevelItem(0).setSelected(True)
            self.assertTrue(dlg.requeue_btn.isEnabled())
            dlg._on_requeue_selected()

            self.assertEqual(read_archive_video_ids(archive), set())
            self.assertEqual(dlg.both_tree.topLevelItemCount(), 0)
            self.assertEqual(dlg.remote_tree.topLevelItemCount(), 1)
            dlg.close()

    def test_main_window_linked_and_unlinked_selection_for_compare(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            music = root / "Music"
            (music / "Alpha").mkdir(parents=True)
            (music / "RenamedBeta").mkdir(parents=True)

            cfg_path = root / "config.json"
            save_config(
                AppConfig(
                    target_dir=str(music),
                    playlists=[
                        PlaylistEntry(name="Alpha", url="https://music.youtube.com/playlist?list=PL1"),
                        PlaylistEntry(name="Beta", url="https://music.youtube.com/playlist?list=PL2"),
                    ],
                ),
                cfg_path,
            )

            win = MainWindow(config_path=cfg_path, check_updates_on_startup=False)
            self.assertTrue(win.config.link_selection)

            # Selecting playlist "Alpha" on right auto-selects "Alpha" folder on left.
            win.playlists_tree.setCurrentItem(win.playlists_tree.topLevelItem(0))
            self.assertIsNotNone(win.player_tree.currentItem())
            self.assertEqual(win.player_tree.currentItem().text(0), "Alpha")
            self.assertIsNone(win._resolve_compare_folder_override(music))

            # Unlink in config -> pick "Beta" on right and "RenamedBeta" on left independently.
            win.config.link_selection = False
            win.playlists_tree.setCurrentItem(win.playlists_tree.topLevelItem(1))
            win.player_tree.setCurrentItem(win.player_tree.topLevelItem(1))
            self.assertEqual(win.playlists_tree.currentItem().text(0), "Beta")
            self.assertEqual(win.player_tree.currentItem().text(0), "RenamedBeta")
            self.assertEqual(win._resolve_compare_folder_override(music), music / "RenamedBeta")

            # Remove confirmation: No keeps the playlist, Yes removes it.
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
                win._on_remove_playlist()
            self.assertEqual(len(win.config.playlists), 2)

            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                win._on_remove_playlist()
            self.assertEqual(len(win.config.playlists), 1)
            self.assertEqual(win.config.playlists[0].name, "Alpha")
            win.close()

    def test_create_playlist_from_local_folder_button_and_app_icon(self) -> None:
        self.assertTrue(get_app_icon_path().is_file())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            music = root / "Music"
            custom = music / "Custom"
            (custom / "Sub").mkdir(parents=True)
            (custom / "TrackA.mp3").write_bytes(b"mp3")
            (custom / "Sub" / "TrackB.flac").write_bytes(b"flac")

            cfg_path = root / "config.json"
            save_config(
                AppConfig(target_dir=str(music), playlist_placement="top_level", playlist_format="m3u8"),
                cfg_path,
            )

            win = MainWindow(config_path=cfg_path, check_updates_on_startup=False)
            self.assertEqual(win.player_tree.topLevelItemCount(), 1)
            win.player_tree.setCurrentItem(win.player_tree.topLevelItem(0))
            win._on_create_folder_playlist()

            expected_m3u = root / "Playlists" / "Custom.m3u8"
            self.assertTrue(expected_m3u.is_file())
            self.assertEqual(
                expected_m3u.read_text(encoding="utf-8").splitlines(),
                ["#EXTM3U", "../Music/Custom/Sub/TrackB.flac", "../Music/Custom/TrackA.mp3"],
            )
            self.assertEqual(win.player_tree.topLevelItem(0).text(3), "Custom.m3u8")
            win.close()

    def test_select_all_header_checkbox_and_sync_selected_button(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            save_config(
                AppConfig(
                    playlists=[
                        PlaylistEntry(name="First", url="https://music.youtube.com/playlist?list=PL1", enabled=True),
                        PlaylistEntry(name="Second", url="https://music.youtube.com/playlist?list=PL2", enabled=True),
                    ]
                ),
                cfg_path,
            )

            win = MainWindow(config_path=cfg_path, check_updates_on_startup=False)
            self.assertEqual(win.sync_btn.text(), "Sync Selected")
            self.assertEqual(win.playlists_header.check_state, Qt.CheckState.Checked)

            # Force a render pass to ensure custom paintSection runs cleanly.
            win.show()
            win.grab()

            # Uncheck one row -> header transitions to PartiallyChecked.
            win.playlists_tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Unchecked)
            self.assertEqual(win.playlists_header.check_state, Qt.CheckState.PartiallyChecked)

            # Clicking header when partially checked selects all playlists and persists.
            win.playlists_header.toggle_check_state()
            self.assertEqual(win.playlists_header.check_state, Qt.CheckState.Checked)
            self.assertTrue(all(p.enabled for p in load_config(cfg_path).playlists))

            # Clicking header when fully checked deselects all playlists and persists.
            win.playlists_header.toggle_check_state()
            self.assertEqual(win.playlists_header.check_state, Qt.CheckState.Unchecked)
            self.assertFalse(any(p.enabled for p in load_config(cfg_path).playlists))

            win._set_syncing_ui(True)
            self.assertEqual(win.sync_btn.text(), "Cancel")
            win._set_syncing_ui(False)
            self.assertEqual(win.sync_btn.text(), "Sync Selected")
            win.close()

    def test_missing_directory_error_shows_below_and_splitter_not_collapsible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_dir = root / "unmounted" / "very_long_mount_uuid_path_that_should_not_stretch_left_pane" / "Music"
            cfg_path = root / "config.json"
            save_config(AppConfig(target_dir=str(missing_dir)), cfg_path)

            win = MainWindow(config_path=cfg_path, check_updates_on_startup=False)
            self.assertFalse(win.main_splitter.childrenCollapsible())
            self.assertEqual(win.player_summary_label.text(), "Player not mounted.")
            self.assertIn("Directory not mounted or missing:", win.status_label.text())
            self.assertIn(str(missing_dir), win.status_label.text())
            self.assertIn(str(missing_dir), win.log_output.toPlainText())

            # Mounting the directory clears the bottom error on refresh.
            missing_dir.mkdir(parents=True)
            win._refresh_player_view()
            self.assertEqual(win.status_label.text(), "Ready.")
            win.close()

    def test_dependency_banner_shows_when_single_library_outdated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            save_config(AppConfig(), cfg_path)

            outdated_bins = ResolvedBinaries(
                yt_dlp=BinaryStatus("yt-dlp", Path("/tmp/yt-dlp"), "managed", "2026.10.21", "2026.12.22"),
                ffmpeg=BinaryStatus("ffmpeg", Path("/tmp/ffmpeg"), "managed", "N-123", "2026-12-22", "2026-12-22"),
                js_runtime=BinaryStatus("deno", Path("/tmp/deno"), "managed", "2.6.1", "2.6.1"),
            )
            with mock.patch("musicyoinker.ui.main_window.resolve_all_binaries", return_value=outdated_bins):
                win = MainWindow(config_path=cfg_path, check_updates_on_startup=False)
                win._on_startup_binary_check_done(
                    {
                        "binaries": outdated_bins,
                        "latest": {"yt_dlp": "2026.12.22", "ffmpeg": "2026-12-22", "deno": "2.6.1"},
                    }
                )
                self.assertFalse(win.dep_banner.isHidden())
                self.assertIn("Updates available:", win.dep_banner_label.text())
                self.assertIn("yt-dlp", win.dep_banner_label.text())
                self.assertFalse(win.banner_action_btn.isHidden())
                self.assertEqual(win.banner_action_btn.text(), "Update All")
                self.assertEqual(win._pending_banner_targets, ["yt_dlp"])
                self.assertFalse(win.dismiss_banner_btn.isHidden())

                win.dismiss_banner_btn.click()
                self.assertTrue(win.dep_banner.isHidden())
                win.close()


if __name__ == "__main__":
    unittest.main()
