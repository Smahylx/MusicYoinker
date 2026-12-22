"""Playlist comparison (intersection & diff) between a YouTube Music playlist and a player folder."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from musicyoinker.core.config import PlaylistEntry
from musicyoinker.core.sanitize import sanitize_filename, strip_trailing_tags
from musicyoinker.core.scanner import AUDIO_EXTENSIONS, read_archive_video_ids
from musicyoinker.core.sync import PlaylistMetadata

ComparisonStatus = Literal["both", "remote_only", "local_only"]
MatchSource = Literal["archive+file", "archive_only", "duplicate", "filename", "remote_only", "local_only"]

_BRACKET_ID_RE = re.compile(r"\s*\[([^\[\]]+)\]\s*$")


@dataclass
class ComparisonItem:
    status: ComparisonStatus
    match_source: MatchSource
    title: str
    video_id: str = ""
    uploader: str = ""
    local_file: Path | None = None

    @property
    def match_description(self) -> str:
        mapping = {
            "archive+file": "Synced (archive.txt + file)",
            "archive_only": "In archive.txt (file missing or renamed)",
            "duplicate": "Duplicate in YouTube playlist",
            "filename": "Matched by filename (not in archive.txt)",
            "remote_only": "Not on player yet",
            "local_only": "Only on player (not in YT playlist)",
        }
        return mapping[self.match_source]


@dataclass
class PlaylistComparison:
    playlist_name: str
    playlist_url: str
    folder_path: Path
    remote_count: int = 0
    local_file_count: int = 0
    archive_count: int = 0
    in_both: list[ComparisonItem] = field(default_factory=list)
    remote_only: list[ComparisonItem] = field(default_factory=list)
    local_only: list[ComparisonItem] = field(default_factory=list)
    remote_meta: PlaylistMetadata | None = None

    @property
    def all_items(self) -> list[ComparisonItem]:
        return [*self.in_both, *self.remote_only, *self.local_only]


def _normalize_stem(stem: str) -> str:
    without_id = _BRACKET_ID_RE.sub("", stem)
    return sanitize_filename(without_id, fallback="").lower()


def _normalize_base_title(text: str) -> str:
    """Normalize title with trailing parenthetical/bracket tags removed (e.g. '(HardTekk)')."""
    return sanitize_filename(strip_trailing_tags(text), fallback="").lower()


def _extract_bracket_id(stem: str) -> str | None:
    match = _BRACKET_ID_RE.search(stem)
    return match.group(1).strip() if match else None


def compare_playlist(
    playlist: PlaylistEntry,
    target_dir: Path,
    remote_meta: PlaylistMetadata,
    folder_override: Path | None = None,
) -> PlaylistComparison:
    """Compare remote YouTube Music playlist entries against local files and archive.txt."""
    folder_name = sanitize_filename(playlist.name or remote_meta.title or "Playlist", fallback="Playlist")
    folder_path = folder_override if folder_override is not None else (target_dir / folder_name)

    archived_ids: set[str] = set()
    local_files: list[Path] = []

    if folder_path.is_dir():
        archived_ids = read_archive_video_ids(folder_path / "archive.txt")
        local_files = sorted(
            (
                p
                for p in folder_path.rglob("*")
                if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in AUDIO_EXTENSIONS
            ),
            key=lambda p: p.name.lower(),
        )

    by_bracket_id: dict[str, list[Path]] = {}
    by_norm_title: dict[str, list[Path]] = {}
    by_base_title: dict[str, list[Path]] = {}
    for file_path in local_files:
        bracket_id = _extract_bracket_id(file_path.stem)
        if bracket_id:
            by_bracket_id.setdefault(bracket_id, []).append(file_path)
        norm = _normalize_stem(file_path.stem)
        if norm:
            by_norm_title.setdefault(norm, []).append(file_path)
        base = _normalize_base_title(file_path.stem)
        if base:
            by_base_title.setdefault(base, []).append(file_path)

    consumed_local: set[Path] = set()

    def _claim_first_unused(candidates: list[Path]) -> Path | None:
        for candidate in candidates:
            if candidate not in consumed_local:
                consumed_local.add(candidate)
                return candidate
        return None

    def _find_local_match(video_id: str, title: str) -> Path | None:
        # 1. Exact [video_id] suffix in filename.
        if video_id and video_id in by_bracket_id:
            found = _claim_first_unused(by_bracket_id[video_id])
            if found is not None:
                return found

        norm_title = sanitize_filename(title, fallback="").lower()
        if not norm_title:
            return None

        # 2. Exact sanitized title filename match (MusicYoinker title-only pattern).
        if norm_title in by_norm_title:
            found = _claim_first_unused(by_norm_title[norm_title])
            if found is not None:
                return found

        # 3. Fallback for pre-existing "Artist - Title.ext" filenames.
        suffix = f" - {norm_title}"
        for norm_stem, paths in by_norm_title.items():
            if norm_stem.endswith(suffix):
                found = _claim_first_unused(paths)
                if found is not None:
                    return found

        # 4. Fallback for recovered/variant filenames with trailing tags like "(HARDTEKK)".
        base_title = _normalize_base_title(title)
        if base_title and base_title in by_base_title:
            found = _claim_first_unused(by_base_title[base_title])
            if found is not None:
                return found

        if base_title:
            base_suffix = f" - {base_title}"
            for norm_base, paths in by_base_title.items():
                if norm_base.endswith(base_suffix):
                    found = _claim_first_unused(paths)
                    if found is not None:
                        return found

        return None

    in_both: list[ComparisonItem] = []
    remote_only: list[ComparisonItem] = []
    seen_remote_ids: dict[str, Path | None] = {}

    for track in remote_meta.tracks:
        if track.video_id and track.video_id in seen_remote_ids:
            in_both.append(
                ComparisonItem(
                    status="both",
                    match_source="duplicate",
                    title=track.title,
                    video_id=track.video_id,
                    uploader=track.uploader,
                    local_file=seen_remote_ids[track.video_id],
                )
            )
            continue

        in_archive = track.video_id in archived_ids
        matched_file = _find_local_match(track.video_id, track.title)
        if track.video_id:
            seen_remote_ids[track.video_id] = matched_file

        if in_archive and matched_file is not None:
            in_both.append(
                ComparisonItem(
                    status="both",
                    match_source="archive+file",
                    title=track.title,
                    video_id=track.video_id,
                    uploader=track.uploader,
                    local_file=matched_file,
                )
            )
        elif in_archive:
            in_both.append(
                ComparisonItem(
                    status="both",
                    match_source="archive_only",
                    title=track.title,
                    video_id=track.video_id,
                    uploader=track.uploader,
                    local_file=None,
                )
            )
        elif matched_file is not None:
            in_both.append(
                ComparisonItem(
                    status="both",
                    match_source="filename",
                    title=track.title,
                    video_id=track.video_id,
                    uploader=track.uploader,
                    local_file=matched_file,
                )
            )
        else:
            remote_only.append(
                ComparisonItem(
                    status="remote_only",
                    match_source="remote_only",
                    title=track.title,
                    video_id=track.video_id,
                    uploader=track.uploader,
                    local_file=None,
                )
            )

    local_only: list[ComparisonItem] = [
        ComparisonItem(
            status="local_only",
            match_source="local_only",
            title=file_path.stem,
            video_id=_extract_bracket_id(file_path.stem) or "",
            local_file=file_path,
        )
        for file_path in local_files
        if file_path not in consumed_local
    ]

    return PlaylistComparison(
        playlist_name=folder_name,
        playlist_url=playlist.url,
        folder_path=folder_path,
        remote_count=len(remote_meta.tracks),
        local_file_count=len(local_files),
        archive_count=len(archived_ids),
        in_both=in_both,
        remote_only=remote_only,
        local_only=local_only,
        remote_meta=remote_meta,
    )
