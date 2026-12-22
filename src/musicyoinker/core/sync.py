"""Staged per-track YouTube Music playlist synchronization engine."""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from musicyoinker.core.binaries import BinaryStatus, clean_subprocess_env
from musicyoinker.core.config import AppConfig, CookieSettings, PlaylistEntry
from musicyoinker.core.media import TrackMetadata, process_cover_art, tag_mp3
from musicyoinker.core.playlists import generate_playlist_file, resolve_playlist_file_path
from musicyoinker.core.sanitize import (
    clean_artist_name,
    resolve_track_path,
    sanitize_filename,
    strip_trailing_tags,
)
from musicyoinker.core.scanner import (
    AUDIO_EXTENSIONS,
    append_archive_lines,
    read_archive_video_ids,
)

logger = logging.getLogger(__name__)

THUMBNAIL_EXTENSIONS: tuple[str, ...] = (".webp", ".jpg", ".jpeg", ".png")

_WORD_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)

# Variant keywords that must NOT appear in a search fallback candidate unless present in the original title.
_FORBIDDEN_VARIANT_PHRASES: tuple[str, ...] = (
    "slowed",
    "reverb",
    "nightcore",
    "sped up",
    "speed up",
    "karaoke",
    "instrumental",
    "acoustic",
    "cover",
    "live",
    "1 hour",
    "10 hours",
    "hour loop",
    "looped",
    "mashup",
    "reaction",
    "tutorial",
    "piano version",
    "8d audio",
)
_FORBIDDEN_VARIANT_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(rf"\b{re.escape(phrase)}\b", re.IGNORECASE) for phrase in _FORBIDDEN_VARIANT_PHRASES
)

_GENERIC_UPLOADERS: frozenset[str] = frozenset(
    {
        "various artists",
        "release",
        "topic",
        "unknown",
    }
)

ProgressCallback = Callable[[int, int, str], None]
LogCallback = Callable[[str], None]


@dataclass
class RemoteTrack:
    video_id: str
    title: str
    url: str
    uploader: str = ""
    duration: float | None = None


@dataclass
class PlaylistMetadata:
    title: str
    tracks: list[RemoteTrack] = field(default_factory=list)


@dataclass
class TrackSyncError:
    video_id: str
    title: str
    message: str


@dataclass
class PlaylistSyncResult:
    playlist_name: str
    folder_path: Path
    total_remote: int = 0
    skipped_archived: int = 0
    downloaded: int = 0
    failed: list[TrackSyncError] = field(default_factory=list)
    playlist_file: Path | None = None
    canceled: bool = False


