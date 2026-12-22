"""Background QThread workers for non-blocking sync, metadata fetch, and binary management."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QThread, Signal

from musicyoinker.core.binaries import (
    BinaryStatus,
    ResolvedBinaries,
    download_deno,
    download_lgpl_ffmpeg,
    download_yt_dlp,
    fetch_latest_versions,
    resolve_all_binaries,
    update_yt_dlp,
)
from musicyoinker.core.compare import PlaylistComparison, compare_playlist
from musicyoinker.core.config import AppConfig, CookieSettings, PlaylistEntry
from musicyoinker.core.sync import PlaylistSyncResult, SyncCanceledError, fetch_playlist_metadata, sync_playlist


class SyncWorker(QThread):
    """Synchronizes a list of enabled playlists sequentially off the UI thread."""

    progress = Signal(int, int, str)
    log_line = Signal(str)
    playlist_finished = Signal(object)  # PlaylistSyncResult
    finished_all = Signal(list)  # list[PlaylistSyncResult]
    failed = Signal(str)

    def __init__(
        self,
        playlists: list[PlaylistEntry],
        config: AppConfig,
        yt_dlp_path: Path,
        ffmpeg_path: Path,
        js_runtime: BinaryStatus | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._playlists = list(playlists)
        self._config = config
        self._yt_dlp_path = yt_dlp_path
        self._ffmpeg_path = ffmpeg_path
        self._js_runtime = js_runtime
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        results: list[PlaylistSyncResult] = []
        try:
            for playlist in self._playlists:
                if self._cancel_event.is_set():
                    break
                result = sync_playlist(
                    playlist=playlist,
                    config=self._config,
                    yt_dlp_path=self._yt_dlp_path,
                    ffmpeg_path=self._ffmpeg_path,
                    js_runtime=self._js_runtime,
                    progress_cb=self.progress.emit,
                    log_cb=self.log_line.emit,
                    cancel_event=self._cancel_event,
                )
                results.append(result)
                self.playlist_finished.emit(result)
            self.finished_all.emit(results)
        except Exception as exc:
            self.failed.emit(str(exc))


class FetchPlaylistTitleWorker(QThread):
    """Fetches a YouTube Music playlist title asynchronously for AddPlaylistDialog."""

    fetched = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        url: str,
        yt_dlp_path: Path,
        cookies: CookieSettings,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._url = url
        self._yt_dlp_path = yt_dlp_path
        self._cookies = cookies
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            meta = fetch_playlist_metadata(
                url=self._url,
                yt_dlp_path=self._yt_dlp_path,
                cookies=self._cookies,
                cancel_event=self._cancel_event,
            )
            self.fetched.emit(meta.title)
        except SyncCanceledError:
            return
        except Exception as exc:
            self.failed.emit(str(exc))


BinaryTaskKind = Literal[
    "update_yt_dlp",
    "download_yt_dlp",
    "download_ffmpeg",
    "download_deno",
    "update_all",
    "check_all",
    "check_local",
]


class BinaryTaskWorker(QThread):
    """Runs managed binary download, update, or version inspection tasks off the UI thread."""

    status_update = Signal(str)
    completed = Signal(object)  # dict payload: {"message": str, "binaries": ResolvedBinaries, "latest": dict[str, str]}
    failed = Signal(str)

    def __init__(
        self,
        task: BinaryTaskKind,
        cached_latest: dict[str, str] | None = None,
        targets: list[str] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._task = task
        self._cached_latest = dict(cached_latest) if cached_latest else {}
        self._targets = list(targets) if targets is not None else None

    def run(self) -> None:
        try:
            latest = dict(self._cached_latest)
            message = ""

            if self._task == "check_all":
                latest = fetch_latest_versions()
                binaries: ResolvedBinaries = resolve_all_binaries(
                    fetch_version=True,
                    latest_versions=latest,
                )
                self.completed.emit({"message": "", "binaries": binaries, "latest": latest})
                return

            if self._task == "check_local":
                binaries = resolve_all_binaries(
                    fetch_version=True,
                    latest_versions=latest,
                )
                self.completed.emit({"message": "", "binaries": binaries, "latest": latest})
                return

            if self._task == "update_yt_dlp":
                message = update_yt_dlp(progress_cb=self.status_update.emit)
            elif self._task == "download_yt_dlp":
                download_yt_dlp(progress_cb=self.status_update.emit)
                message = "Installed yt-dlp."
            elif self._task == "download_ffmpeg":
                download_lgpl_ffmpeg(progress_cb=self.status_update.emit)
                message = "Installed LGPL ffmpeg."
            elif self._task == "download_deno":
                download_deno(progress_cb=self.status_update.emit)
                message = "Installed Deno JS runtime."
            elif self._task == "update_all":
                target_keys = self._targets
                if target_keys is None:
                    current = resolve_all_binaries(fetch_version=True, latest_versions=latest)
                    target_keys = []
                    if not current.yt_dlp.available or current.yt_dlp.update_available:
                        target_keys.append("yt_dlp")
                    if not current.ffmpeg.available or current.ffmpeg.update_available:
                        target_keys.append("ffmpeg")
                    if not current.js_runtime.available or current.js_runtime.update_available:
                        target_keys.append("deno")

                updated_names: list[str] = []
                if "yt_dlp" in target_keys:
                    update_yt_dlp(progress_cb=self.status_update.emit)
                    updated_names.append("yt-dlp")
                if "ffmpeg" in target_keys:
                    download_lgpl_ffmpeg(progress_cb=self.status_update.emit)
                    updated_names.append("LGPL ffmpeg")
                if "deno" in target_keys:
                    download_deno(progress_cb=self.status_update.emit)
                    updated_names.append("Deno")
                message = (
                    f"Updated libraries: {', '.join(updated_names)}."
                    if updated_names
                    else "All libraries are already up to date."
                )

            binaries = resolve_all_binaries(fetch_version=True, latest_versions=latest)
            self.completed.emit({"message": message, "binaries": binaries, "latest": latest})
        except Exception as exc:
            self.failed.emit(str(exc))


class ComparePlaylistWorker(QThread):
    """Fetches a YouTube Music playlist and computes its intersection/diff with the local folder."""

    compared = Signal(object)  # PlaylistComparison
    failed = Signal(str)

    def __init__(
        self,
        playlist: PlaylistEntry,
        target_dir: Path,
        yt_dlp_path: Path,
        cookies: CookieSettings,
        folder_override: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._playlist = playlist
        self._target_dir = target_dir
        self._yt_dlp_path = yt_dlp_path
        self._cookies = cookies
        self._folder_override = folder_override
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        try:
            meta = fetch_playlist_metadata(
                url=self._playlist.url,
                yt_dlp_path=self._yt_dlp_path,
                cookies=self._cookies,
                cancel_event=self._cancel_event,
            )
            comparison: PlaylistComparison = compare_playlist(
                playlist=self._playlist,
                target_dir=self._target_dir,
                remote_meta=meta,
                folder_override=self._folder_override,
            )
            self.compared.emit(comparison)
        except SyncCanceledError:
            return
        except Exception as exc:
            self.failed.emit(str(exc))
