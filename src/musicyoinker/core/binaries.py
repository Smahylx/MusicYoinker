"""Managed-only binary discovery, download, update, and latest-version checks for yt-dlp, LGPL ffmpeg, and Deno."""

from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

from musicyoinker.core.config import get_bin_dir

logger = logging.getLogger(__name__)

BinarySource = Literal["managed", "missing"]
ProgressCallback = Callable[[str], None]

YTDLP_LINUX_X86_64_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux"
YTDLP_LINUX_ARM64_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp_linux_aarch64"
YTDLP_UNIVERSAL_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp"
YTDLP_LATEST_API_URL = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"

# Official LGPL static builds from BtbN/FFmpeg-Builds (includes LGPL libmp3lame).
FFMPEG_LGPL_X86_64_URL = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-linux64-lgpl.tar.xz"
)
FFMPEG_LGPL_ARM64_URL = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-linuxarm64-lgpl.tar.xz"
)
FFMPEG_LATEST_API_URL = "https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/tags/latest"

# Official MIT-licensed Deno static binaries (default JS runtime for yt-dlp EJS).
DENO_LINUX_X86_64_URL = (
    "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-unknown-linux-gnu.zip"
)
DENO_LINUX_ARM64_URL = (
    "https://github.com/denoland/deno/releases/latest/download/deno-aarch64-unknown-linux-gnu.zip"
)
DENO_LATEST_API_URL = "https://api.github.com/repos/denoland/deno/releases/latest"

_FFMPEG_RELEASE_STAMP = ".ffmpeg-release"


@dataclass
class BinaryStatus:
    name: str
    path: Path | None
    source: BinarySource
    version: str = ""
    latest_version: str = ""
    release_stamp: str = ""  # Optional build date stamp (used for rolling builds like ffmpeg-master)

    @property
    def available(self) -> bool:
        return self.path is not None

    @property
    def update_available(self) -> bool:
        if not self.available or not self.latest_version:
            return False
        current = self.release_stamp or self.version
        if not current:
            return False
        return current.lstrip("v").strip() != self.latest_version.lstrip("v").strip()

    def to_yt_dlp_js_runtime_arg(self) -> str | None:
        if self.path is None:
            return None
        return f"{self.name}:{self.path}"

    def format_status_text(self) -> str:
        installed_str = (
            self.version
            if (self.available and self.version)
            else ("Installed" if self.available else "Not installed")
        )
        if self.available and self.release_stamp and self.release_stamp != self.version:
            installed_str = f"{installed_str} ({self.release_stamp})"

        if not self.latest_version:
            return f"Installed: {installed_str}" if self.available else "Not installed"

        if not self.available:
            return f"Not installed  •  Latest: {self.latest_version}"
        if self.update_available:
            return f"Installed: {installed_str}  •  Latest: {self.latest_version} (Update available)"
        return f"Installed: {installed_str}  •  Latest: {self.latest_version} (Up to date)"


@dataclass
class ResolvedBinaries:
    yt_dlp: BinaryStatus
    ffmpeg: BinaryStatus
    js_runtime: BinaryStatus