def format_duration(seconds: float) -> str:
    """Format a duration in seconds as a compact human-readable string (e.g. '4m 20s')."""
    total = max(1, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    if minutes > 0:
        return f"{minutes}m {secs}s" if secs else f"{minutes}m"
    return f"{secs}s"


class SyncEtaTracker:
    """Tracks exponential moving average of per-track duration for overall playlist sync ETA."""

    def __init__(self, alpha: float = 0.3) -> None:
        self._alpha = alpha
        self._avg_seconds: float | None = None

    @property
    def avg_seconds_per_track(self) -> float | None:
        return self._avg_seconds

    def record_track(self, duration_seconds: float) -> None:
        clamped = max(0.1, float(duration_seconds))
        if self._avg_seconds is None:
            self._avg_seconds = clamped
        else:
            self._avg_seconds = (self._alpha * clamped) + ((1.0 - self._alpha) * self._avg_seconds)

    def estimate_remaining(self, remaining_tracks: int) -> float | None:
        if remaining_tracks <= 0:
            return 0.0
        if self._avg_seconds is None:
            return None
        return self._avg_seconds * remaining_tracks

    def format_remaining(self, remaining_tracks: int) -> str:
        eta = self.estimate_remaining(remaining_tracks)
        if eta is None or eta <= 0:
            return ""
        return f"~{format_duration(eta)} remaining"


def _parse_optional_duration(raw: Any) -> float | None:
    if raw is None:
        return None
    try:
        val = float(raw)
        return val if val > 0 else None
    except (TypeError, ValueError):
        return None


class SyncCanceledError(Exception):
    """Raised internally when a cancellable yt-dlp operation is canceled by the user."""


def fetch_playlist_metadata(
    url: str,
    yt_dlp_path: Path,
    cookies: CookieSettings | None = None,
    timeout: int = 60,
    cancel_event: threading.Event | None = None,
) -> PlaylistMetadata:
    """Fetch playlist title and flat track list without downloading media."""
    cookie_args = cookies.to_yt_dlp_args() if cookies else []
    cmd = [
        str(yt_dlp_path),
        "--force-ipv4",
        "--flat-playlist",
        "--dump-single-json",
        "--socket-timeout",
        "20",
        *cookie_args,
        url,
    ]
    logger.debug("Running metadata fetch: %s", cmd)
    rc, stdout, stderr = _run_cancellable(cmd, cancel_event=cancel_event, timeout=timeout)
    if cancel_event is not None and cancel_event.is_set():
        raise SyncCanceledError("Canceled by user")
    if rc != 0:
        err = (stderr or stdout or f"yt-dlp exited with code {rc}").strip()
        raise RuntimeError(f"Failed to fetch playlist metadata: {err}")

    try:
        payload: dict[str, Any] = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid JSON returned by yt-dlp: {exc}") from exc

    playlist_title = str(payload.get("title") or "Playlist").strip() or "Playlist"
    raw_entries = payload.get("entries")
    tracks: list[RemoteTrack] = []

    if isinstance(raw_entries, list):
        for entry in raw_entries:
            if not isinstance(entry, dict):
                continue
            video_id = str(entry.get("id") or "").strip()
            if not video_id:
                continue
            title = str(entry.get("title") or video_id).strip()
            if title in ("[Deleted video]", "[Private video]"):
                continue
            track_url = str(entry.get("webpage_url") or entry.get("url") or "").strip()
            if (
                not track_url
                or not track_url.startswith(("http://", "https://"))
                or "music.youtube.com/watch" in track_url
            ):
                track_url = f"https://www.youtube.com/watch?v={video_id}"
            uploader = str(entry.get("uploader") or entry.get("channel") or "").strip()
            duration = _parse_optional_duration(entry.get("duration"))
            tracks.append(
                RemoteTrack(
                    video_id=video_id,
                    title=title,
                    url=track_url,
                    uploader=uploader,
                    duration=duration,
                )
            )
    elif payload.get("id"):
        video_id = str(payload["id"]).strip()
        title = str(payload.get("title") or video_id).strip()
        track_url = str(payload.get("webpage_url") or url).strip()
        uploader = str(payload.get("uploader") or payload.get("channel") or "").strip()
        duration = _parse_optional_duration(payload.get("duration"))
        tracks.append(
            RemoteTrack(
                video_id=video_id,
                title=title,
                url=track_url,
                uploader=uploader,
                duration=duration,
            )
        )

    return PlaylistMetadata(title=playlist_title, tracks=tracks)


def _terminate_process(proc: subprocess.Popen[str]) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _run_cancellable(
    cmd: list[str],
    cancel_event: threading.Event | None = None,
    timeout: float | None = None,
) -> tuple[int, str, str]:
    """Run a subprocess with background pipe draining, clean AppImage env, cancellation, and timeout."""
    logger.debug("Spawning subprocess: %s", cmd)
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=clean_subprocess_env(),
    )
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    def _drain(stream, bucket: list[str]) -> None:
        if stream is None:
            return
        try:
            bucket.append(stream.read())
        finally:
            stream.close()

    t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
    t_out.start()
    t_err.start()

    started = time.monotonic()
    while proc.poll() is None:
        if cancel_event is not None and cancel_event.is_set():
            logger.debug("Terminating subprocess due to cancel_event")
            _terminate_process(proc)
            t_out.join(timeout=2)
            t_err.join(timeout=2)
            return -1, "", "Canceled by user"
        if timeout is not None and (time.monotonic() - started) >= timeout:
            logger.debug("Terminating subprocess after %.1fs timeout", timeout)
            _terminate_process(proc)
            t_out.join(timeout=2)
            t_err.join(timeout=2)
            partial_err = "".join(stderr_chunks).strip()
            partial_out = "".join(stdout_chunks).strip()
            detail = partial_err or partial_out
            msg = f"Timed out after {int(timeout)}s"
            if detail:
                msg = f"{msg} (last output: {detail[-400:]})"
            return -2, partial_out, msg
        time.sleep(0.1)

    t_out.join(timeout=5)
    t_err.join(timeout=5)
    stdout = "".join(stdout_chunks)
    stderr = "".join(stderr_chunks)
    logger.debug("Subprocess exited rc=%s", proc.returncode)
    if stdout.strip():
        logger.debug("Subprocess stdout: %s", stdout.strip())
    if stderr.strip():
        logger.debug("Subprocess stderr: %s", stderr.strip())
    return proc.returncode, stdout, stderr


