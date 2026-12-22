<p align="center">
  <img src="src/musicyoinker/assets/musicyoinker.svg" width="128" height="128" alt="MusicYoinker Icon" />
</p>

<h1 align="center">MusicYoinker</h1>

<p align="center">
  A native Linux desktop app for syncing YouTube Music playlists to hardware MP3 players — built with the <strong>Innioasis Y1</strong> (stock firmware, Rockbox, and custom firmwares) in mind.
</p>

---

## Features


- **Incremental, Crash-Safe Sync (`archive.txt`):** Downloads and processes each track in a local temp folder before moving the finished MP3 to your player.
- **FAT32 / exFAT-Safe Filenames:** Title-only filenames (`Title.mp3`), stripping all FAT32/exFAT/Windows-forbidden characters globally and appending `[video_id]` automatically on title collisions.
- **Automatic & Manual `.m3u8` / `.m3u` Playlists:** Generates relative-path playlists automatically after sync or on demand for any local folder on your player (**Create / Update Playlist**), with toggleable placement (inside each subfolder or a top-level `Playlists/` directory) and automatic migration + relative path rewriting when switching modes.
- **Playlist Comparison & Re-Queue:** Compare any YouTube Music playlist against the corresponding folder on your player (*In Both / Intersection*, *YouTube Only*, *Player Only*) and remove missing entries from `archive.txt` to re-queue them for download.
- **Private Playlist Support (Cookies):** Authenticate via `--cookies-from-browser` (Firefox, Chrome, Brave, Chromium, Edge, Opera, Vivaldi) or an exported `cookies.txt` file.
- **Self-Managed External Tools:** Installs and updates `yt-dlp`, LGPL static `ffmpeg`/`ffprobe`, and `Deno` (required for `yt-dlp` EJS) inside `~/.local/share/musicyoinker/bin/` with startup version checks and one-click updates in Settings.
- **Resilient Downloads:** Automatic IPv4 preference, client/cookie fallbacks, optional strictly verified YouTube search fallback for moved/unavailable tracks, overall playlist ETA readout, clean cancel support, and one-click **Retry Failed**.

---

## Download (Linux AppImage)

Prebuilt `x86_64` AppImages are published on the [GitHub Releases](https://github.com/Smahylx/MusicYoinker/releases) page:

```bash
chmod +x MusicYoinker-*-x86_64.AppImage
./MusicYoinker-*-x86_64.AppImage
```

On first launch, if `yt-dlp`, LGPL `ffmpeg`, or `Deno` are not yet installed in `~/.local/share/musicyoinker/bin/`, use the banner at the top of the window (or **Settings → Managed Libraries**) to install them in one click.

---

## Running from Source

Requires **Python 3.11+** on Linux with `PySide6`, `Pillow`, and `mutagen` (either from your distro packages or inside a virtual environment):

```bash
git clone https://github.com/Smahylx/MusicYoinker.git
cd MusicYoinker

# Option 1: Install dependencies in a virtual environment
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

# Launch the app
PYTHONPATH=src python3 -m musicyoinker
```

*(If you ran `pip install -e .` inside the virtual environment, `musicyoinker` is also installed as a command inside that venv.)*

### Debug Mode

Run with verbose subprocess and UI logging printed to stderr:

```bash
./scripts/run_debug.sh
# or
PYTHONPATH=src python3 -m musicyoinker --debug
```

### Running Tests

```bash
PYTHONPATH=src QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests -v
```

### Building the AppImage Locally

Requires `pyinstaller` (`pip install pyinstaller`) and [`appimagetool`](https://github.com/AppImage/appimagetool/releases):

```bash
./scripts/build_appimage.sh
# Output: dist/MusicYoinker-<version>-x86_64.AppImage (+ .sha256)
```

---

## Local Data Locations

| Purpose | Path |
| :--- | :--- |
| Configuration & saved playlists | `~/.config/musicyoinker/config.json` |
| Managed binaries (`yt-dlp`, LGPL `ffmpeg`/`ffprobe`, `deno`) | `~/.local/share/musicyoinker/bin/` |

---

## Third-Party Tools & Licensing

MusicYoinker itself is licensed under the **GNU General Public License v3.0 or later** ([LICENSE](LICENSE)), compatible with its bundled Python dependencies (`PySide6`, `mutagen`, `Pillow`).

External CLI tools are downloaded on demand into `~/.local/share/musicyoinker/bin/` rather than bundled inside the AppImage:

- **[yt-dlp](https://github.com/yt-dlp/yt-dlp)** — The Unlicense
- **[FFmpeg (BtbN LGPL static builds)](https://github.com/BtbN/FFmpeg-Builds)** — LGPL v2.1+
- **[Deno](https://github.com/denoland/deno)** — MIT License

---

## AI Usage Disclaimer

This project was developed with substantial assistance from **Google Gemini** (including code generation, debugging, documentation, tests, and SVG icon creation), guided by the project specification and verified through automated tests and on-device testing. Please review the code before use if you have strict security or reliability requirements, and feel free to open an issue or pull request if you spot any bugs.