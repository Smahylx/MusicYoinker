"""Unit tests for Pillow baseline JPEG cover art and mutagen ID3v2.3 tagging."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from mutagen.id3 import ID3, PictureType
from PIL import Image

from musicyoinker.core.media import TrackMetadata, process_cover_art, tag_mp3


def _create_silent_mp3(dest: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise unittest.SkipTest("ffmpeg not installed on PATH")
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t",
            "0.2",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            str(dest),
        ],
        check=True,
        capture_output=True,
    )


class TestMedia(unittest.TestCase):
    def test_process_cover_art_produces_square_baseline_jpeg_for_configurable_sizes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            thumb = Path(tmp) / "wide_thumb.png"
            # Non-square RGBA image (1280x720) like a YouTube thumbnail.
            Image.new("RGBA", (1280, 720), (40, 120, 220, 200)).save(thumb, format="PNG")

            for res in (300, 600, 450):
                jpeg_bytes = process_cover_art(thumb, resolution=res)
                # Baseline DCT marker is 0xFFC0; Progressive DCT marker is 0xFFC2.
                self.assertIn(b"\xff\xc0", jpeg_bytes)
                self.assertNotIn(b"\xff\xc2", jpeg_bytes)

                with Image.open(BytesIO(jpeg_bytes)) as decoded:
                    self.assertEqual(decoded.format, "JPEG")
                    self.assertEqual(decoded.mode, "RGB")
                    self.assertEqual(decoded.size, (res, res))
                    self.assertFalse(decoded.info.get("progressive"))

    def test_tag_mp3_writes_strict_id3v23_and_front_cover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp3_path = Path(tmp) / "song.mp3"
            thumb_path = Path(tmp) / "thumb.webp"
            _create_silent_mp3(mp3_path)
            Image.new("RGB", (800, 450), (200, 50, 80)).save(thumb_path, format="WEBP")

            cover_bytes = process_cover_art(thumb_path, resolution=600)
            tag_mp3(
                mp3_path,
                metadata=TrackMetadata(
                    title="Nightcall",
                    artist="Kavinsky",
                    album="OutRun",
                    year="2010",
                    track_number=1,
                ),
                cover_jpeg=cover_bytes,
            )

            tags = ID3(mp3_path)
            self.assertEqual(tags.version, (2, 3, 0))
            self.assertEqual(str(tags["TIT2"]), "Nightcall")
            self.assertEqual(str(tags["TPE1"]), "Kavinsky")
            self.assertEqual(str(tags["TALB"]), "OutRun")
            self.assertEqual(str(tags["TDRC"]), "2010")

            apics = tags.getall("APIC")
            self.assertEqual(len(apics), 1)
            self.assertEqual(apics[0].mime, "image/jpeg")
            self.assertEqual(apics[0].type, PictureType.COVER_FRONT)
            with Image.open(BytesIO(apics[0].data)) as embedded:
                self.assertEqual(embedded.size, (600, 600))
                self.assertFalse(embedded.info.get("progressive"))


if __name__ == "__main__":
    unittest.main()
