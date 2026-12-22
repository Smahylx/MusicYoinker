"""Main two-column desktop window for MusicYoinker."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QMouseEvent, QPainter, QPalette
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStyle,
    QStyleOptionButton,
    QStyleOptionHeader,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from musicyoinker import __app_name__, __version__
from musicyoinker.core.binaries import ResolvedBinaries, resolve_all_binaries
from musicyoinker.core.config import AppConfig, PlaylistEntry, load_config, save_config
from musicyoinker.core.playlists import (
    detect_and_migrate_playlists,
    generate_playlist_file,
    resolve_playlist_file_path,
)
from musicyoinker.core.sanitize import sanitize_filename
from musicyoinker.core.scanner import AUDIO_EXTENSIONS, scan_player_directory
from musicyoinker.core.sync import PlaylistSyncResult
from musicyoinker.ui.add_playlist_dialog import AddPlaylistDialog
from musicyoinker.ui.compare_dialog import ComparePlaylistDialog
from musicyoinker.ui.settings_dialog import SettingsDialog
from musicyoinker.ui.workers import BinaryTaskWorker, SyncWorker

logger = logging.getLogger(__name__)


class _CheckableHeaderView(QHeaderView):
    """Horizontal header view with a tri-state Select All checkbox in column 0."""

    check_toggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._check_state: Qt.CheckState = Qt.CheckState.Unchecked
        self._has_items: bool = False
        self.setSectionsClickable(True)

    @property
    def check_state(self) -> Qt.CheckState:
        return self._check_state

    def set_check_state(self, state: Qt.CheckState, has_items: bool = True) -> None:
        self._check_state = state
        self._has_items = has_items
        self.viewport().update()

    def toggle_check_state(self) -> None:
        if not self._has_items or not self.isEnabled():
            return
        select_all = self._check_state != Qt.CheckState.Checked
        self._check_state = Qt.CheckState.Checked if select_all else Qt.CheckState.Unchecked
        self.viewport().update()
        self.check_toggled.emit(select_all)

    def _checkbox_rect(self, section_rect: QRect) -> QRect:
        style = self.style()
        width = style.pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth, None, self)
        height = style.pixelMetric(QStyle.PixelMetric.PM_IndicatorHeight, None, self)
        left_margin = 6
        top = section_rect.top() + max(0, (section_rect.height() - height) // 2)
        return QRect(section_rect.left() + left_margin, top, width, height)

    def sectionSizeFromContents(self, logicalIndex: int) -> QSize:  # noqa: N802 (Qt override)
        size = super().sectionSizeFromContents(logicalIndex)
        if logicalIndex == 0:
            cb_w = self.style().pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth, None, self)
            size.setWidth(size.width() + cb_w + 14)
        return size

    def paintSection(self, painter: QPainter, rect: QRect, logicalIndex: int) -> None:  # noqa: N802 (Qt override)
        if logicalIndex != 0:
            super().paintSection(painter, rect, logicalIndex)
            return

        painter.save()
        style = self.style()

        header_opt = QStyleOptionHeader()
        self.initStyleOptionForIndex(header_opt, logicalIndex)
        header_opt.rect = rect
        label_text = header_opt.text
        header_opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_Header, header_opt, painter, self)

        cb_rect = self._checkbox_rect(rect)
        cb_opt = QStyleOptionButton()
        cb_opt.rect = cb_rect
        if self.isEnabled() and self._has_items:
            cb_opt.state |= QStyle.StateFlag.State_Enabled
        if self._check_state == Qt.CheckState.Checked:
            cb_opt.state |= QStyle.StateFlag.State_On
        elif self._check_state == Qt.CheckState.PartiallyChecked:
            cb_opt.state |= QStyle.StateFlag.State_NoChange
        else:
            cb_opt.state |= QStyle.StateFlag.State_Off
        style.drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorCheckBox, cb_opt, painter, self)

        text_left = cb_rect.right() + 6
        text_rect = QRect(text_left, rect.top(), max(0, rect.right() - text_left - 4), rect.height())
        style.drawItemText(
            painter,
            text_rect,
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            self.palette(),
            self.isEnabled(),
            label_text,
            QPalette.ColorRole.ButtonText,
        )
        painter.restore()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt override)
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if self.logicalIndexAt(pos) == 0:
                self.toggle_check_state()
                event.accept()
                return
        super().mousePressEvent(event)


class MainWindow(QMainWindow):
    """Two-column MusicYoinker main window: player library (left) and saved playlists (right)."""

    def __init__(
        self,
        config_path: Path | None = None,
        check_updates_on_startup: bool = True,
    ) -> None:
        super().__init__()
        self._config_path = config_path
        self.config: AppConfig = load_config(config_path)
        self._sync_worker: SyncWorker | None = None
        self._binary_worker: BinaryTaskWorker | None = None
        self._startup_check_worker: BinaryTaskWorker | None = None
        self._latest_versions: dict[str, str] = {}
        self._binary_inventory: ResolvedBinaries = resolve_all_binaries(fetch_version=False)
        self._failed_playlists: list[PlaylistEntry] = []
        self._last_sync_playlists: list[PlaylistEntry] = []
        self._suppress_playlist_item_signal = False
        self._syncing_selection = False
        self._last_mount_error = ""
        self._update_banner_dismissed = False
        self._pending_banner_targets: list[str] = []

        self.setWindowTitle(f"{__app_name__} v{__version__}")
        self.resize(1040, 680)

        self._build_ui()
        self._populate_playlists_view()
        self._refresh_player_view()
        self._refresh_dependency_banner()

        if check_updates_on_startup:
            self._start_startup_binary_check()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setSpacing(8)

        # --- Top Action Bar ---
        top_bar = QHBoxLayout()
        self.select_folder_btn = QPushButton("Select Music Folder...")
        self.select_folder_btn.clicked.connect(self._on_select_folder)

        self.target_path_edit = QLineEdit(self.config.target_dir)
        self.target_path_edit.setReadOnly(True)
        self.target_path_edit.setPlaceholderText("No target folder selected (e.g. /media/user/Y1/Music)")

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self._refresh_player_view)

        self.settings_btn = QPushButton("Settings")
        self.settings_btn.clicked.connect(self._on_open_settings)

        self.sync_btn = QPushButton("Sync Selected")
        self.sync_btn.setMinimumWidth(130)
        self.sync_btn.clicked.connect(self._on_sync_or_cancel)

        top_bar.addWidget(self.select_folder_btn)
        top_bar.addWidget(self.target_path_edit, stretch=1)
        top_bar.addWidget(self.refresh_btn)
        top_bar.addWidget(self.settings_btn)
        top_bar.addWidget(self.sync_btn)
        main_layout.addLayout(top_bar)

        # --- Dependency / Update Banner (hidden when all libraries are installed and up to date) ---
        self.dep_banner = QFrame()
        self.dep_banner.setFrameShape(QFrame.Shape.StyledPanel)
        banner_layout = QHBoxLayout(self.dep_banner)
        banner_layout.setContentsMargins(8, 6, 8, 6)
        self.dep_banner_label = QLabel("")
        self.dep_banner_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.banner_action_btn = QPushButton("Update All")
        self.banner_action_btn.clicked.connect(self._on_banner_update_all)
        self.dismiss_banner_btn = QPushButton("Dismiss")
        self.dismiss_banner_btn.clicked.connect(self._on_dismiss_update_banner)
        banner_layout.addWidget(self.dep_banner_label, stretch=1)
        banner_layout.addWidget(self.banner_action_btn)
        banner_layout.addWidget(self.dismiss_banner_btn)
        self.dep_banner.setVisible(False)
        main_layout.addWidget(self.dep_banner)

        # --- Center Two-Column Splitter ---
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setChildrenCollapsible(False)

        # Left Column: Current Music on Player
        left_group = QGroupBox("Current Music on Player")
        left_group.setMinimumWidth(260)
        left_layout = QVBoxLayout(left_group)
        self.player_tree = QTreeWidget()
        self.player_tree.setHeaderLabels(["Folder", "Tracks", "archive.txt", "Playlist"])
        self.player_tree.setRootIsDecorated(False)
        self.player_tree.setAlternatingRowColors(True)
        player_header = self.player_tree.header()
        player_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        player_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        player_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        player_header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.player_tree.currentItemChanged.connect(self._on_player_selection_changed)
        left_layout.addWidget(self.player_tree)

        left_footer = QHBoxLayout()
        self.player_summary_label = QLabel("No target folder selected.")
        self.player_summary_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.create_folder_playlist_btn = QPushButton("Create / Update Playlist")
        self.create_folder_playlist_btn.setToolTip(
            "Generate or refresh an .m3u8/.m3u playlist file from the audio files in the selected folder"
        )
        self.create_folder_playlist_btn.clicked.connect(self._on_create_folder_playlist)
        left_footer.addWidget(self.player_summary_label, stretch=1)
        left_footer.addWidget(self.create_folder_playlist_btn)
        left_layout.addLayout(left_footer)

        # Right Column: Playlists to Sync
        right_group = QGroupBox("Playlists to Sync")
        right_group.setMinimumWidth(260)
        right_layout = QVBoxLayout(right_group)
        self.playlists_tree = QTreeWidget()
        self.playlists_header = _CheckableHeaderView(self.playlists_tree)
        self.playlists_header.setToolTip("Click to select or deselect all playlists")
        self.playlists_header.check_toggled.connect(self._on_select_all_playlists_toggled)
        self.playlists_tree.setHeader(self.playlists_header)
        self.playlists_tree.setHeaderLabels(["Playlist Name", "YouTube Music URL"])
        self.playlists_tree.setRootIsDecorated(False)
        self.playlists_tree.setAlternatingRowColors(True)
        self.playlists_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.playlists_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.playlists_tree.itemChanged.connect(self._on_playlist_check_changed)
        self.playlists_tree.currentItemChanged.connect(self._on_playlist_selection_changed)
        right_layout.addWidget(self.playlists_tree)

        pl_actions = QHBoxLayout()
        self.add_playlist_btn = QPushButton("Add Playlist...")
        self.add_playlist_btn.clicked.connect(self._on_add_playlist)
        self.edit_playlist_btn = QPushButton("Edit...")
        self.edit_playlist_btn.clicked.connect(self._on_edit_playlist)
        self.compare_playlist_btn = QPushButton("Compare...")
        self.compare_playlist_btn.setToolTip("Compare selected YouTube Music playlist against files on player")
        self.compare_playlist_btn.clicked.connect(self._on_compare_playlist)
        self.remove_playlist_btn = QPushButton("Remove")
        self.remove_playlist_btn.clicked.connect(self._on_remove_playlist)
        pl_actions.addWidget(self.add_playlist_btn)
        pl_actions.addWidget(self.edit_playlist_btn)
        pl_actions.addWidget(self.compare_playlist_btn)
        pl_actions.addWidget(self.remove_playlist_btn)
        pl_actions.addStretch()
        right_layout.addLayout(pl_actions)

        self.main_splitter.addWidget(left_group)
        self.main_splitter.addWidget(right_group)
        self.main_splitter.setSizes([480, 520])
        main_layout.addWidget(self.main_splitter, stretch=1)

        # --- Bottom Status & Log Bar ---
        bottom_group = QGroupBox("Status && Sync Log")
        bottom_layout = QVBoxLayout(bottom_group)

        status_row = QHBoxLayout()
        self.status_label = QLabel("Ready.")
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.retry_failed_btn = QPushButton("Retry Failed")
        self.retry_failed_btn.setVisible(False)
        self.retry_failed_btn.clicked.connect(self._on_retry_failed)
        self.clear_log_btn = QPushButton("Clear Log")
        self.clear_log_btn.clicked.connect(lambda: self.log_output.clear())
        status_row.addWidget(self.status_label, stretch=1)
        status_row.addWidget(self.retry_failed_btn)
        status_row.addWidget(self.clear_log_btn)
        bottom_layout.addLayout(status_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        bottom_layout.addWidget(self.progress_bar)

        self.log_output = QPlainTextEdit()
        self.log_output.setReadOnly(True)
        self.log_output.setMaximumHeight(140)
        bottom_layout.addWidget(self.log_output)

        main_layout.addWidget(bottom_group)

    def _save_config(self) -> None:
        save_config(self.config, self._config_path)

    def _append_log(self, text: str) -> None:
        logger.debug("[UI] %s", text)
        self.log_output.appendPlainText(text)

    def _start_startup_binary_check(self) -> None:
        """Inspect installed managed versions and fetch latest release tags once at startup."""
        self._startup_check_worker = BinaryTaskWorker(task="check_all", parent=self)
        self._startup_check_worker.completed.connect(self._on_startup_binary_check_done)
        self._startup_check_worker.failed.connect(
            lambda err: logger.debug("Startup binary version check failed: %s", err)
        )
        self._startup_check_worker.start()

    def _on_startup_binary_check_done(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        latest = payload.get("latest")
        binaries = payload.get("binaries")
        if isinstance(latest, dict):
            self._latest_versions = dict(latest)
        if isinstance(binaries, ResolvedBinaries):
            self._binary_inventory = binaries
            self._update_banner_dismissed = False
            self._refresh_dependency_banner()

            outdated: list[str] = []
            for item in (binaries.yt_dlp, binaries.ffmpeg, binaries.js_runtime):
                if item.update_available:
                    cur = item.release_stamp or item.version
                    outdated.append(f"{item.name} ({cur} -> {item.latest_version})")
            if outdated:
                self._append_log(f"Updates available: {', '.join(outdated)}")

    def _on_dismiss_update_banner(self) -> None:
        self._update_banner_dismissed = True
        self.dep_banner.setVisible(False)

    def _refresh_dependency_banner(self) -> None:
        bins = resolve_all_binaries(
            fetch_version=False,
            latest_versions=self._latest_versions,
        )
        # Preserve cached installed version strings if paths match.
        if bins.yt_dlp.path == self._binary_inventory.yt_dlp.path:
            bins.yt_dlp.version = self._binary_inventory.yt_dlp.version
        if bins.ffmpeg.path == self._binary_inventory.ffmpeg.path:
            bins.ffmpeg.version = self._binary_inventory.ffmpeg.version
            bins.ffmpeg.release_stamp = self._binary_inventory.ffmpeg.release_stamp
        if bins.js_runtime.path == self._binary_inventory.js_runtime.path:
            bins.js_runtime.version = self._binary_inventory.js_runtime.version
        self._binary_inventory = bins

        missing: list[str] = []
        outdated: list[str] = []
        pending_targets: list[str] = []
        items = [
            (bins.yt_dlp, "yt_dlp", "yt-dlp"),
            (bins.ffmpeg, "ffmpeg", "LGPL ffmpeg"),
            (bins.js_runtime, "deno", "Deno (JS runtime)"),
        ]
        for status, key, display_name in items:
            if not status.available:
                missing.append(display_name)
                pending_targets.append(key)
            elif status.update_available:
                cur = status.release_stamp or status.version
                outdated.append(f"{status.name} ({cur} -> {status.latest_version})")
                pending_targets.append(key)

        self._pending_banner_targets = pending_targets

        if not missing and (not outdated or self._update_banner_dismissed):
            self.dep_banner.setVisible(False)
            return

        parts: list[str] = []
        if missing:
            parts.append(f"Missing required libraries: {', '.join(missing)}.")
        if outdated:
            parts.append(f"Updates available: {', '.join(outdated)}.")
        banner_text = "  •  ".join(parts)
        self.dep_banner_label.setText(banner_text)
        self.dep_banner_label.setToolTip(banner_text)
        if missing and outdated:
            self.banner_action_btn.setText("Install & Update All")
        elif missing:
            self.banner_action_btn.setText("Install All")
        else:
            self.banner_action_btn.setText("Update All")
        self.dismiss_banner_btn.setVisible(not missing)
        self.dep_banner.setVisible(True)

    def _on_banner_update_all(self) -> None:
        if not self._pending_banner_targets:
            return
        if self._binary_worker is not None and self._binary_worker.isRunning():
            return
        self.status_label.setText("Installing / updating libraries...")
        self.banner_action_btn.setEnabled(False)
        self.dismiss_banner_btn.setEnabled(False)

        self._binary_worker = BinaryTaskWorker(
            task="update_all",
            cached_latest=self._latest_versions,
            targets=list(self._pending_banner_targets),
            parent=self,
        )
        self._binary_worker.status_update.connect(self._append_log)
        self._binary_worker.completed.connect(self._on_binary_install_done)
        self._binary_worker.failed.connect(self._on_binary_install_failed)
        self._binary_worker.start()

    def _on_binary_install_done(self, payload: object) -> None:
        self.banner_action_btn.setEnabled(True)
        self.dismiss_banner_btn.setEnabled(True)
        message = str(payload)
        if isinstance(payload, dict):
            message = str(payload.get("message") or "Libraries updated.")
            binaries = payload.get("binaries")
            latest = payload.get("latest")
            if isinstance(latest, dict):
                self._latest_versions = dict(latest)
            if isinstance(binaries, ResolvedBinaries):
                self._binary_inventory = binaries
        self._append_log(message)
        self.status_label.setText(message)
        self._refresh_dependency_banner()

    def _on_binary_install_failed(self, error: str) -> None:
        self.banner_action_btn.setEnabled(True)
        self.dismiss_banner_btn.setEnabled(True)
        self._append_log(f"Dependency install error: {error}")
        self.status_label.setText("Dependency install failed.")
        QMessageBox.warning(self, "Install Failed", error)

    def _on_select_folder(self) -> None:
        start = self.config.target_dir or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "Select Player Music Directory", start)
        if not chosen:
            return
        self.config.target_dir = chosen
        self.target_path_edit.setText(chosen)
        self._save_config()
        self._refresh_player_view()

    def _refresh_player_view(self) -> None:
        self.player_tree.clear()
        is_syncing = self._sync_worker is not None and self._sync_worker.isRunning()
        if not self.config.target_dir:
            self._last_mount_error = ""
            self.player_summary_label.setText("No target folder selected.")
            self.player_summary_label.setToolTip("")
            return

        target = Path(self.config.target_dir).expanduser()
        if not target.is_dir():
            err_msg = f"Directory not mounted or missing: {target}"
            self.player_summary_label.setText("Player not mounted.")
            self.player_summary_label.setToolTip(err_msg)
            if not is_syncing:
                self.status_label.setText(err_msg)
                self.status_label.setToolTip(err_msg)
            if self._last_mount_error != err_msg:
                self._last_mount_error = err_msg
                self._append_log(err_msg)
            return

        self._last_mount_error = ""
        if not is_syncing and self.status_label.text().startswith("Directory not mounted or missing:"):
            self.status_label.setText("Ready.")
            self.status_label.setToolTip("")

        top_level_dir = self.config.resolved_top_level_playlists_dir(target_dir=target)
        folders = scan_player_directory(target, top_level_playlists_dir=top_level_dir)

        total_tracks = 0
        archived_folders = 0
        for folder in folders:
            total_tracks += folder.audio_count
            if folder.has_archive:
                archived_folders += 1
            archive_text = f"Yes ({folder.archive_count})" if folder.has_archive else "No"
            playlist_text = folder.playlist_file.name if folder.playlist_file else "—"
            item = QTreeWidgetItem([folder.name, str(folder.audio_count), archive_text, playlist_text])
            self.player_tree.addTopLevelItem(item)

        summary = f"{len(folders)} folder(s) • {archived_folders} with archive.txt • {total_tracks} track(s)"
        self.player_summary_label.setText(summary)
        self.player_summary_label.setToolTip(summary)

    def _populate_playlists_view(self) -> None:
        self._suppress_playlist_item_signal = True
        try:
            self.playlists_tree.clear()
            for entry in self.config.playlists:
                item = QTreeWidgetItem([entry.name, entry.url])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Checked if entry.enabled else Qt.CheckState.Unchecked)
                self.playlists_tree.addTopLevelItem(item)
        finally:
            self._suppress_playlist_item_signal = False
        self._update_select_all_header_state()

    def _update_select_all_header_state(self) -> None:
        total = len(self.config.playlists)
        if total == 0:
            self.playlists_header.set_check_state(Qt.CheckState.Unchecked, has_items=False)
            return
        enabled_count = sum(1 for entry in self.config.playlists if entry.enabled)
        if enabled_count == total:
            state = Qt.CheckState.Checked
        elif enabled_count == 0:
            state = Qt.CheckState.Unchecked
        else:
            state = Qt.CheckState.PartiallyChecked
        self.playlists_header.set_check_state(state, has_items=True)

    def _on_select_all_playlists_toggled(self, select_all: bool) -> None:
        if not self.config.playlists or not self.playlists_tree.isEnabled():
            return
        target_state = Qt.CheckState.Checked if select_all else Qt.CheckState.Unchecked
        self._suppress_playlist_item_signal = True
        try:
            for row, entry in enumerate(self.config.playlists):
                entry.enabled = select_all
                item = self.playlists_tree.topLevelItem(row)
                if item is not None:
                    item.setCheckState(0, target_state)
        finally:
            self._suppress_playlist_item_signal = False
        self._save_config()
        self._update_select_all_header_state()

    def _on_playlist_check_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._suppress_playlist_item_signal or column != 0:
            return
        index = self.playlists_tree.indexOfTopLevelItem(item)
        if 0 <= index < len(self.config.playlists):
            self.config.playlists[index].enabled = item.checkState(0) == Qt.CheckState.Checked
            self._save_config()
            self._update_select_all_header_state()

    def _select_matching_player_folder(self, playlist_name: str) -> None:
        target_key = sanitize_filename(playlist_name, fallback="").lower()
        self._syncing_selection = True
        try:
            for row in range(self.player_tree.topLevelItemCount()):
                candidate = self.player_tree.topLevelItem(row)
                if candidate is not None and candidate.text(0).strip().lower() == target_key:
                    self.player_tree.setCurrentItem(candidate)
                    return
            self.player_tree.clearSelection()
            self.player_tree.setCurrentItem(None)
        finally:
            self._syncing_selection = False

    def _select_matching_playlist(self, folder_name: str) -> None:
        target_key = folder_name.strip().lower()
        self._syncing_selection = True
        try:
            for row in range(self.playlists_tree.topLevelItemCount()):
                candidate = self.playlists_tree.topLevelItem(row)
                if candidate is None:
                    continue
                entry_key = sanitize_filename(candidate.text(0), fallback="").lower()
                if entry_key == target_key:
                    self.playlists_tree.setCurrentItem(candidate)
                    return
            self.playlists_tree.clearSelection()
            self.playlists_tree.setCurrentItem(None)
        finally:
            self._syncing_selection = False

    def _on_playlist_selection_changed(
        self,
        current: QTreeWidgetItem | None,
        _previous: QTreeWidgetItem | None,
    ) -> None:
        if self._syncing_selection or not self.config.link_selection or current is None:
            return
        self._select_matching_player_folder(current.text(0))

    def _on_player_selection_changed(
        self,
        current: QTreeWidgetItem | None,
        _previous: QTreeWidgetItem | None,
    ) -> None:
        if self._syncing_selection or not self.config.link_selection or current is None:
            return
        self._select_matching_playlist(current.text(0))

    def _sync_linked_selection(self) -> None:
        if not self.config.link_selection:
            return
        current_pl = self.playlists_tree.currentItem()
        if current_pl is not None:
            self._select_matching_player_folder(current_pl.text(0))
            return
        current_folder = self.player_tree.currentItem()
        if current_folder is not None:
            self._select_matching_playlist(current_folder.text(0))

    def _resolve_compare_folder_override(self, target_dir: Path) -> Path | None:
        """When selection is unlinked in Settings and a left folder is selected, compare against that folder."""
        if self.config.link_selection:
            return None
        selected_folder = self.player_tree.currentItem()
        if selected_folder is None:
            return None
        folder_name = selected_folder.text(0).strip()
        return (target_dir / folder_name) if folder_name else None

    def _on_add_playlist(self) -> None:
        bins = resolve_all_binaries()
        dialog = AddPlaylistDialog(
            cookies=self.config.cookies,
            yt_dlp_path=bins.yt_dlp.path,
            parent=self,
        )
        if dialog.exec() == AddPlaylistDialog.DialogCode.Accepted:
            entry = dialog.get_playlist_entry(enabled=True)
            self.config.playlists.append(entry)
            self._save_config()
            self._populate_playlists_view()
            self._append_log(f"Added playlist '{entry.name}' ({entry.url}).")

    def _on_edit_playlist(self) -> None:
        current = self.playlists_tree.currentItem()
        if current is None:
            return
        index = self.playlists_tree.indexOfTopLevelItem(current)
        if not (0 <= index < len(self.config.playlists)):
            return

        existing = self.config.playlists[index]
        bins = resolve_all_binaries()
        dialog = AddPlaylistDialog(
            cookies=self.config.cookies,
            yt_dlp_path=bins.yt_dlp.path,
            existing=existing,
            parent=self,
        )
        if dialog.exec() == AddPlaylistDialog.DialogCode.Accepted:
            self.config.playlists[index] = dialog.get_playlist_entry(enabled=existing.enabled)
            self._save_config()
            self._populate_playlists_view()

    def _on_remove_playlist(self) -> None:
        current = self.playlists_tree.currentItem()
        if current is None:
            return
        index = self.playlists_tree.indexOfTopLevelItem(current)
        if not (0 <= index < len(self.config.playlists)):
            return

        target_entry = self.config.playlists[index]
        reply = QMessageBox.question(
            self,
            "Remove Playlist",
            f"Are you sure you want to remove '{target_entry.name}' from the sync list?\n\n"
            "Files already downloaded on your player will not be deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        removed = self.config.playlists.pop(index)
        self._save_config()
        self._populate_playlists_view()
        self._append_log(f"Removed playlist '{removed.name}' from sync list (files on player untouched).")

    def _on_compare_playlist(self) -> None:
        current = self.playlists_tree.currentItem()
        if current is None:
            QMessageBox.information(
                self,
                "Select a Playlist",
                "Select a playlist in the right column first to compare it with your player.",
            )
            return
        index = self.playlists_tree.indexOfTopLevelItem(current)
        if not (0 <= index < len(self.config.playlists)):
            return

        if not self.config.target_dir or not Path(self.config.target_dir).expanduser().is_dir():
            QMessageBox.warning(
                self,
                "No Target Folder",
                "Please select an existing music directory on your MP3 player before comparing.",
            )
            return

        bins = resolve_all_binaries()
        if not bins.yt_dlp.available or bins.yt_dlp.path is None:
            self._refresh_dependency_banner()
            QMessageBox.warning(
                self,
                "yt-dlp Missing",
                "Managed yt-dlp is required to fetch the YouTube Music playlist for comparison.",
            )
            return

        target_dir = Path(self.config.target_dir).expanduser()
        folder_override = self._resolve_compare_folder_override(target_dir)
        dialog = ComparePlaylistDialog(
            playlist=self.config.playlists[index],
            target_dir=target_dir,
            yt_dlp_path=bins.yt_dlp.path,
            cookies=self.config.cookies,
            folder_override=folder_override,
            parent=self,
        )
        dialog.archive_changed.connect(self._refresh_player_view)
        dialog.exec()

    def _on_open_settings(self) -> None:
        old_placement = self.config.playlist_placement
        old_format = self.config.playlist_format
        old_top_dir = self.config.resolved_top_level_playlists_dir()

        dialog = SettingsDialog(
            self.config,
            binary_inventory=self._binary_inventory,
            latest_versions=self._latest_versions,
            parent=self,
        )
        accepted = dialog.exec() == SettingsDialog.DialogCode.Accepted
        # Keep any library installs/updates performed inside Settings even if Cancel was clicked.
        self._binary_inventory = dialog.binary_inventory
        self._latest_versions = dialog.latest_versions
        self._refresh_dependency_banner()

        if not accepted:
            return

        self.config = dialog.get_updated_config()
        self._save_config()
        self._sync_linked_selection()

        new_top_dir = self.config.resolved_top_level_playlists_dir()
        playlist_layout_changed = (
            old_placement != self.config.playlist_placement
            or old_format != self.config.playlist_format
            or old_top_dir != new_top_dir
        )

        if playlist_layout_changed and self.config.target_dir:
            target = Path(self.config.target_dir).expanduser()
            if target.is_dir():
                migration = detect_and_migrate_playlists(
                    target_dir=target,
                    old_placement=old_placement,
                    new_placement=self.config.playlist_placement,
                    fmt=self.config.playlist_format,
                    old_top_level_dir=old_top_dir,
                    new_top_level_dir=new_top_dir,
                )
                for src, dst in migration.moved:
                    self._append_log(f"Migrated playlist: {src} -> {dst}")
                for err in migration.errors:
                    self._append_log(f"Playlist migration error: {err}")
                if migration.moved:
                    self.status_label.setText(f"Moved {len(migration.moved)} playlist file(s) to new location.")
                    QMessageBox.information(
                        self,
                        "Playlists Migrated",
                        f"Automatically moved {len(migration.moved)} playlist file(s) and updated relative track paths.",
                    )
                self._refresh_player_view()

    def _on_create_folder_playlist(self) -> None:
        if not self.config.target_dir:
            QMessageBox.warning(
                self,
                "No Target Folder",
                "Please select an existing music directory on your MP3 player first.",
            )
            return

        target = Path(self.config.target_dir).expanduser()
        if not target.is_dir():
            QMessageBox.warning(
                self,
                "Target Folder Missing",
                f"Directory not mounted or missing:\n{target}",
            )
            return

        selected = self.player_tree.currentItem()
        if selected is None:
            QMessageBox.information(
                self,
                "Select a Folder",
                "Select a music folder in the left column first to create or update its playlist file.",
            )
            return

        folder_name = selected.text(0).strip()
        folder_path = target / folder_name
        if not folder_path.is_dir():
            QMessageBox.warning(
                self,
                "Folder Not Found",
                f"Folder no longer exists:\n{folder_path}",
            )
            self._refresh_player_view()
            return

        audio_files = [
            p
            for p in folder_path.rglob("*")
            if p.is_file()
            and not any(part.startswith(".") for part in p.relative_to(folder_path).parts)
            and p.suffix.lower() in AUDIO_EXTENSIONS
        ]
        if not audio_files:
            QMessageBox.information(
                self,
                "No Audio Files Found",
                f"'{folder_name}' does not contain any supported audio files.",
            )
            return

        top_level_dir = self.config.resolved_top_level_playlists_dir(target_dir=target)
        dest_file = resolve_playlist_file_path(
            target_dir=target,
            folder_name=folder_name,
            placement=self.config.playlist_placement,
            fmt=self.config.playlist_format,
            top_level_dir=top_level_dir,
        )
        try:
            written = generate_playlist_file(playlist_folder=folder_path, dest_file=dest_file)
        except OSError as exc:
            self._append_log(f"Failed to write playlist for '{folder_name}': {exc}")
            QMessageBox.warning(self, "Playlist Creation Failed", f"Could not write playlist file:\n{exc}")
            return

        msg = f"Updated playlist file for '{folder_name}' ({len(audio_files)} track(s)): {written}"
        self._append_log(msg)
        self.status_label.setText(f"Updated playlist: {written.name} ({len(audio_files)} track(s))")
        self._refresh_player_view()

    def _set_syncing_ui(self, syncing: bool) -> None:
        self.select_folder_btn.setEnabled(not syncing)
        self.settings_btn.setEnabled(not syncing)
        self.create_folder_playlist_btn.setEnabled(not syncing)
        self.add_playlist_btn.setEnabled(not syncing)
        self.edit_playlist_btn.setEnabled(not syncing)
        self.compare_playlist_btn.setEnabled(not syncing)
        self.remove_playlist_btn.setEnabled(not syncing)
        self.playlists_tree.setEnabled(not syncing)
        self.retry_failed_btn.setEnabled(not syncing)
        self.sync_btn.setText("Cancel" if syncing else "Sync Selected")

    def _start_sync(self, playlists: list[PlaylistEntry], heading: str) -> None:
        if not self.config.target_dir or not Path(self.config.target_dir).expanduser().is_dir():
            QMessageBox.warning(
                self,
                "No Target Folder",
                "Please select an existing music directory on your MP3 player before syncing.",
            )
            return

        bins = resolve_all_binaries()
        if not bins.yt_dlp.available or not bins.ffmpeg.available or not bins.js_runtime.available:
            self._refresh_dependency_banner()
            QMessageBox.warning(
                self,
                "Missing Libraries",
                "Managed yt-dlp, LGPL ffmpeg, and Deno are required. Install them from Settings or the banner above.",
            )
            return

        self._last_sync_playlists = list(playlists)
        self._failed_playlists = []
        self.retry_failed_btn.setVisible(False)
        self._set_syncing_ui(True)
        self.progress_bar.setRange(0, 0)  # indeterminate until track list is fetched
        self.status_label.setText("Starting sync...")
        self._append_log(f"--- {heading} ({len(playlists)} playlist(s)) ---")

        assert bins.yt_dlp.path is not None and bins.ffmpeg.path is not None
        self._sync_worker = SyncWorker(
            playlists=playlists,
            config=self.config,
            yt_dlp_path=bins.yt_dlp.path,
            ffmpeg_path=bins.ffmpeg.path,
            js_runtime=bins.js_runtime,
            parent=self,
        )
        self._sync_worker.progress.connect(self._on_sync_progress)
        self._sync_worker.log_line.connect(self._append_log)
        self._sync_worker.playlist_finished.connect(self._on_playlist_finished)
        self._sync_worker.finished_all.connect(self._on_sync_finished_all)
        self._sync_worker.failed.connect(self._on_sync_failed)
        self._sync_worker.start()

    def _on_sync_or_cancel(self) -> None:
        if self._sync_worker is not None and self._sync_worker.isRunning():
            self._sync_worker.request_cancel()
            self.status_label.setText("Canceling sync after current step...")
            self._append_log("Cancel requested by user...")
            return

        enabled_playlists = [p for p in self.config.playlists if p.enabled]
        if not enabled_playlists:
            QMessageBox.information(
                self,
                "No Playlists Selected",
                "Add or check at least one playlist in the right column to synchronize.",
            )
            return

        self._start_sync(enabled_playlists, heading="Starting sync")

    def _on_retry_failed(self) -> None:
        if not self._failed_playlists or (self._sync_worker is not None and self._sync_worker.isRunning()):
            return
        self._start_sync(list(self._failed_playlists), heading="Retrying failed tracks")

    def _on_sync_progress(self, current: int, total: int, message: str) -> None:
        if total <= 0:
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(1)
        else:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(current)
        self.status_label.setText(message)

    def _on_playlist_finished(self, result: PlaylistSyncResult) -> None:
        self._append_log(
            f"[{result.playlist_name}] Done: {result.downloaded} downloaded, "
            f"{result.skipped_archived} skipped, {len(result.failed)} failed."
        )
        self._refresh_player_view()

    def _on_sync_finished_all(self, results: list[PlaylistSyncResult]) -> None:
        self._set_syncing_ui(False)
        total_dl = sum(r.downloaded for r in results)
        total_skip = sum(r.skipped_archived for r in results)
        total_fail = sum(len(r.failed) for r in results)
        was_canceled = any(r.canceled for r in results)

        self._failed_playlists = [
            playlist
            for playlist, res in zip(self._last_sync_playlists, results)
            if res.failed
        ]
        if total_fail > 0 and self._failed_playlists:
            self.retry_failed_btn.setText(f"Retry Failed ({total_fail})")
            self.retry_failed_btn.setVisible(True)
        else:
            self.retry_failed_btn.setVisible(False)

        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if not was_canceled else 0)
        prefix = "Sync canceled" if was_canceled else "Sync complete"
        summary = f"{prefix}: {total_dl} downloaded, {total_skip} skipped, {total_fail} failed."
        self.status_label.setText(summary)
        self._append_log(f"--- {summary} ---")
        self._refresh_player_view()

    def _on_sync_failed(self, error: str) -> None:
        self._set_syncing_ui(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_label.setText(f"Sync failed: {error}")
        self._append_log(f"FATAL SYNC ERROR: {error}")
        QMessageBox.critical(self, "Sync Failed", error)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        if self._sync_worker is not None and self._sync_worker.isRunning():
            self._sync_worker.request_cancel()
            self._sync_worker.wait(5000)
        if self._binary_worker is not None and self._binary_worker.isRunning():
            self._binary_worker.wait(5000)
        if self._startup_check_worker is not None and self._startup_check_worker.isRunning():
            self._startup_check_worker.wait(5000)
        super().closeEvent(event)
