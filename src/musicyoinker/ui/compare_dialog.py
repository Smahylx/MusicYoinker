"""Dialog displaying the intersection and differences between a YT Music playlist and player folder."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from musicyoinker.core.compare import ComparisonItem, PlaylistComparison, compare_playlist
from musicyoinker.core.config import CookieSettings, PlaylistEntry
from musicyoinker.core.scanner import remove_archive_video_ids
from musicyoinker.ui.workers import ComparePlaylistWorker

_STATUS_LABELS: dict[str, str] = {
    "both": "In Both",
    "remote_only": "YouTube Only",
    "local_only": "Player Only",
}

_STATUS_COLORS: dict[str, QColor] = {
    "both": QColor("#22c55e"),
    "remote_only": QColor("#38bdf8"),
    "local_only": QColor("#f59e0b"),
}


class ComparePlaylistDialog(QDialog):
    """Shows intersection (In Both), YouTube-only (pending), and Player-only tracks."""

    archive_changed = Signal()

    def __init__(
        self,
        playlist: PlaylistEntry,
        target_dir: Path,
        yt_dlp_path: Path,
        cookies: CookieSettings,
        folder_override: Path | None = None,
        auto_fetch: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._playlist = playlist
        self._target_dir = target_dir
        self._yt_dlp_path = yt_dlp_path
        self._cookies = cookies
        self._folder_override = folder_override
        self._worker: ComparePlaylistWorker | None = None
        self._comparison: PlaylistComparison | None = None

        initial_folder = folder_override if folder_override is not None else (target_dir / playlist.name)
        if folder_override is not None and folder_override.name != playlist.name:
            self.setWindowTitle(f"Playlist Comparison — {playlist.name} ↔ {folder_override.name}")
        else:
            self.setWindowTitle(f"Playlist Comparison — {playlist.name}")
        self.resize(880, 560)

        root = QVBoxLayout(self)

        # Header info + summary
        self.header_label = QLabel(f"<b>{playlist.name}</b> — {playlist.url}")
        self.header_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.header_label)

        self.summary_label = QLabel("Fetching YouTube Music playlist...")
        root.addWidget(self.summary_label)

        # Filter bar
        filter_row = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter tracks by title, filename, or video ID...")
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.start_compare)
        filter_row.addWidget(self.filter_edit, stretch=1)
        filter_row.addWidget(self.refresh_btn)
        root.addLayout(filter_row)

        # Tabs: All / In Both (Intersection) / YouTube Only / Player Only
        self.tabs = QTabWidget()
        self.all_tree = self._create_tree()
        self.both_tree = self._create_tree()
        self.remote_tree = self._create_tree()
        self.local_tree = self._create_tree()

        self.tabs.addTab(self.all_tree, "All (0)")
        self.tabs.addTab(self.both_tree, "In Both / Intersection (0)")
        self.tabs.addTab(self.remote_tree, "YouTube Only (0)")
        self.tabs.addTab(self.local_tree, "Player Only (0)")
        root.addWidget(self.tabs, stretch=1)

        # Footer buttons
        footer = QHBoxLayout()
        self.folder_label = QLabel(f"Local folder: {initial_folder}")
        self.requeue_btn = QPushButton("Re-queue Selected")
        self.requeue_btn.setToolTip(
            "Remove selected track ID(s) from archive.txt so the next Sync downloads them again"
        )
        self.requeue_btn.setEnabled(False)
        self.requeue_btn.clicked.connect(self._on_requeue_selected)
        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.accept)
        footer.addWidget(self.folder_label, stretch=1)
        footer.addWidget(self.requeue_btn)
        footer.addWidget(self.close_btn)
        root.addLayout(footer)

        for tree in (self.all_tree, self.both_tree, self.remote_tree, self.local_tree):
            tree.itemSelectionChanged.connect(self._update_requeue_button)
        self.tabs.currentChanged.connect(self._update_requeue_button)

        if auto_fetch:
            self.start_compare()

    @staticmethod
    def _create_tree() -> QTreeWidget:
        tree = QTreeWidget()
        tree.setHeaderLabels(["Status", "Track / Title", "Local File", "Video ID", "Match Details"])
        tree.setRootIsDecorated(False)
        tree.setAlternatingRowColors(True)
        tree.setSortingEnabled(True)
        tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        header = tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        return tree

    def start_compare(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self.refresh_btn.setEnabled(False)
        self.summary_label.setText("Fetching YouTube Music playlist via yt-dlp...")

        self._worker = ComparePlaylistWorker(
            playlist=self._playlist,
            target_dir=self._target_dir,
            yt_dlp_path=self._yt_dlp_path,
            cookies=self._cookies,
            folder_override=self._folder_override,
            parent=self,
        )
        self._worker.compared.connect(self.set_comparison)
        self._worker.failed.connect(self._on_compare_failed)
        self._worker.start()

    def _on_compare_failed(self, error: str) -> None:
        self.refresh_btn.setEnabled(True)
        self.summary_label.setText(f"Comparison failed: {error}")

    def set_comparison(self, comparison: PlaylistComparison) -> None:
        self._comparison = comparison
        self.refresh_btn.setEnabled(True)

        self.folder_label.setText(f"Local folder: {comparison.folder_path}")
        self.summary_label.setText(
            f"YouTube: {comparison.remote_count} track(s)  •  "
            f"Player files: {comparison.local_file_count} (archive.txt: {comparison.archive_count})  |  "
            f"In Both: {len(comparison.in_both)}  •  "
            f"YouTube Only: {len(comparison.remote_only)}  •  "
            f"Player Only: {len(comparison.local_only)}"
        )

        self.tabs.setTabText(0, f"All ({len(comparison.all_items)})")
        self.tabs.setTabText(1, f"In Both / Intersection ({len(comparison.in_both)})")
        self.tabs.setTabText(2, f"YouTube Only ({len(comparison.remote_only)})")
        self.tabs.setTabText(3, f"Player Only ({len(comparison.local_only)})")

        self._apply_filter()

    def _populate_tree(self, tree: QTreeWidget, items: list[ComparisonItem], query: str) -> None:
        tree.setSortingEnabled(False)
        tree.clear()
        for entry in items:
            local_name = entry.local_file.name if entry.local_file is not None else "—"
            if query:
                haystack = f"{entry.title} {local_name} {entry.video_id} {entry.match_description}".lower()
                if query not in haystack:
                    continue

            row = QTreeWidgetItem(
                [
                    _STATUS_LABELS[entry.status],
                    entry.title,
                    local_name,
                    entry.video_id or "—",
                    entry.match_description,
                ]
            )
            color = _STATUS_COLORS.get(entry.status)
            if color is not None:
                row.setForeground(0, color)
            tree.addTopLevelItem(row)
        tree.setSortingEnabled(True)

    def _current_tree(self) -> QTreeWidget | None:
        widget = self.tabs.currentWidget()
        return widget if isinstance(widget, QTreeWidget) else None

    def _selected_video_ids(self) -> set[str]:
        tree = self._current_tree()
        if tree is None:
            return set()
        ids: set[str] = set()
        for item in tree.selectedItems():
            vid = item.text(3).strip()
            if vid and vid != "—":
                ids.add(vid)
        return ids

    def _update_requeue_button(self) -> None:
        ids = self._selected_video_ids()
        has_archive = (
            self._comparison is not None
            and (self._comparison.folder_path / "archive.txt").is_file()
        )
        self.requeue_btn.setEnabled(bool(ids) and has_archive)

    def _on_requeue_selected(self) -> None:
        if self._comparison is None:
            return
        ids = self._selected_video_ids()
        if not ids:
            return
        archive_path = self._comparison.folder_path / "archive.txt"
        removed = remove_archive_video_ids(archive_path, ids)
        if removed <= 0:
            QMessageBox.information(
                self,
                "Not in archive.txt",
                "None of the selected track IDs were found in archive.txt.",
            )
            return

        self.archive_changed.emit()
        # Re-compare locally immediately when remote metadata is cached (no network round-trip needed).
        if self._comparison.remote_meta is not None:
            refreshed = compare_playlist(
                playlist=self._playlist,
                target_dir=self._target_dir,
                remote_meta=self._comparison.remote_meta,
                folder_override=self._folder_override,
            )
            self.set_comparison(refreshed)
        else:
            self.start_compare()

    def _apply_filter(self) -> None:
        if self._comparison is None:
            return
        query = self.filter_edit.text().strip().lower()
        self._populate_tree(self.all_tree, self._comparison.all_items, query)
        self._populate_tree(self.both_tree, self._comparison.in_both, query)
        self._populate_tree(self.remote_tree, self._comparison.remote_only, query)
        self._populate_tree(self.local_tree, self._comparison.local_only, query)
        self._update_requeue_button()

    def done(self, result: int) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(5000)
        super().done(result)
