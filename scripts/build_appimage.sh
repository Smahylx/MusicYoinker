#!/usr/bin/env bash
set -euo pipefail

# Reproducible Linux AppImage build script for MusicYoinker.
# Requires: pyinstaller, appimagetool (or APPIMAGETOOL=/path/to/appimagetool)
# Note: yt-dlp, LGPL ffmpeg, and Deno are intentionally NOT bundled so they stay
# self-managed and updatable inside ~/.local/share/musicyoinker/bin/.

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="${ROOT_DIR}/AppDir"
DIST_DIR="${ROOT_DIR}/dist"
BUILD_DIR="${ROOT_DIR}/build"
ARCH="${ARCH:-x86_64}"
APPIMAGETOOL="${APPIMAGETOOL:-appimagetool}"

if [[ -z "${VERSION:-}" ]]; then
    VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "${ROOT_DIR}/src/musicyoinker/__init__.py" | head -n 1)"
    VERSION="${VERSION:-0.1.1}"
fi
# Normalize version to bare semver (e.g. "v.0.1.1" or "v0.1.1" -> "0.1.1").
VERSION="$(printf '%s' "${VERSION}" | sed -E 's/^[vV._-]+//')"
DISPLAY_VERSION="v${VERSION}"

command -v pyinstaller >/dev/null 2>&1 || {
    echo "Error: pyinstaller is not installed (pip install pyinstaller)." >&2
    exit 1
}

