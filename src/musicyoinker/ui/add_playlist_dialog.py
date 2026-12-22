"""Dialog for adding or editing a YouTube Music playlist entry."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from musicyoinker.core.config import CookieSettings, PlaylistEntry
from musicyoinker.core.sanitize import sanitize_filename
from musicyoinker.ui.workers import FetchPlaylistTitleWorker


class AddPlaylistDialog(QDialog):
    """Prompts for a YouTube Music playlist URL and optional custom folder name."""

    def __init__(
        self,
        cookies: CookieSettings,
        yt_dlp_path: Path | None,
        existing: PlaylistEntry | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._cookies = cookies
        self._yt_dlp_path = yt_dlp_path
        self._worker: FetchPlaylistTitleWorker | None = None
        self._accept_after_fetch = False

        self.setWindowTitle("Edit Playlist" if existing else "Add YouTube Music Playlist")
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("https://music.youtube.com/playlist?list=...")
        if existing:
            self.url_edit.setText(existing.url)

        name_row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Leave empty to auto-fetch playlist name via yt-dlp")
        if existing:
            self.name_edit.setText(existing.name)

        self.fetch_btn = QPushButton("Fetch Name")
        self.fetch_btn.clicked.connect(self._on_fetch_clicked)
        name_row.addWidget(self.name_edit)
        name_row.addWidget(self.fetch_btn)

        form.addRow("Playlist URL:", self.url_edit)
        form.addRow("Folder Name:", name_row)
        layout.addLayout(form)

        self.status_label = QLabel("")
        layout.addWidget(self.status_label)

        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.button_box.accepted.connect(self._on_accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.url_edit.setEnabled(not busy)
        self.name_edit.setEnabled(not busy)
        self.fetch_btn.setEnabled(not busy)
        ok_btn = self.button_box.button(QDialogButtonBox.StandardButton.Ok)
        if ok_btn is not None:
            ok_btn.setEnabled(not busy)
        self.status_label.setText(message)

    def _start_fetch(self, accept_on_finish: bool) -> None:
        url = self.url_edit.text().strip()
        if not url.startswith(("http://", "https://")):
            QMessageBox.warning(self, "Invalid URL", "Please enter a valid http(s) playlist URL.")
            return
        if self._yt_dlp_path is None:
            QMessageBox.warning(
                self,
                "yt-dlp Not Found",
                "yt-dlp is not available yet. Enter a folder name manually or install yt-dlp in Settings.",
            )
            return

        self._accept_after_fetch = accept_on_finish
        self._set_busy(True, "Fetching playlist name via yt-dlp...")

        self._worker = FetchPlaylistTitleWorker(
            url=url,
            yt_dlp_path=self._yt_dlp_path,
            cookies=self._cookies,
            parent=self,
        )
        self._worker.fetched.connect(self._on_title_fetched)
        self._worker.failed.connect(self._on_fetch_failed)
        self._worker.start()

    def _on_fetch_clicked(self) -> None:
        self._start_fetch(accept_on_finish=False)

    def _on_title_fetched(self, title: str) -> None:
        self._set_busy(False, f"Fetched playlist name: {title}")
        self.name_edit.setText(sanitize_filename(title, fallback="Playlist"))
        if self._accept_after_fetch:
            self.accept()

    def _on_fetch_failed(self, error: str) -> None:
        self._set_busy(False, "")
        QMessageBox.warning(
            self,
            "Could Not Fetch Playlist Name",
            f"Failed to fetch playlist name automatically:\n{error}\n\nYou can still enter a folder name manually.",
        )

    def _on_accept(self) -> None:
        url = self.url_edit.text().strip()
        if not url.startswith(("http://", "https://")):
            QMessageBox.warning(self, "Invalid URL", "Please enter a valid YouTube / YouTube Music playlist URL.")
            return

        if not self.name_edit.text().strip():
            self._start_fetch(accept_on_finish=True)
            return

        self.accept()

    def done(self, result: int) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(5000)
        super().done(result)

    def get_playlist_entry(self, enabled: bool = True) -> PlaylistEntry:
        clean_name = sanitize_filename(self.name_edit.text().strip(), fallback="Playlist")
        return PlaylistEntry(
            name=clean_name,
            url=self.url_edit.text().strip(),
            enabled=enabled,
        )
