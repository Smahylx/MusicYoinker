"""Native Pillow cover-art processing (baseline JPEG) and mutagen ID3v2.3 tagging."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from mutagen.id3 import (
    APIC,
    ID3,
    ID3NoHeaderError,
    TALB,
    TIT2,
    TPE1,
    TRCK,
    TYER,
    Encoding,
    PictureType,
)
from PIL import Image, ImageOps


@dataclass
class TrackMetadata:
    title: str
    artist: str = ""
    album: str = ""
    year: str = ""
    track_number: int | None = None


def process_cover_art(image_path: Path, resolution: int = 600, quality: int = 90) -> bytes:
    """Center-crop to 1:1 square, resize to resolution x resolution, encode as baseline JPEG."""
    if resolution < 16 or resolution > 4096:
        raise ValueError(f"Cover art resolution must be between 16 and 4096, got {resolution}")

    with Image.open(image_path) as raw:
        img = ImageOps.exif_transpose(raw)

        # Convert images with alpha channels onto a solid black background to avoid artifacts.
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (0, 0, 0))
            background.paste(rgba, mask=rgba.getchannel("A"))
            rgb = background
        else:
            rgb = img.convert("RGB")

        width, height = rgb.size
        side = min(width, height)
        left = (width - side) // 2
        top = (height - side) // 2
        cropped = rgb.crop((left, top, left + side, top + side))

        if cropped.size != (resolution, resolution):
            resized = cropped.resize((resolution, resolution), Image.Resampling.LANCZOS)
        else:
            resized = cropped

        buffer = BytesIO()
        resized.save(
            buffer,
            format="JPEG",
            quality=quality,
            progressive=False,
            optimize=True,
            subsampling="4:2:0",
        )
        return buffer.getvalue()


def tag_mp3(
    mp3_path: Path,
    metadata: TrackMetadata,
    cover_jpeg: bytes | None = None,
) -> None:
    """Write strict ID3v2.3 tags and optional baseline JPEG front-cover art to an MP3 file."""
    try:
        tags = ID3(mp3_path)
    except ID3NoHeaderError:
        tags = ID3()

    tags.clear()

    if metadata.title:
        tags.add(TIT2(encoding=Encoding.UTF16, text=metadata.title))
    if metadata.artist:
        tags.add(TPE1(encoding=Encoding.UTF16, text=metadata.artist))
    if metadata.album:
        tags.add(TALB(encoding=Encoding.UTF16, text=metadata.album))

    year_digits = "".join(ch for ch in (metadata.year or "") if ch.isdigit())[:4]
    if len(year_digits) == 4:
        tags.add(TYER(encoding=Encoding.LATIN1, text=year_digits))

    if metadata.track_number is not None and metadata.track_number > 0:
        tags.add(TRCK(encoding=Encoding.LATIN1, text=str(metadata.track_number)))

    if cover_jpeg:
        tags.add(
            APIC(
                encoding=Encoding.LATIN1,
                mime="image/jpeg",
                type=PictureType.COVER_FRONT,
                desc="",
                data=cover_jpeg,
            )
        )

    tags.update_to_v23()
    tags.save(mp3_path, v2_version=3)