def _find_first_by_suffix(directory: Path, suffixes: tuple[str, ...]) -> Path | None:
    lower_suffixes = tuple(s.lower() for s in suffixes)
    for item in sorted(directory.iterdir()):
        if item.is_file() and item.suffix.lower() in lower_suffixes:
            return item
    return None


def _extract_metadata(
    info_json: dict[str, Any],
    fallback_title: str,
    fallback_uploader: str,
    playlist_name: str,
) -> TrackMetadata:
    title = str(info_json.get("track") or info_json.get("title") or fallback_title).strip()

    artist_raw = info_json.get("artist")
    if not artist_raw and isinstance(info_json.get("artists"), list) and info_json["artists"]:
        artist_raw = ", ".join(str(a) for a in info_json["artists"] if a)
    if not artist_raw:
        artist_raw = info_json.get("creator")

    uploader_raw = info_json.get("uploader") or info_json.get("channel") or fallback_uploader
    artist = clean_artist_name(
        str(artist_raw) if artist_raw else None,
        str(uploader_raw) if uploader_raw else None,
    )

    album = str(info_json.get("album") or playlist_name).strip() or playlist_name

    year = ""
    if info_json.get("release_year"):
        year = str(info_json["release_year"])
    elif info_json.get("release_date"):
        year = str(info_json["release_date"])[:4]
    elif info_json.get("upload_date"):
        year = str(info_json["upload_date"])[:4]

    return TrackMetadata(title=title, artist=artist, album=album, year=year)


def _build_js_runtime_args(js_runtime: BinaryStatus | None) -> list[str]:
    args: list[str] = ["--remote-components", "ejs:github"]
    if js_runtime is not None:
        rt_spec = js_runtime.to_yt_dlp_js_runtime_arg()
        if rt_spec:
            args.extend(["--js-runtimes", rt_spec])
    return args


def _build_download_attempts(
    video_id: str,
    track_url: str,
    cookie_args: list[str],
) -> list[tuple[str, str, list[str], list[str]]]:
    """Return ordered (label, url, extra_args, cookies_for_attempt) fallback strategies for a track."""
    ytm_url = f"https://music.youtube.com/watch?v={video_id}"
    attempts: list[tuple[str, str, list[str], list[str]]] = [
        ("default", track_url, [], list(cookie_args)),
        ("YouTube Music fallback", ytm_url, [], list(cookie_args)),
        (
            "web client fallback",
            track_url,
            ["--extractor-args", "youtube:player_client=web"],
            list(cookie_args),
        ),
    ]
    if cookie_args:
        attempts.append(("no-cookies fallback", track_url, [], []))
    return attempts


def _tokenize(text: str) -> list[str]:
    return [tok.lower() for tok in _WORD_RE.findall(text or "")]


def _has_forbidden_variant_mismatch(orig_title: str, cand_title: str) -> bool:
    for pattern in _FORBIDDEN_VARIANT_PATTERNS:
        if pattern.search(cand_title) and not pattern.search(orig_title):
            return True
    return False


