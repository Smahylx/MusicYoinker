"""Settings dialog for cover art, MP3 quality, .m3u8 placement, cookies, and binaries."""

from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from musicyoinker.core.binaries import ResolvedBinaries, resolve_all_binaries
from musicyoinker.core.config import (
    COVER_RESOLUTION_PRESETS,
    SUPPORTED_BITRATES,
    SUPPORTED_BROWSERS,
    AppConfig,
    CookieMode,
    PlaylistPlacement,
)
from musicyoinker.ui.workers import BinaryTaskKind, BinaryTaskWorker


class SettingsDialog(QDialog):
    """Configures MusicYoinker settings and manages downloaded yt-dlp, LGPL ffmpeg, and Deno binaries."""

    def __init__(
        self,
        config: AppConfig,
        binary_inventory: ResolvedBinaries | None = None,
        latest_versions: dict[str, str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._original = config
        self._working = copy.deepcopy(config)
        self._binary_worker: BinaryTaskWorker | None = None
        self.latest_versions: dict[str, str] = dict(latest_versions) if latest_versions else {}
        self.binary_inventory: ResolvedBinaries = (
            binary_inventory
            if binary_inventory is not None
            else resolve_all_binaries(fetch_version=False, latest_versions=self.latest_versions)
        )

        self.setWindowTitle("MusicYoinker Settings")
        self.setMinimumWidth(600)

        root = QVBoxLayout(self)
        root.addWidget(self._build_audio_cover_group())
        root.addWidget(self._build_playlist_group())
        root.addWidget(self._build_cookies_group())
        root.addWidget(self._build_binaries_group())

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        # Render cached startup versions immediately without re-fetching from GitHub.
        self._apply_binary_labels(self.binary_inventory)

    def _build_audio_cover_group(self) -> QGroupBox:
        group = QGroupBox("Audio && Cover Art")
        form = QFormLayout(group)

        cover_row = QHBoxLayout()
        self.cover_preset_combo = QComboBox()
        self.cover_preset_combo.addItem("300 × 300", 300)
        self.cover_preset_combo.addItem("600 × 600", 600)
        self.cover_preset_combo.addItem("1000 × 1000", 1000)
        self.cover_preset_combo.addItem("Custom...", -1)

        self.cover_spin = QSpinBox()
        self.cover_spin.setRange(64, 2048)
        self.cover_spin.setSingleStep(50)
        self.cover_spin.setSuffix(" px")
        self.cover_spin.setValue(self._working.cover_resolution)

        if self._working.cover_resolution in COVER_RESOLUTION_PRESETS:
            idx = self.cover_preset_combo.findData(self._working.cover_resolution)
            self.cover_preset_combo.setCurrentIndex(idx)
            self.cover_spin.setEnabled(False)
        else:
            self.cover_preset_combo.setCurrentIndex(self.cover_preset_combo.count() - 1)
            self.cover_spin.setEnabled(True)

        self.cover_preset_combo.currentIndexChanged.connect(self._on_cover_preset_changed)
        cover_row.addWidget(self.cover_preset_combo)
        cover_row.addWidget(self.cover_spin)

        self.bitrate_combo = QComboBox()
        for rate in SUPPORTED_BITRATES:
            self.bitrate_combo.addItem(f"{rate} kbps", rate)
        rate_idx = self.bitrate_combo.findData(self._working.mp3_bitrate_kbps)
        if rate_idx >= 0:
            self.bitrate_combo.setCurrentIndex(rate_idx)

        form.addRow("Cover Art Size:", cover_row)
        form.addRow("MP3 Bitrate:", self.bitrate_combo)

        self.search_fallback_cb = QCheckBox(
            "Use verified YouTube search fallback when a track ID is unavailable"
        )
        self.search_fallback_cb.setToolTip(
            "When enabled, unavailable tracks search YouTube and only download a candidate that strictly matches "
            "the title, artist, duration, and has no unwanted modifiers (e.g. slowed/reverb/live/cover/1 hour)."
        )
        self.search_fallback_cb.setChecked(self._working.enable_search_fallback)
        form.addRow("", self.search_fallback_cb)
        return group

    def _build_playlist_group(self) -> QGroupBox:
        group = QGroupBox("Playlist")
        layout = QVBoxLayout(group)

        fmt_row = QHBoxLayout()
        fmt_row.addWidget(QLabel("File format:"))
        self.playlist_fmt_combo = QComboBox()
        self.playlist_fmt_combo.addItem(".m3u8 (UTF-8, Recommended)", "m3u8")
        self.playlist_fmt_combo.addItem(".m3u", "m3u")
        fmt_idx = self.playlist_fmt_combo.findData(self._working.playlist_format)
        if fmt_idx >= 0:
            self.playlist_fmt_combo.setCurrentIndex(fmt_idx)
        fmt_row.addWidget(self.playlist_fmt_combo)
        fmt_row.addStretch()
        layout.addLayout(fmt_row)

        self.place_subfolder_radio = QRadioButton("Inside each playlist subfolder (<Music>/<Playlist>/<Playlist>.m3u8)")
        self.place_toplevel_radio = QRadioButton("Top-level playlists folder (e.g. <Music>/../Playlists/<Playlist>.m3u8)")
        if self._working.playlist_placement == "top_level":
            self.place_toplevel_radio.setChecked(True)
        else:
            self.place_subfolder_radio.setChecked(True)

        layout.addWidget(self.place_subfolder_radio)
        layout.addWidget(self.place_toplevel_radio)

        top_row = QHBoxLayout()
        self.top_level_dir_edit = QLineEdit(self._working.top_level_playlists_dir)
        auto_hint = (
            str(Path(self._working.target_dir).expanduser().parent / "Playlists")
            if self._working.target_dir
            else "<Music>/../Playlists"
        )
        self.top_level_dir_edit.setPlaceholderText(f"Auto: {auto_hint}")
        self.top_level_browse_btn = QPushButton("Browse...")
        self.top_level_browse_btn.clicked.connect(self._browse_top_level_dir)
        top_row.addWidget(QLabel("Top-level dir:"))
        top_row.addWidget(self.top_level_dir_edit)
        top_row.addWidget(self.top_level_browse_btn)
        layout.addLayout(top_row)

        note = QLabel("Toggling placement automatically moves existing playlist files and rewrites relative track paths.")
        note.setWordWrap(True)
        layout.addWidget(note)

        self.link_selection_cb = QCheckBox("Link folder and playlist selection across columns")
        self.link_selection_cb.setToolTip(
            "Automatically select matching folder/playlist by name across both columns. "
            "Uncheck to manually pick any left folder and any right playlist for Compare."
        )
        self.link_selection_cb.setChecked(self._working.link_selection)
        layout.addWidget(self.link_selection_cb)

        self.place_subfolder_radio.toggled.connect(self._update_playlist_controls)
        self._update_playlist_controls()
        return group

    def _build_cookies_group(self) -> QGroupBox:
        group = QGroupBox("Authentication")
        layout = QVBoxLayout(group)

        self.cookie_none_radio = QRadioButton("No cookies (public playlists only)")
        self.cookie_browser_radio = QRadioButton("Extract cookies from browser")
        self.cookie_file_radio = QRadioButton("Use exported cookies.txt file")

        mode = self._working.cookies.mode
        if mode == "browser":
            self.cookie_browser_radio.setChecked(True)
        elif mode == "file":
            self.cookie_file_radio.setChecked(True)
        else:
            self.cookie_none_radio.setChecked(True)

        layout.addWidget(self.cookie_none_radio)
        layout.addWidget(self.cookie_browser_radio)

        browser_row = QHBoxLayout()
        self.browser_combo = QComboBox()
        for browser in SUPPORTED_BROWSERS:
            self.browser_combo.addItem(browser.capitalize(), browser)
        b_idx = self.browser_combo.findData(self._working.cookies.browser)
        if b_idx >= 0:
            self.browser_combo.setCurrentIndex(b_idx)

        self.profile_edit = QLineEdit(self._working.cookies.browser_profile)
        self.profile_edit.setPlaceholderText("Optional profile name/path")
        browser_row.addWidget(QLabel("Browser:"))
        browser_row.addWidget(self.browser_combo)
        browser_row.addWidget(QLabel("Profile:"))
        browser_row.addWidget(self.profile_edit)
        layout.addLayout(browser_row)

        layout.addWidget(self.cookie_file_radio)

        file_row = QHBoxLayout()
        self.cookie_file_edit = QLineEdit(self._working.cookies.cookie_file)
        self.cookie_file_edit.setPlaceholderText("/path/to/cookies.txt")
        self.cookie_browse_btn = QPushButton("Browse...")
        self.cookie_browse_btn.clicked.connect(self._browse_cookie_file)
        file_row.addWidget(self.cookie_file_edit)
        file_row.addWidget(self.cookie_browse_btn)
        layout.addLayout(file_row)

        self.cookie_none_radio.toggled.connect(self._update_cookie_controls)
        self.cookie_browser_radio.toggled.connect(self._update_cookie_controls)
        self.cookie_file_radio.toggled.connect(self._update_cookie_controls)
        self._update_cookie_controls()
        return group

    def _build_binaries_group(self) -> QGroupBox:
        group = QGroupBox("Managed Libraries")
        layout = QVBoxLayout(group)

        form = QFormLayout()
        self.ytdlp_status_label = QLabel("")
        self.ffmpeg_status_label = QLabel("")
        self.js_status_label = QLabel("")
        form.addRow("yt-dlp:", self.ytdlp_status_label)
        form.addRow("ffmpeg (LGPL):", self.ffmpeg_status_label)
        form.addRow("Deno (JS):", self.js_status_label)
        layout.addLayout(form)

        btn_row = QHBoxLayout()
        self.update_ytdlp_btn = QPushButton("Install / Update yt-dlp")
        self.update_ytdlp_btn.clicked.connect(lambda: self._start_binary_task("update_yt_dlp"))
        self.download_ffmpeg_btn = QPushButton("Install / Update ffmpeg")
        self.download_ffmpeg_btn.clicked.connect(lambda: self._start_binary_task("download_ffmpeg"))
        self.download_deno_btn = QPushButton("Install / Update Deno")
        self.download_deno_btn.clicked.connect(lambda: self._start_binary_task("download_deno"))
        self.check_updates_btn = QPushButton("Check Latest")
        self.check_updates_btn.clicked.connect(lambda: self._start_binary_task("check_all"))
        btn_row.addWidget(self.update_ytdlp_btn)
        btn_row.addWidget(self.download_ffmpeg_btn)
        btn_row.addWidget(self.download_deno_btn)
        btn_row.addWidget(self.check_updates_btn)
        layout.addLayout(btn_row)

        self.binary_task_label = QLabel("")
        layout.addWidget(self.binary_task_label)
        return group

    def _on_cover_preset_changed(self) -> None:
        val = self.cover_preset_combo.currentData()
        if isinstance(val, int) and val > 0:
            self.cover_spin.setValue(val)
            self.cover_spin.setEnabled(False)
        else:
            self.cover_spin.setEnabled(True)

    def _update_playlist_controls(self) -> None:
        is_top = self.place_toplevel_radio.isChecked()
        self.top_level_dir_edit.setEnabled(is_top)
        self.top_level_browse_btn.setEnabled(is_top)

    def _update_cookie_controls(self) -> None:
        use_browser = self.cookie_browser_radio.isChecked()
        use_file = self.cookie_file_radio.isChecked()
        self.browser_combo.setEnabled(use_browser)
        self.profile_edit.setEnabled(use_browser)
        self.cookie_file_edit.setEnabled(use_file)
        self.cookie_browse_btn.setEnabled(use_file)

    def _browse_top_level_dir(self) -> None:
        start = self.top_level_dir_edit.text().strip() or self._working.target_dir or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Select Top-Level Playlists Directory", start)
        if chosen:
            self.top_level_dir_edit.setText(chosen)

    def _browse_cookie_file(self) -> None:
        start = self.cookie_file_edit.text().strip() or str(Path.home())
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Select cookies.txt",
            start,
            "Cookie Files (*.txt);;All Files (*)",
        )
        if chosen:
            self.cookie_file_edit.setText(chosen)

    def _apply_binary_labels(self, resolved: ResolvedBinaries) -> None:
        self.ytdlp_status_label.setText(resolved.yt_dlp.format_status_text())
        self.ffmpeg_status_label.setText(resolved.ffmpeg.format_status_text())
        self.js_status_label.setText(resolved.js_runtime.format_status_text())

    def _set_binary_buttons_enabled(self, enabled: bool) -> None:
        self.update_ytdlp_btn.setEnabled(enabled)
        self.download_ffmpeg_btn.setEnabled(enabled)
        self.download_deno_btn.setEnabled(enabled)
        self.check_updates_btn.setEnabled(enabled)

    def _start_binary_task(self, task: BinaryTaskKind) -> None:
        if self._binary_worker is not None and self._binary_worker.isRunning():
            return

        self._set_binary_buttons_enabled(False)
        self.binary_task_label.setText("Checking latest releases..." if task == "check_all" else "Working...")

        self._binary_worker = BinaryTaskWorker(
            task=task,
            cached_latest=self.latest_versions,
            parent=self,
        )
        self._binary_worker.status_update.connect(self.binary_task_label.setText)
        self._binary_worker.completed.connect(self._on_binary_task_done)
        self._binary_worker.failed.connect(self._on_binary_task_failed)
        self._binary_worker.start()

    def _on_binary_task_done(self, payload: object) -> None:
        self._set_binary_buttons_enabled(True)
        if isinstance(payload, dict):
            binaries = payload.get("binaries")
            latest = payload.get("latest")
            message = str(payload.get("message") or "")
            if isinstance(latest, dict):
                self.latest_versions = dict(latest)
            if isinstance(binaries, ResolvedBinaries):
                self.binary_inventory = binaries
                self._apply_binary_labels(binaries)
            self.binary_task_label.setText(message or "Version check complete.")
            return
        self.binary_task_label.setText(str(payload))

    def _on_binary_task_failed(self, error: str) -> None:
        self._set_binary_buttons_enabled(True)
        self.binary_task_label.setText(f"Error: {error}")
        QMessageBox.warning(self, "Binary Operation Failed", error)

    def _on_save(self) -> None:
        if self.cookie_file_radio.isChecked() and not self.cookie_file_edit.text().strip():
            QMessageBox.warning(self, "Missing Cookie File", "Please choose a cookies.txt file or select another mode.")
            return

        self._working.cover_resolution = self.cover_spin.value()
        self._working.mp3_bitrate_kbps = int(self.bitrate_combo.currentData())
        self._working.enable_search_fallback = self.search_fallback_cb.isChecked()

        fmt_val = str(self.playlist_fmt_combo.currentData())
        self._working.playlist_format = "m3u" if fmt_val == "m3u" else "m3u8"  # type: ignore[assignment]

        placement: PlaylistPlacement = "top_level" if self.place_toplevel_radio.isChecked() else "subfolder"
        self._working.playlist_placement = placement
        self._working.top_level_playlists_dir = self.top_level_dir_edit.text().strip()
        self._working.link_selection = self.link_selection_cb.isChecked()

        mode: CookieMode = "none"
        if self.cookie_browser_radio.isChecked():
            mode = "browser"
        elif self.cookie_file_radio.isChecked():
            mode = "file"
        self._working.cookies.mode = mode
        self._working.cookies.browser = str(self.browser_combo.currentData())
        self._working.cookies.browser_profile = self.profile_edit.text().strip()
        self._working.cookies.cookie_file = self.cookie_file_edit.text().strip()
        self.accept()

    def done(self, result: int) -> None:
        if self._binary_worker is not None and self._binary_worker.isRunning():
            self._binary_worker.wait(5000)
        super().done(result)

    def get_updated_config(self) -> AppConfig:
        return self._working