def _is_executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def clean_subprocess_env() -> dict[str, str]:
    """Return a clean environment for external binaries when running inside a PyInstaller AppImage."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        else:
            env.pop("LD_LIBRARY_PATH", None)
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)
        env.pop("QT_PLUGIN_PATH", None)
        env.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
        env.pop("QML2_IMPORT_PATH", None)
        env.pop("_MEIPASS2", None)
    return env


def get_binary_version(binary_path: Path, args: list[str], timeout: int = 10) -> str:
    """Return the first line of version output for a CLI binary, or empty string on error."""
    try:
        proc = subprocess.run(
            [str(binary_path), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=clean_subprocess_env(),
            check=False,
        )
        output = (proc.stdout or proc.stderr or "").strip()
        return output.splitlines()[0].strip() if output else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def parse_ffmpeg_version(raw_line: str) -> str:
    """Extract concise version string from `ffmpeg -version` first line."""
    tokens = raw_line.split()
    if len(tokens) >= 3 and tokens[0].lower() == "ffmpeg" and tokens[1].lower() == "version":
        return tokens[2]
    return raw_line.strip()


def parse_deno_version(raw_line: str) -> str:
    """Extract concise semver from `deno --version` first line ('deno 2.x.y (...)')."""
    tokens = raw_line.split()
    if len(tokens) >= 2 and tokens[0].lower() == "deno":
        return tokens[1].lstrip("v")
    return raw_line.strip().lstrip("v")


def _read_ffmpeg_release_stamp(bin_dir: Path, ffmpeg_path: Path) -> str:
    stamp_file = bin_dir / _FFMPEG_RELEASE_STAMP
    if stamp_file.is_file():
        stamp = stamp_file.read_text(encoding="utf-8", errors="replace").strip()
        if stamp:
            return stamp
    try:
        mtime = datetime.fromtimestamp(ffmpeg_path.stat().st_mtime, tz=timezone.utc)
        return mtime.strftime("%Y-%m-%d")
    except OSError:
        return ""


def resolve_yt_dlp(
    bin_dir: Path | None = None,
    fetch_version: bool = False,
    latest_version: str = "",
) -> BinaryStatus:
    """Resolve managed yt-dlp exclusively from ~/.local/share/musicyoinker/bin/yt-dlp."""
    target_bin = bin_dir or get_bin_dir()
    managed = target_bin / "yt-dlp"
    if _is_executable(managed):
        version = get_binary_version(managed, ["--version"]).strip() if fetch_version else ""
        return BinaryStatus(
            name="yt-dlp",
            path=managed,
            source="managed",
            version=version,
            latest_version=latest_version,
        )
    return BinaryStatus(name="yt-dlp", path=None, source="missing", latest_version=latest_version)


def resolve_ffmpeg(
    bin_dir: Path | None = None,
    fetch_version: bool = False,
    latest_version: str = "",
) -> BinaryStatus:
    """Resolve managed LGPL ffmpeg exclusively from ~/.local/share/musicyoinker/bin/ffmpeg."""
    target_bin = bin_dir or get_bin_dir()
    managed = target_bin / "ffmpeg"
    if _is_executable(managed):
        raw_ver = get_binary_version(managed, ["-version"]) if fetch_version else ""
        version = parse_ffmpeg_version(raw_ver) if raw_ver else ""
        stamp = _read_ffmpeg_release_stamp(target_bin, managed) if fetch_version else ""
        return BinaryStatus(
            name="ffmpeg",
            path=managed,
            source="managed",
            version=version,
            latest_version=latest_version,
            release_stamp=stamp,
        )
    return BinaryStatus(name="ffmpeg", path=None, source="missing", latest_version=latest_version)


def resolve_js_runtime(
    bin_dir: Path | None = None,
    fetch_version: bool = False,
    latest_version: str = "",
) -> BinaryStatus:
    """Resolve managed Deno exclusively from ~/.local/share/musicyoinker/bin/deno."""
    target_bin = bin_dir or get_bin_dir()
    managed_deno = target_bin / "deno"
    if _is_executable(managed_deno):
        raw_ver = get_binary_version(managed_deno, ["--version"]) if fetch_version else ""
        version = parse_deno_version(raw_ver) if raw_ver else ""
        return BinaryStatus(
            name="deno",
            path=managed_deno,
            source="managed",
            version=version,
            latest_version=latest_version,
        )
    return BinaryStatus(name="deno", path=None, source="missing", latest_version=latest_version)


def _fetch_github_json(url: str, timeout: int = 10) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "MusicYoinker/0.1",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data if isinstance(data, dict) else {}


def _extract_ffmpeg_latest_date(payload: dict[str, Any]) -> str:
    machine = platform.machine().lower()
    asset_needle = "linuxarm64-lgpl" if machine in ("aarch64", "arm64") else "linux64-lgpl"
    assets = payload.get("assets")
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "")
            if asset_needle in name:
                updated = str(asset.get("updated_at") or "")
                if len(updated) >= 10:
                    return updated[:10]
    published = str(payload.get("published_at") or payload.get("created_at") or "")
    return published[:10] if len(published) >= 10 else ""


def fetch_latest_versions(timeout: int = 10) -> dict[str, str]:
    """Fetch latest release versions/dates for yt-dlp, LGPL ffmpeg, and Deno concurrently."""
    latest: dict[str, str] = {"yt_dlp": "", "ffmpeg": "", "deno": ""}

    def _fetch_yt_dlp() -> str:
        data = _fetch_github_json(YTDLP_LATEST_API_URL, timeout=timeout)
        return str(data.get("tag_name") or "").strip().lstrip("v")

    def _fetch_ffmpeg() -> str:
        data = _fetch_github_json(FFMPEG_LATEST_API_URL, timeout=timeout)
        return _extract_ffmpeg_latest_date(data)

    def _fetch_deno() -> str:
        data = _fetch_github_json(DENO_LATEST_API_URL, timeout=timeout)
        return str(data.get("tag_name") or "").strip().lstrip("v")

    tasks: dict[str, Callable[[], str]] = {
        "yt_dlp": _fetch_yt_dlp,
        "ffmpeg": _fetch_ffmpeg,
        "deno": _fetch_deno,
    }
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(fn): key for key, fn in tasks.items()}
        for future in concurrent.futures.as_completed(futures):
            key = futures[future]
            try:
                latest[key] = future.result()
            except Exception as exc:
                logger.debug("Could not fetch latest %s version: %s", key, exc)

    return latest


def resolve_all_binaries(
    bin_dir: Path | None = None,
    fetch_version: bool = False,
    latest_versions: dict[str, str] | None = None,
) -> ResolvedBinaries:
    latest = latest_versions or {}
    return ResolvedBinaries(
        yt_dlp=resolve_yt_dlp(
            bin_dir=bin_dir,
            fetch_version=fetch_version,
            latest_version=latest.get("yt_dlp", ""),
        ),
        ffmpeg=resolve_ffmpeg(
            bin_dir=bin_dir,
            fetch_version=fetch_version,
            latest_version=latest.get("ffmpeg", ""),
        ),
        js_runtime=resolve_js_runtime(
            bin_dir=bin_dir,
            fetch_version=fetch_version,
            latest_version=latest.get("deno", ""),
        ),
    )


def _download_file(url: str, dest: Path, progress_cb: ProgressCallback | None = None) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "MusicYoinker/0.1"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        downloaded = 0
        chunk_size = 1024 * 128
        with dest.open("wb") as out:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                if progress_cb and total > 0:
                    pct = int(downloaded * 100 / total)
                    progress_cb(f"Downloading... {pct}% ({downloaded // (1024 * 1024)} MB)")


def _yt_dlp_download_url() -> str:
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return YTDLP_LINUX_X86_64_URL
    if machine in ("aarch64", "arm64"):
        return YTDLP_LINUX_ARM64_URL
    return YTDLP_UNIVERSAL_URL


def download_yt_dlp(
    bin_dir: Path | None = None,
    progress_cb: ProgressCallback | None = None,
) -> Path:
    """Download the latest official yt-dlp binary into ~/.local/share/musicyoinker/bin/yt-dlp."""
    target_bin = bin_dir or get_bin_dir()
    target_bin.mkdir(parents=True, exist_ok=True)
    dest = target_bin / "yt-dlp"
    url = _yt_dlp_download_url()

    if progress_cb:
        progress_cb(f"Downloading yt-dlp from {url}...")

    fd, tmp_name = tempfile.mkstemp(prefix=".yt-dlp-", dir=target_bin)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        _download_file(url, tmp_path, progress_cb=progress_cb)
        tmp_path.chmod(tmp_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    if progress_cb:
        version = get_binary_version(dest, ["--version"])
        progress_cb(f"Installed yt-dlp {version or 'ready'}.")
    return dest


def update_yt_dlp(
    bin_dir: Path | None = None,
    progress_cb: ProgressCallback | None = None,
) -> str:
    """Update managed yt-dlp via `yt-dlp -U`, or download a fresh copy if missing."""
    target_bin = bin_dir or get_bin_dir()
    managed = target_bin / "yt-dlp"

    if not _is_executable(managed):
        downloaded = download_yt_dlp(bin_dir=target_bin, progress_cb=progress_cb)
        version = get_binary_version(downloaded, ["--version"])
        return f"Installed yt-dlp {version}".strip()

    if progress_cb:
        progress_cb("Running yt-dlp -U...")

    proc = subprocess.run(
        [str(managed), "-U"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=180,
        env=clean_subprocess_env(),
        check=False,
    )
    output = "\n".join(part.strip() for part in (proc.stdout, proc.stderr) if part.strip())
    if proc.returncode != 0:
        raise RuntimeError(output or f"yt-dlp -U exited with status {proc.returncode}")
    return output or "yt-dlp is up to date."


def _ffmpeg_lgpl_url() -> str:
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return FFMPEG_LGPL_X86_64_URL
    if machine in ("aarch64", "arm64"):
        return FFMPEG_LGPL_ARM64_URL
    raise RuntimeError(f"No prebuilt LGPL ffmpeg archive configured for architecture: {machine}")


def download_lgpl_ffmpeg(
    bin_dir: Path | None = None,
    progress_cb: ProgressCallback | None = None,
) -> Path:
    """Download official LGPL static ffmpeg/ffprobe binaries into ~/.local/share/musicyoinker/bin/."""
    target_bin = bin_dir or get_bin_dir()
    target_bin.mkdir(parents=True, exist_ok=True)
    url = _ffmpeg_lgpl_url()

    if progress_cb:
        progress_cb("Downloading LGPL ffmpeg static build...")

    with tempfile.TemporaryDirectory(prefix="musicyoinker_ffmpeg_") as tmp_dir:
        archive_path = Path(tmp_dir) / "ffmpeg.tar.xz"
        _download_file(url, archive_path, progress_cb=progress_cb)

        if progress_cb:
            progress_cb("Extracting ffmpeg and ffprobe...")

        extracted_ffmpeg: Path | None = None
        with tarfile.open(archive_path, mode="r:xz") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                basename = Path(member.name).name
                if basename not in ("ffmpeg", "ffprobe"):
                    continue
                dest_path = target_bin / basename
                extracted_file = tar.extractfile(member)
                if extracted_file is None:
                    continue
                fd, tmp_bin = tempfile.mkstemp(prefix=f".{basename}-", dir=target_bin)
                try:
                    with os.fdopen(fd, "wb") as out:
                        shutil.copyfileobj(extracted_file, out)
                    os.chmod(tmp_bin, 0o755)
                    os.replace(tmp_bin, dest_path)
                except Exception:
                    if os.path.exists(tmp_bin):
                        os.unlink(tmp_bin)
                    raise
                if basename == "ffmpeg":
                    extracted_ffmpeg = dest_path

    if extracted_ffmpeg is None:
        raise RuntimeError("Downloaded archive did not contain an ffmpeg executable.")

    # Record build date stamp so we can compare against latest GitHub build date.
    stamp = ""
    try:
        stamp = _extract_ffmpeg_latest_date(_fetch_github_json(FFMPEG_LATEST_API_URL, timeout=10))
    except Exception:
        stamp = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
    if stamp:
        (target_bin / _FFMPEG_RELEASE_STAMP).write_text(f"{stamp}\n", encoding="utf-8")

    if progress_cb:
        version = parse_ffmpeg_version(get_binary_version(extracted_ffmpeg, ["-version"]))
        progress_cb(f"Installed LGPL ffmpeg ({version or 'ready'}).")
    return extracted_ffmpeg


def _deno_download_url() -> str:
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return DENO_LINUX_X86_64_URL
    if machine in ("aarch64", "arm64"):
        return DENO_LINUX_ARM64_URL
    raise RuntimeError(f"No prebuilt Deno archive configured for architecture: {machine}")


def download_deno(
    bin_dir: Path | None = None,
    progress_cb: ProgressCallback | None = None,
) -> Path:
    """Download the official MIT-licensed Deno binary into ~/.local/share/musicyoinker/bin/deno."""
    target_bin = bin_dir or get_bin_dir()
    target_bin.mkdir(parents=True, exist_ok=True)
    url = _deno_download_url()

    if progress_cb:
        progress_cb("Downloading Deno JS runtime...")

    with tempfile.TemporaryDirectory(prefix="musicyoinker_deno_") as tmp_dir:
        archive_path = Path(tmp_dir) / "deno.zip"
        _download_file(url, archive_path, progress_cb=progress_cb)

        if progress_cb:
            progress_cb("Extracting deno binary...")

        dest_path = target_bin / "deno"
        extracted = False
        with zipfile.ZipFile(archive_path, mode="r") as zf:
            for info in zf.infolist():
                if Path(info.filename).name != "deno":
                    continue
                fd, tmp_bin = tempfile.mkstemp(prefix=".deno-", dir=target_bin)
                try:
                    with zf.open(info, "r") as src, os.fdopen(fd, "wb") as out:
                        shutil.copyfileobj(src, out)
                    os.chmod(tmp_bin, 0o755)
                    os.replace(tmp_bin, dest_path)
                    extracted = True
                    break
                except Exception:
                    if os.path.exists(tmp_bin):
                        os.unlink(tmp_bin)
                    raise

    if not extracted:
        raise RuntimeError("Downloaded Deno archive did not contain a deno executable.")

    if progress_cb:
        version = parse_deno_version(get_binary_version(dest_path, ["--version"]))
        progress_cb(f"Installed Deno {version or 'ready'}.")
    return dest_path