def find_verified_search_match(
    track: RemoteTrack,
    candidates: list[RemoteTrack],
    disallowed_ids: set[str] | None = None,
) -> RemoteTrack | None:
    """Strictly verify search candidates against title, artist, variant modifiers, and duration.

    Returns the highest-scoring candidate that passes all checks, or None if no candidate
    is a trustworthy match (preventing accidental downloads of wrong songs or remixes).
    """
    blocked = set(disallowed_ids or set())
    if track.video_id:
        blocked.add(track.video_id)

    orig_base_title = strip_trailing_tags(track.title) or track.title
    orig_base_tokens = set(_tokenize(orig_base_title))
    orig_full_tokens = set(_tokenize(track.title))
    if not orig_base_tokens:
        return None

    artist = clean_artist_name(None, track.uploader)
    artist_lower = artist.lower()
    artist_tokens = set(_tokenize(artist)) if artist_lower not in _GENERIC_UPLOADERS else set()

    best_candidate: RemoteTrack | None = None
    best_score: float = -1.0

    for cand in candidates:
        if not cand.video_id or cand.video_id in blocked:
            continue

        # 1. Reject unwanted variant modifiers (slowed, reverb, live, cover, 1 hour, etc.).
        if _has_forbidden_variant_mismatch(track.title, cand.title):
            continue

        cand_title_tokens = set(_tokenize(cand.title))
        cand_uploader = clean_artist_name(None, cand.uploader)
        cand_uploader_tokens = set(_tokenize(cand_uploader))

        # 2. Strict title match: every word from the original base title must appear in candidate title.
        if not orig_base_tokens.issubset(cand_title_tokens):
            continue

        # 3. Strict artist/uploader match (when original artist is known and non-generic):
        #    all artist tokens must appear in either the candidate's channel/uploader OR candidate title.
        artist_in_uploader = bool(artist_tokens) and artist_tokens.issubset(cand_uploader_tokens)
        artist_in_title = bool(artist_tokens) and artist_tokens.issubset(cand_title_tokens)
        if artist_tokens and not (artist_in_uploader or artist_in_title):
            continue

        # 4. Duration verification (when both original and candidate have duration metadata).
        duration_bonus = 0.0
        if track.duration is not None and cand.duration is not None:
            diff = abs(cand.duration - track.duration)
            tolerance = max(15.0, track.duration * 0.12)
            if diff > tolerance:
                continue
            duration_bonus = max(0.0, 20.0 - diff)

        # Score verified candidates to pick the cleanest official/closest upload.
        score = 100.0 + duration_bonus
        if artist_in_uploader:
            score += 30.0
        if cand.uploader.lower().endswith("- topic"):
            score += 20.0
        if orig_full_tokens.issubset(cand_title_tokens):
            score += 15.0
        extra_words = len(cand_title_tokens - orig_full_tokens - artist_tokens)
        score -= extra_words * 2.0

        if score > best_score:
            best_score = score
            best_candidate = cand

    return best_candidate


def _build_search_query(track: RemoteTrack, count: int = 5) -> str:
    artist = clean_artist_name(None, track.uploader)
    title = track.title.strip()
    if artist and artist.lower() not in _GENERIC_UPLOADERS and artist.lower() not in title.lower():
        return f"ytsearch{count}:{artist} {title}"
    return f"ytsearch{count}:{title}"


