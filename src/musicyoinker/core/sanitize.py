"""FAT32/exFAT/Windows-safe filename sanitization and YouTube metadata cleanup."""

from __future__ import annotations

import re
from pathlib import Path

# Globally drop all FAT32/exFAT/Windows-forbidden characters (including ':') and control chars.
_FORBIDDEN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WHITESPACE_RE = re.compile(r"\s+")
_TOPIC_SUFFIX_RE = re.compile(r"\s*-\s*topic\s*$", re.IGNORECASE)
_TRAILING_TAGS_RE = re.compile(r"(?:\s*[\(\[][^\(\)\[\]]*[\)\]])+\s*$")

_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def sanitize_filename(name: str, max_length: int = 180, fallback: str = "Untitled") -> str:
    """Sanitize a song title or folder name for FAT32/exFAT/Windows/Linux compatibility."""
    cleaned = _FORBIDDEN_CHARS_RE.sub("", name or "")
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" .")

    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].strip(" .")

    if not cleaned:
        cleaned = fallback

    if cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = f"{cleaned}_"

    return cleaned


def strip_trailing_tags(text: str) -> str:
    """Strip trailing parenthetical/bracket tags such as '(HardTekk)' or '[Official Audio]'."""
    return _TRAILING_TAGS_RE.sub("", text or "").strip()


def _exists_case_insensitive(
    folder: Path,
    filename: str,
    existing_lower: set[str] | None = None,
) -> bool:
    """Check filename collision case-insensitively to prevent FAT32/exFAT clashes."""
    target_lower = filename.lower()
    if existing_lower is not None:
        return target_lower in existing_lower
    direct = folder / filename
    if direct.exists():
        return True
    if not folder.exists():
        return False
    return any(entry.name.lower() == target_lower for entry in folder.iterdir())


def resolve_track_path(
    folder: Path,
    title: str,
    video_id: str,
    ext: str = "mp3",
    max_length: int = 180,
    existing_lower: set[str] | None = None,
) -> Path:
    """Build title-only track path, appending [video_id] if a collision already exists.

    When `existing_lower` is provided, collision checks use that in-memory lowercase filename
    set (without mutating it) to avoid repeated directory scans over slow USB storage.
    """
    clean_ext = ext.lstrip(".")
    base = sanitize_filename(title, max_length=max_length)
    candidate_name = f"{base}.{clean_ext}"

    if not _exists_case_insensitive(folder, candidate_name, existing_lower):
        return folder / candidate_name

    safe_id = sanitize_filename(video_id, max_length=32, fallback="id")
    suffix = f" [{safe_id}]"
    trimmed_base = base[: max(1, max_length - len(suffix))].strip(" .") or "Untitled"
    collision_name = f"{trimmed_base}{suffix}.{clean_ext}"

    if not _exists_case_insensitive(folder, collision_name, existing_lower):
        return folder / collision_name

    counter = 2
    while True:
        numbered_name = f"{trimmed_base}{suffix} ({counter}).{clean_ext}"
        if not _exists_case_insensitive(folder, numbered_name, existing_lower):
            return folder / numbered_name
        counter += 1


def clean_artist_name(artist: str | None, uploader: str | None = None) -> str:
    """Return cleaned artist metadata with YouTube's ' - Topic' suffix removed."""
    primary = (artist or "").strip()
    fallback = (uploader or "").strip()
    chosen = primary or fallback
    if not chosen:
        return ""
    cleaned = _TOPIC_SUFFIX_RE.sub("", chosen).strip()
    return cleaned or chosen
