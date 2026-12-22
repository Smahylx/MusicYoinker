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
    VERSION="${VERSION:-0.1.0}"
fi

command -v pyinstaller >/dev/null 2>&1 || {
    echo "Error: pyinstaller is not installed (pip install pyinstaller)." >&2
    exit 1
}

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

mkdir -p "${APP_DIR}/usr/bin" "${APP_DIR}/usr/share/applications" "${APP_DIR}/usr/share/icons/hicolor/scalable/apps"
cp -a "${DIST_DIR}/musicyoinker/." "${APP_DIR}/usr/bin/"

cat > "${APP_DIR}/AppRun" << 'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "${0}")")"
exec "${HERE}/usr/bin/musicyoinker" "$@"
EOF
chmod +x "${APP_DIR}/AppRun"

cat > "${APP_DIR}/musicyoinker.desktop" << 'EOF'
[Desktop Entry]
Type=Application
Name=MusicYoinker
Comment=Sync YouTube Music playlists to hardware MP3 players
Exec=musicyoinker
Icon=musicyoinker
Categories=AudioVideo;Audio;Utility;
Terminal=false
EOF
cp "${APP_DIR}/musicyoinker.desktop" "${APP_DIR}/usr/share/applications/musicyoinker.desktop"

cp "${ROOT_DIR}/src/musicyoinker/assets/musicyoinker.svg" "${APP_DIR}/musicyoinker.svg"
cp "${APP_DIR}/musicyoinker.svg" "${APP_DIR}/usr/share/icons/hicolor/scalable/apps/musicyoinker.svg"

OUTPUT_NAME="MusicYoinker-${VERSION}-${ARCH}.AppImage"
OUTPUT_PATH="${DIST_DIR}/${OUTPUT_NAME}"

ARCH="${ARCH}" "${APPIMAGETOOL}" "${APP_DIR}" "${OUTPUT_PATH}"

if command -v sha256sum >/dev/null 2>&1; then
    (cd "${DIST_DIR}" && sha256sum "${OUTPUT_NAME}" > "${OUTPUT_NAME}.sha256")
fi

echo "Built ${OUTPUT_PATH}"
