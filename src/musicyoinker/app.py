"""Qt application bootstrap for MusicYoinker."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from musicyoinker import __app_id__, __app_name__, __version__
from musicyoinker.core.config import get_bin_dir, get_config_path
from musicyoinker.ui.main_window import MainWindow

logger = logging.getLogger(__name__)


def get_app_icon_path() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        frozen_path = Path(getattr(sys, "_MEIPASS")) / "musicyoinker" / "assets" / "musicyoinker.svg"
        if frozen_path.is_file():
            return frozen_path
    return Path(__file__).resolve().parent / "assets" / "musicyoinker.svg"


def configure_logging(debug: bool = False) -> None:
    level = logging.DEBUG if debug else logging.WARNING
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        force=True,
    )
    if debug:
        logger.debug("%s v%s starting in DEBUG mode", __app_name__, __version__)
        logger.debug("Python: %s", sys.version.splitlines()[0])
        logger.debug("Config path: %s", get_config_path())
        logger.debug("Managed bin dir: %s", get_bin_dir())


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    parser = argparse.ArgumentParser(prog=__app_id__, add_help=True)
    parser.add_argument(
        "--version",
        action="version",
        version=f"{__app_name__} {__version__}",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable verbose debug logging to stderr",
    )
    args, qt_argv = parser.parse_known_args(raw_argv)

    debug_enabled = args.debug or os.environ.get("MUSICYOINKER_DEBUG", "").lower() in ("1", "true", "yes")
    configure_logging(debug=debug_enabled)

    app = QApplication([sys.argv[0], *qt_argv])
    app.setApplicationName(__app_name__)
    app.setApplicationDisplayName(__app_name__)
    app.setApplicationVersion(__version__)
    app.setDesktopFileName(__app_id__)

    icon_path = get_app_icon_path()
    if icon_path.is_file():
        icon = QIcon(str(icon_path))
        app.setWindowIcon(icon)

    window = MainWindow()
    if icon_path.is_file():
        window.setWindowIcon(app.windowIcon())
    window.show()
    return app.exec()