def search_verified_replacement(
    track: RemoteTrack,
    yt_dlp_path: Path,
    cookies: CookieSettings | None = None,
    disallowed_ids: set[str] | None = None,
    count: int = 5,
    cancel_event: threading.Event | None = None,
) -> RemoteTrack | None:
    """Search YouTube via yt-dlp (`ytsearch5:`) and return a strictly verified matching track."""
    query = _build_search_query(track, count=count)
    try:
        meta = fetch_playlist_metadata(
            query,
            yt_dlp_path=yt_dlp_path,
            cookies=cookies,
            timeout=60,
            cancel_event=cancel_event,
        )
    except SyncCanceledError:
        raise
    except Exception as exc:
        logger.debug("Verified search lookup failed for '%s': %s", track.title, exc)
        return None

    matched = find_verified_search_match(track, meta.tracks, disallowed_ids=disallowed_ids)
    if matched is None:
        logger.debug(
            "Verified search rejected all %d candidate(s) for '%s' (%s)",
            len(meta.tracks),
            track.title,
            [(c.video_id, c.title, c.uploader, c.duration) for c in meta.tracks],
        )
    else:
        logger.debug(
            "Verified search matched '%s' -> [%s] '%s' by '%s'",
            track.title,
            matched.video_id,
            matched.title,
            matched.uploader,
        )
    return matched


def _verify_writable_directory(directory: Path) -> None:
    """Fail fast before downloading if the player mount is read-only or not writable."""
    probe_name = f".musicyoinker_probe_{os.getpid()}"
    probe_path = directory / probe_name
    try:
        probe_path.write_bytes(b"")
        probe_path.unlink()
    except OSError as exc:
        if exc.errno == errno.EROFS:
            raise OSError(
                errno.EROFS,
                f"Target directory is mounted read-only ({directory}). "
                "Safely unmount/reconnect your MP3 player (or run fsck on the SD card) and try again.",
            ) from exc
        raise OSError(
            exc.errno or errno.EACCES,
            f"Target directory is not writable ({directory}): {exc.strerror or exc}",
        ) from exc


def _sleep_cancellable(seconds: float, cancel_event: threading.Event | None) -> bool:
    """Sleep up to `seconds`, returning True if canceled during the wait."""
    if seconds <= 0:
        return bool(cancel_event and cancel_event.is_set())
    if cancel_event is not None:
        return cancel_event.wait(timeout=seconds)
    time.sleep(seconds)
    return False


