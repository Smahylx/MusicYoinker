"""Scanning player target directories and managing yt-dlp archive.txt files."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mp3",
        ".flac",
        ".m4a",
        ".aac",
        ".ogg",
        ".oga",
        ".opus",
        ".wav",
        ".wma",
        ".alac",
        ".aiff",
        ".aif",
        ".ape",
        ".wv",
        ".mpc",
        ".m4b",
        ".dsf",
        ".dff",
    }
)
PLAYLIST_EXTENSIONS: tuple[str, ...] = (".m3u8", ".m3u")


@dataclass
class PlayerFolderInfo:
    name: str
    path: Path
    has_archive: bool
    archive_count: int
    audio_count: int
    mp3_count: int
    playlist_file: Path | None = None


def read_archive_video_ids(archive_path: Path) -> set[str]:
    """Read video IDs from a standard yt-dlp archive.txt ('youtube <id>' per line)."""
    if not archive_path.is_file():
        return set()

    ids: set[str] = set()
    for raw_line in archive_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            ids.add(parts[1])
        else:
            ids.add(parts[0])
    return ids


def append_archive_lines(archive_path: Path, lines: list[str]) -> None:
    """Append exact canonical archive lines produced by yt-dlp to archive.txt."""
    cleaned = [line.strip() for line in lines if line.strip()]
    if not cleaned:
        return

    archive_path.parent.mkdir(parents=True, exist_ok=True)
    needs_leading_newline = False
    if archive_path.exists() and archive_path.stat().st_size > 0:
        with archive_path.open("rb") as handle:
            handle.seek(-1, 2)
            needs_leading_newline = handle.read(1) != b"\n"

    with archive_path.open("a", encoding="utf-8") as handle:
        if needs_leading_newline:
            handle.write("\n")
        for line in cleaned:
            handle.write(f"{line}\n")


def append_archive_entry(archive_path: Path, video_id: str, extractor: str = "youtube") -> None:
    """Append a single yt-dlp-compatible entry to archive.txt."""
    append_archive_lines(archive_path, [f"{extractor.lower()} {video_id}"])


def remove_archive_video_ids(archive_path: Path, video_ids: set[str]) -> int:
    """Remove matching video IDs from archive.txt so tracks can be re-downloaded. Returns count removed."""
    targets = {vid.strip() for vid in video_ids if vid and vid.strip()}
    if not targets or not archive_path.is_file():
        return 0

    kept: list[str] = []
    removed = 0
    for raw_line in archive_path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            kept.append(raw_line)
            continue
        parts = stripped.split()
        vid = parts[1] if len(parts) >= 2 else parts[0]
        if vid in targets:
            removed += 1
        else:
            kept.append(raw_line)

    if removed > 0:
        content = ("\n".join(kept) + "\n") if kept else ""
        archive_path.write_text(content, encoding="utf-8")
    return removed


def _find_playlist_file_for_folder(
    folder: Path,
    top_level_playlists_dir: Path | None = None,
) -> Path | None:
    """Locate an existing .m3u8/.m3u file for a synced playlist folder."""
    for ext in PLAYLIST_EXTENSIONS:
        candidate = folder / f"{folder.name}{ext}"
        if candidate.is_file():
            return candidate
    if top_level_playlists_dir is not None and top_level_playlists_dir.is_dir():
        for ext in PLAYLIST_EXTENSIONS:
            candidate = top_level_playlists_dir / f"{folder.name}{ext}"
            if candidate.is_file():
                return candidate
    return None


def scan_player_directory(
    target_dir: Path,
    top_level_playlists_dir: Path | None = None,
) -> list[PlayerFolderInfo]:
    """Scan immediate subdirectories of target_dir for music playlists and archive.txt files."""
    if not target_dir.is_dir():
        return []

    folders: list[PlayerFolderInfo] = []
    resolved_top = top_level_playlists_dir.resolve() if top_level_playlists_dir else None

    for child in sorted(target_dir.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        if resolved_top is not None and child.resolve() == resolved_top:
            continue

        archive_path = child / "archive.txt"
        has_archive = archive_path.is_file()
        archive_count = len(read_archive_video_ids(archive_path)) if has_archive else 0

        audio_count = 0
        mp3_count = 0
        for item in child.rglob("*"):
            if not item.is_file() or item.name.startswith("."):
                continue
            suffix = item.suffix.lower()
            if suffix in AUDIO_EXTENSIONS:
                audio_count += 1
            if suffix == ".mp3":
                mp3_count += 1

        playlist_file = _find_playlist_file_for_folder(child, top_level_playlists_dir)
        folders.append(
            PlayerFolderInfo(
                name=child.name,
                path=child,
                has_archive=has_archive,
                archive_count=archive_count,
                audio_count=audio_count,
                mp3_count=mp3_count,
                playlist_file=playlist_file,
            )
        )

    return folders
