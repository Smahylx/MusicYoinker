"""M3U / M3U8 playlist generation, placement resolution, and automatic migration."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from musicyoinker.core.config import PlaylistFormat, PlaylistPlacement
from musicyoinker.core.scanner import AUDIO_EXTENSIONS, PLAYLIST_EXTENSIONS


@dataclass
class MigrationResult:
    moved: list[tuple[Path, Path]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def resolve_playlist_file_path(
    target_dir: Path,
    folder_name: str,
    placement: PlaylistPlacement,
    fmt: PlaylistFormat = "m3u8",
    top_level_dir: Path | None = None,
) -> Path:
    """Compute the destination .m3u/.m3u8 path for a synced playlist folder."""
    ext = fmt.lstrip(".")
    if placement == "top_level":
        root = top_level_dir if top_level_dir is not None else (target_dir.parent / "Playlists")
        return root / f"{folder_name}.{ext}"
    return target_dir / folder_name / f"{folder_name}.{ext}"


def to_m3u_relative_path(track_path: Path, playlist_dir: Path) -> str:
    """Compute a POSIX-style relative path from playlist_dir to track_path."""
    rel = os.path.relpath(track_path.resolve(), playlist_dir.resolve())
    return rel.replace(os.sep, "/")


def _is_hidden_relative(path: Path, root: Path) -> bool:
    return any(part.startswith(".") for part in path.relative_to(root).parts)


def generate_playlist_file(
    playlist_folder: Path,
    dest_file: Path,
    ordered_tracks: list[Path] | None = None,
) -> Path:
    """Generate an M3U/M3U8 playlist file with relative paths to all audio files in playlist_folder."""
    dest_file.parent.mkdir(parents=True, exist_ok=True)

    all_tracks = sorted(
        (
            p
            for p in playlist_folder.rglob("*")
            if p.is_file()
            and not _is_hidden_relative(p, playlist_folder)
            and p.suffix.lower() in AUDIO_EXTENSIONS
        ),
        key=lambda p: p.relative_to(playlist_folder).as_posix().lower(),
    )

    final_tracks: list[Path] = []
    seen: set[Path] = set()

    if ordered_tracks:
        for track in ordered_tracks:
            resolved = track.resolve()
            if track.is_file() and resolved not in seen:
                final_tracks.append(track)
                seen.add(resolved)

    for track in all_tracks:
        resolved = track.resolve()
        if resolved not in seen:
            final_tracks.append(track)
            seen.add(resolved)

    lines = ["#EXTM3U"]
    for track in final_tracks:
        lines.append(to_m3u_relative_path(track, dest_file.parent))

    dest_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Remove stale alternate extension in the same directory (.m3u vs .m3u8).
    for ext in PLAYLIST_EXTENSIONS:
        sibling = dest_file.with_suffix(ext)
        if sibling != dest_file and sibling.is_file():
            sibling.unlink()

    return dest_file


def _rewrite_playlist_content(source_file: Path, target_file: Path) -> str:
    """Rewrite track entries inside an existing M3U/M3U8 file relative to target_file.parent."""
    raw_lines = source_file.read_text(encoding="utf-8", errors="replace").splitlines()
    output_lines: list[str] = []

    for line in raw_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            output_lines.append(line)
            continue

        normalized_entry = stripped.replace("\\", "/")
        candidate = Path(normalized_entry)
        if not candidate.is_absolute():
            candidate = (source_file.parent / candidate).resolve()
        output_lines.append(to_m3u_relative_path(candidate, target_file.parent))

    if not output_lines or output_lines[0].strip() != "#EXTM3U":
        output_lines.insert(0, "#EXTM3U")

    return "\n".join(output_lines) + "\n"


def detect_and_migrate_playlists(
    target_dir: Path,
    old_placement: PlaylistPlacement,
    new_placement: PlaylistPlacement,
    fmt: PlaylistFormat = "m3u8",
    old_top_level_dir: Path | None = None,
    new_top_level_dir: Path | None = None,
) -> MigrationResult:
    """Detect existing playlist files and move/rewrite them to match the new placement/format."""
    result = MigrationResult()
    if not target_dir.is_dir():
        return result

    old_top = old_top_level_dir if old_top_level_dir is not None else (target_dir.parent / "Playlists")
    new_top = new_top_level_dir if new_top_level_dir is not None else (target_dir.parent / "Playlists")
    resolved_old_top = old_top.resolve()
    resolved_new_top = new_top.resolve()

    for subfolder in sorted(target_dir.iterdir(), key=lambda p: p.name.lower()):
        if not subfolder.is_dir() or subfolder.name.startswith("."):
            continue
        sub_resolved = subfolder.resolve()
        if sub_resolved in (resolved_old_top, resolved_new_top):
            continue

        folder_name = subfolder.name
        dest_file = resolve_playlist_file_path(
            target_dir=target_dir,
            folder_name=folder_name,
            placement=new_placement,
            fmt=fmt,
            top_level_dir=new_top,
        )

        # Search candidate source locations (prioritize old_placement, then alternate location).
        search_dirs: list[Path] = []
        if old_placement == "top_level":
            search_dirs.extend([old_top, subfolder])
        else:
            search_dirs.extend([subfolder, old_top])

        source_file: Path | None = None
        for directory in search_dirs:
            if not directory.is_dir():
                continue
            for ext in PLAYLIST_EXTENSIONS:
                candidate = directory / f"{folder_name}{ext}"
                if candidate.is_file() and candidate.resolve() != dest_file.resolve():
                    source_file = candidate
                    break
            if source_file is not None:
                break

        if source_file is None:
            continue

        try:
            rewritten = _rewrite_playlist_content(source_file, dest_file)
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            dest_file.write_text(rewritten, encoding="utf-8")
            source_file.unlink()
            result.moved.append((source_file, dest_file))
        except OSError as exc:
            result.errors.append(f"{folder_name}: {exc}")

    return result