def sync_playlist(
    playlist: PlaylistEntry,
    config: AppConfig,
    yt_dlp_path: Path,
    ffmpeg_path: Path,
    js_runtime: BinaryStatus | None = None,
    progress_cb: ProgressCallback | None = None,
    log_cb: LogCallback | None = None,
    cancel_event: threading.Event | None = None,
    retry_delay_seconds: float = 1.5,
) -> PlaylistSyncResult:
    """Sync a single YouTube Music playlist into the configured player target directory."""
    if not config.target_dir.strip():
        raise ValueError("Target music directory is not configured.")

    target_dir = Path(config.target_dir).expanduser()
    if not target_dir.is_dir():
        raise FileNotFoundError(f"Target music directory does not exist: {target_dir}")

    _verify_writable_directory(target_dir)

    folder_name = sanitize_filename(playlist.name or "Playlist", fallback="Playlist")
    playlist_folder = target_dir / folder_name
    playlist_folder.mkdir(parents=True, exist_ok=True)
    archive_path = playlist_folder / "archive.txt"

    def log(msg: str) -> None:
        if log_cb:
            log_cb(msg)

    def report(current: int, total: int, msg: str) -> None:
        if progress_cb:
            progress_cb(current, total, msg)

    result = PlaylistSyncResult(playlist_name=folder_name, folder_path=playlist_folder)

    log(f"[{folder_name}] Fetching playlist track list...")
    try:
        meta = fetch_playlist_metadata(
            playlist.url,
            yt_dlp_path=yt_dlp_path,
            cookies=config.cookies,
            cancel_event=cancel_event,
        )
    except SyncCanceledError:
        result.canceled = True
        log(f"[{folder_name}] Sync canceled while fetching playlist track list.")
        return result
    result.total_remote = len(meta.tracks)

    archived_ids = read_archive_video_ids(archive_path)
    archive_lines_cache: list[str] = (
        [
            ln.strip()
            for ln in archive_path.read_text(encoding="utf-8", errors="replace").splitlines()
            if ln.strip()
        ]
        if archive_path.is_file()
        else []
    )
    existing_filenames_lower: set[str] = {
        entry.name.lower() for entry in playlist_folder.iterdir()
    }

    # Deduplicate pending tracks by video_id so playlist duplicates don't spawn redundant yt-dlp runs.
    pending_tracks: list[RemoteTrack] = []
    seen_pending_ids: set[str] = set()
    for track in meta.tracks:
        if track.video_id in archived_ids or track.video_id in seen_pending_ids:
            continue
        seen_pending_ids.add(track.video_id)
        pending_tracks.append(track)
    result.skipped_archived = result.total_remote - len(pending_tracks)

    log(
        f"[{folder_name}] {result.total_remote} tracks found — "
        f"{result.skipped_archived} already archived, {len(pending_tracks)} to download."
    )

    cookie_args = config.cookies.to_yt_dlp_args()
    js_args = _build_js_runtime_args(js_runtime)
    all_playlist_video_ids = {t.video_id for t in meta.tracks}
    total_pending = len(pending_tracks)
    report(0, total_pending, f"[{folder_name}] Starting ({total_pending} new tracks)...")

    ordered_downloaded: list[Path] = []
    eta_tracker = SyncEtaTracker()

    def _run_staged_attempt(
        target_spec: str,
        extra_args: list[str],
        attempt_cookies: list[str],
        track: RemoteTrack,
        index: int,
        track_started: float,
        recovery_note: str = "",
        record_original_id: bool = False,
    ) -> tuple[str, str]:
        """Run one staged yt-dlp download + Pillow/mutagen tag + move + archive commit.

        Returns (outcome, error_message) where outcome is one of:
        'downloaded', 'skipped', 'canceled', 'failed'.
        """
        with tempfile.TemporaryDirectory(prefix="musicyoinker_") as tmp_dir:
            staging = Path(tmp_dir)
            staged_archive = staging / "archive.txt"
            before_count = len(archive_lines_cache)
            if archive_lines_cache:
                staged_archive.write_text("\n".join(archive_lines_cache) + "\n", encoding="utf-8")

            out_template = str(staging / "track.%(ext)s")
            cmd = [
                str(yt_dlp_path),
                "--force-ipv4",
                "--no-playlist",
                "--socket-timeout",
                "20",
                "--download-archive",
                str(staged_archive),
                "-f",
                "bestaudio/best",
                "--extract-audio",
                "--audio-format",
                "mp3",
                "--audio-quality",
                f"{config.mp3_bitrate_kbps}K",
                "--write-thumbnail",
                "--write-info-json",
                "--no-write-playlist-metafiles",
                "--no-embed-thumbnail",
                "--no-embed-metadata",
                "--ffmpeg-location",
                str(ffmpeg_path.parent),
                *js_args,
                *extra_args,
                "-o",
                out_template,
                *attempt_cookies,
                target_spec,
            ]

            rc, stdout, stderr = _run_cancellable(cmd, cancel_event=cancel_event)
            if cancel_event is not None and cancel_event.is_set():
                return "canceled", "Canceled by user"

            if rc != 0:
                return "failed", stderr.strip() or f"yt-dlp exited with code {rc}"

            mp3_staged = _find_first_by_suffix(staging, (".mp3",))
            if mp3_staged is None:
                combined_out = f"{stdout}\n{stderr}".lower()
                if "already been recorded in the archive" in combined_out:
                    if record_original_id and track.video_id:
                        orig_line = f"youtube {track.video_id}"
                        append_archive_lines(archive_path, [orig_line])
                        archive_lines_cache.append(orig_line)
                    result.skipped_archived += 1
                    log(f"[{folder_name}] Skipped (matched yt-dlp archive): {track.title}")
                    report(index, total_pending, f"Skipped archived ({index}/{total_pending}): {track.title}")
                    return "skipped", ""
                return "failed", "No MP3 output produced by yt-dlp/ffmpeg."

            new_archive_lines: list[str] = []
            if staged_archive.is_file():
                after_lines = [
                    ln.strip()
                    for ln in staged_archive.read_text(encoding="utf-8", errors="replace").splitlines()
                    if ln.strip()
                ]
                if len(after_lines) > before_count:
                    new_archive_lines = after_lines[before_count:]

            info_data: dict[str, Any] = {}
            info_file = _find_first_by_suffix(staging, (".json",))
            if info_file is not None:
                try:
                    info_data = json.loads(info_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    info_data = {}

            downloaded_id = str(info_data.get("id") or track.video_id).strip()
            track_meta = _extract_metadata(
                info_json=info_data,
                fallback_title=track.title,
                fallback_uploader=track.uploader,
                playlist_name=folder_name,
            )

            cover_jpeg: bytes | None = None
            thumb_file = _find_first_by_suffix(staging, THUMBNAIL_EXTENSIONS)
            if thumb_file is not None:
                try:
                    cover_jpeg = process_cover_art(thumb_file, resolution=config.cover_resolution)
                except Exception as thumb_exc:
                    log(f"[{folder_name}] Warning: cover art skipped for {track.title}: {thumb_exc}")

            tag_mp3(mp3_staged, metadata=track_meta, cover_jpeg=cover_jpeg)

            dest_path = resolve_track_path(
                folder=playlist_folder,
                title=track_meta.title,
                video_id=downloaded_id,
                ext="mp3",
                existing_lower=existing_filenames_lower,
            )
            shutil.move(str(mp3_staged), str(dest_path))
            existing_filenames_lower.add(dest_path.name.lower())

            # Commit exact yt-dlp archive lines only after MP3 lands safely on the player.
            lines_to_commit = list(new_archive_lines)
            if not lines_to_commit:
                extractor = str(info_data.get("extractor_key") or "youtube").lower()
                lines_to_commit.append(f"{extractor} {downloaded_id}")

            # When recovered via verified search, also archive the original dead playlist ID
            # so future syncs skip it immediately.
            if record_original_id and track.video_id:
                existing_ids = {ln.split()[-1] for ln in lines_to_commit if ln.split()}
                if track.video_id not in existing_ids:
                    lines_to_commit.append(f"youtube {track.video_id}")

            append_archive_lines(archive_path, lines_to_commit)
            archive_lines_cache.extend(lines_to_commit)

            ordered_downloaded.append(dest_path)
            result.downloaded += 1
            eta_tracker.record_track(time.monotonic() - track_started)
            remaining_after = total_pending - index
            eta_after = eta_tracker.format_remaining(remaining_after)
            eta_after_suffix = f" ({eta_after})" if eta_after else ""
            if recovery_note:
                log(f"[{folder_name}] Recovered '{track.title}' via {recovery_note}.")
            report(index, total_pending, f"Synced {index}/{total_pending}: {dest_path.name}{eta_after_suffix}")
            return "downloaded", ""

    for index, track in enumerate(pending_tracks, start=1):
        if cancel_event is not None and cancel_event.is_set():
            result.canceled = True
            log(f"[{folder_name}] Sync canceled.")
            break

        remaining_before = total_pending - (index - 1)
        eta_text = eta_tracker.format_remaining(remaining_before)
        eta_suffix = f" ({eta_text})" if eta_text else ""
        status_msg = f"Downloading track {index} of {total_pending} from {folder_name}: {track.title}{eta_suffix}"
        report(index - 1, total_pending, status_msg)
        log(f"[{folder_name}] ({index}/{total_pending}) {track.title} [{track.video_id}]")
        track_started = time.monotonic()

        try:
            attempts = _build_download_attempts(track.video_id, track.url, cookie_args)
            outcome = "failed"
            last_error = ""

            for attempt_idx, (attempt_label, attempt_url, extra_args, attempt_cookies) in enumerate(attempts):
                if cancel_event is not None and cancel_event.is_set():
                    result.canceled = True
                    log(f"[{folder_name}] Sync canceled.")
                    break

                if attempt_idx > 0:
                    log(f"[{folder_name}] Retrying '{track.title}' ({attempt_label})...")
                    if _sleep_cancellable(retry_delay_seconds, cancel_event):
                        result.canceled = True
                        log(f"[{folder_name}] Sync canceled during retry wait.")
                        break

                outcome, err = _run_staged_attempt(
                    target_spec=attempt_url,
                    extra_args=extra_args,
                    attempt_cookies=attempt_cookies,
                    track=track,
                    index=index,
                    track_started=track_started,
                    recovery_note=attempt_label if attempt_idx > 0 else "",
                )
                if outcome == "canceled":
                    result.canceled = True
                    log(f"[{folder_name}] Sync canceled during download.")
                    break
                if outcome in ("downloaded", "skipped"):
                    break
                last_error = err

            # Verified YouTube search fallback (checks title, artist, modifiers, and duration).
            if outcome == "failed" and not result.canceled and config.enable_search_fallback:
                log(f"[{folder_name}] Searching verified replacement for '{track.title}'...")
                other_ids = all_playlist_video_ids - {track.video_id}
                verified = search_verified_replacement(
                    track=track,
                    yt_dlp_path=yt_dlp_path,
                    cookies=config.cookies,
                    disallowed_ids=other_ids,
                    cancel_event=cancel_event,
                )
                if verified is not None:
                    log(
                        f"[{folder_name}] Verified search match for '{track.title}': "
                        f"[{verified.video_id}] '{verified.title}'"
                    )
                    rep_attempts: list[tuple[str, list[str]]] = [
                        (f"verified search [{verified.video_id}]", list(cookie_args))
                    ]
                    if cookie_args:
                        rep_attempts.append((f"verified search [{verified.video_id}] (no cookies)", []))
                    for rep_label, rep_cookies in rep_attempts:
                        outcome, err = _run_staged_attempt(
                            target_spec=verified.url,
                            extra_args=[],
                            attempt_cookies=rep_cookies,
                            track=track,
                            index=index,
                            track_started=track_started,
                            recovery_note=rep_label,
                            record_original_id=True,
                        )
                        if outcome == "canceled":
                            result.canceled = True
                            break
                        if outcome in ("downloaded", "skipped"):
                            break
                        last_error = err
                else:
                    log(f"[{folder_name}] No strictly matching search result found for '{track.title}'.")

            if result.canceled:
                break
            if outcome not in ("downloaded", "skipped"):
                raise RuntimeError(last_error or "Track download failed after fallback retries.")
        except SyncCanceledError:
            result.canceled = True
            log(f"[{folder_name}] Sync canceled.")
            break
        except OSError as exc:
            err_msg = str(exc)
            result.failed.append(TrackSyncError(video_id=track.video_id, title=track.title, message=err_msg))
            log(f"[{folder_name}] Error on '{track.title}': {err_msg}")
            if exc.errno == errno.EROFS:
                log(f"[{folder_name}] Stopping sync because the player filesystem became read-only.")
                result.canceled = True
                break
        except Exception as exc:
            err_msg = str(exc)
            result.failed.append(TrackSyncError(video_id=track.video_id, title=track.title, message=err_msg))
            log(f"[{folder_name}] Error on '{track.title}': {err_msg}")

    # Generate/update the .m3u/.m3u8 playlist file for all audio files currently in the folder.
    top_level_dir = config.resolved_top_level_playlists_dir(target_dir=target_dir)
    dest_playlist = resolve_playlist_file_path(
        target_dir=target_dir,
        folder_name=folder_name,
        placement=config.playlist_placement,
        fmt=config.playlist_format,
        top_level_dir=top_level_dir,
    )
    if any(p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS for p in playlist_folder.iterdir()):
        result.playlist_file = generate_playlist_file(
            playlist_folder=playlist_folder,
            dest_file=dest_playlist,
            ordered_tracks=ordered_downloaded if result.skipped_archived == 0 else None,
        )
        log(f"[{folder_name}] Updated playlist file: {result.playlist_file}")

    return result