if [[ "${APPIMAGETOOL}" == */* ]]; then
    APPIMAGETOOL="$(cd "$(dirname "${APPIMAGETOOL}")" && pwd)/$(basename "${APPIMAGETOOL}")"
fi

if [[ ! -x "${APPIMAGETOOL}" ]] && ! command -v "${APPIMAGETOOL}" >/dev/null 2>&1; then
    echo "Error: appimagetool is not installed or not executable (${APPIMAGETOOL})." >&2
    exit 1
fi

mkdir -p "${DIST_DIR}"
rm -rf "${APP_DIR}" "${DIST_DIR}/musicyoinker" "${BUILD_DIR}"

pyinstaller \
    --noconfirm \
    --clean \
    --windowed \
    --onedir \
    --name musicyoinker \
    --distpath "${DIST_DIR}" \
    --workpath "${BUILD_DIR}" \
    --specpath "${BUILD_DIR}" \
    --paths "${ROOT_DIR}/src" \
    --hidden-import PySide6.QtSvg \
    --add-data "${ROOT_DIR}/src/musicyoinker/assets/musicyoinker.svg:musicyoinker/assets" \
    "${ROOT_DIR}/src/musicyoinker/__main__.py"

mkdir -p "${APP_DIR}/usr/bin" \
    "${APP_DIR}/usr/share/applications" \
    "${APP_DIR}/usr/share/metainfo" \
    "${APP_DIR}/usr/share/icons/hicolor/256x256/apps" \
    "${APP_DIR}/usr/share/icons/hicolor/scalable/apps"
cp -a "${DIST_DIR}/musicyoinker/." "${APP_DIR}/usr/bin/"

cat > "${APP_DIR}/AppRun" << 'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "${0}")")"
exec "${HERE}/usr/bin/musicyoinker" "$@"
EOF
chmod +x "${APP_DIR}/AppRun"

APP_ID="io.github.smahylx.musicyoinker"
cat > "${APP_DIR}/${APP_ID}.desktop" << EOF
[Desktop Entry]
Type=Application
Name=MusicYoinker
Comment=Sync YouTube Music playlists to hardware MP3 players
Exec=musicyoinker
Icon=musicyoinker
Categories=AudioVideo;Audio;
Terminal=false
X-AppImage-Version=${DISPLAY_VERSION}
EOF
cp "${APP_DIR}/${APP_ID}.desktop" "${APP_DIR}/usr/share/applications/${APP_ID}.desktop"

cp "${ROOT_DIR}/src/musicyoinker/assets/musicyoinker.svg" "${APP_DIR}/usr/share/icons/hicolor/scalable/apps/musicyoinker.svg"

PYTHON_BIN="${PYTHON_BIN:-$(command -v python3 || command -v python)}"
QT_QPA_PLATFORM=offscreen "${PYTHON_BIN}" - "${ROOT_DIR}/src/musicyoinker/assets/musicyoinker.svg" "${APP_DIR}/musicyoinker.png" << 'EOF'
import sys
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

svg_path, png_path = sys.argv[1], sys.argv[2]
app = QApplication([])
renderer = QSvgRenderer(svg_path)
if not renderer.isValid():
    raise SystemExit(f"Invalid SVG icon: {svg_path}")
img = QImage(256, 256, QImage.Format.Format_ARGB32)
img.fill(Qt.GlobalColor.transparent)
painter = QPainter(img)
renderer.render(painter)
painter.end()
if not img.save(png_path, "PNG"):
    raise SystemExit(f"Failed to save PNG icon: {png_path}")
EOF
cp "${APP_DIR}/musicyoinker.png" "${APP_DIR}/usr/share/icons/hicolor/256x256/apps/musicyoinker.png"

RELEASE_DATE="${RELEASE_DATE:-$(date -u +%Y-%m-%d)}"
cat > "${APP_DIR}/usr/share/metainfo/${APP_ID}.appdata.xml" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<component type="desktop-application">
  <id>${APP_ID}</id>
  <metadata_license>CC0-1.0</metadata_license>
  <project_license>GPL-3.0-or-later</project_license>
  <name>MusicYoinker</name>
  <summary>Sync YouTube Music playlists to hardware MP3 players</summary>
  <description>
    <p>
      MusicYoinker is a native Linux desktop application for syncing YouTube Music playlists
      to hardware MP3 players such as the Innioasis Y1 (stock firmware, Rockbox, and custom firmwares).
    </p>
    <p>
      It uses managed yt-dlp, LGPL ffmpeg, and Deno binaries together with native Pillow and
      mutagen processing for incremental archive.txt syncing, hardware-safe baseline JPEG cover art,
      clean ID3v2.3 tags, FAT32/exFAT-safe filenames, and automatic M3U8/M3U playlists.
    </p>
  </description>
  <launchable type="desktop-id">${APP_ID}.desktop</launchable>
  <url type="homepage">https://github.com/Smahylx/MusicYoinker</url>
  <url type="bugtracker">https://github.com/Smahylx/MusicYoinker/issues</url>
  <developer_name>Smahylx</developer_name>
  <provides>
    <binary>musicyoinker</binary>
  </provides>
  <content_rating type="oars-1.1" />
  <releases>
    <release version="${VERSION}" date="${RELEASE_DATE}" />
  </releases>
</component>
EOF

OUTPUT_NAME="MusicYoinker-${DISPLAY_VERSION}-${ARCH}.AppImage"
OUTPUT_PATH="${DIST_DIR}/${OUTPUT_NAME}"
UPDATE_INFO="gh-releases-zsync|Smahylx|MusicYoinker|latest|MusicYoinker-*-${ARCH}.AppImage.zsync"

APPIMAGETOOL_ARGS=()
if command -v zsyncmake >/dev/null 2>&1; then
    APPIMAGETOOL_ARGS+=(-u "${UPDATE_INFO}")
else
    echo "Note: zsyncmake not found; building AppImage without embedded zsync update info." >&2
fi

(cd "${DIST_DIR}" && ARCH="${ARCH}" "${APPIMAGETOOL}" "${APPIMAGETOOL_ARGS[@]}" "${APP_DIR}" "${OUTPUT_NAME}")

if command -v sha256sum >/dev/null 2>&1; then
    (cd "${DIST_DIR}" && sha256sum "${OUTPUT_NAME}" > "${OUTPUT_NAME}.sha256")
fi

echo "Built ${OUTPUT_PATH}"
