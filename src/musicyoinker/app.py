"""Qt application bootstrap for MusicYoinker."""

from __future__ import annotations

import argparse
import atexit
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

from PySide6.QtGui import QColor, QIcon, QPalette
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


def _write_chevron_svgs(color: str, disabled_color: str) -> dict[str, str]:
    """Generate tiny palette-matched Breeze-style chevron SVGs in a temp dir cleaned up on exit."""
    icon_dir = Path(tempfile.mkdtemp(prefix="musicyoinker_ui_"))
    atexit.register(shutil.rmtree, icon_dir, True)

    svgs = {
        "down": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
            f'<path d="M4 6 L8 10 L12 6" fill="none" stroke="{color}" '
            f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        "down_disabled": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
            f'<path d="M4 6 L8 10 L12 6" fill="none" stroke="{disabled_color}" '
            f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        "up": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
            f'<path d="M4 10 L8 6 L12 10" fill="none" stroke="{color}" '
            f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
        "up_disabled": (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
            f'<path d="M4 10 L8 6 L12 10" fill="none" stroke="{disabled_color}" '
            f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>'
        ),
    }
    paths: dict[str, str] = {}
    for key, content in svgs.items():
        path = icon_dir / f"{key}.svg"
        path.write_text(content, encoding="utf-8")
        paths[key] = path.as_posix()
    return paths


def _build_fallback_stylesheet(palette: QPalette) -> str:
    """Build a modern, Breeze-inspired palette-aware QSS for environments falling back to Qt Fusion."""
    win = palette.color(QPalette.ColorRole.Window)
    base = palette.color(QPalette.ColorRole.Base)
    alt_base = palette.color(QPalette.ColorRole.AlternateBase)
    btn = palette.color(QPalette.ColorRole.Button)
    text = palette.color(QPalette.ColorRole.WindowText)
    btn_text = palette.color(QPalette.ColorRole.ButtonText)
    highlight = palette.color(QPalette.ColorRole.Highlight)
    hl_text = palette.color(QPalette.ColorRole.HighlightedText)

    is_dark = win.lightness() < 128

    def _rgba(color: QColor, alpha: float) -> str:
        return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha:.2f})"

    border = _rgba(QColor(255, 255, 255) if is_dark else QColor(0, 0, 0), 0.16)
    border_strong = _rgba(QColor(255, 255, 255) if is_dark else QColor(0, 0, 0), 0.28)
    border_disabled = _rgba(QColor(255, 255, 255) if is_dark else QColor(0, 0, 0), 0.09)
    btn_bg = btn.lighter(118).name() if is_dark else btn.name()
    btn_hover = btn.lighter(132).name() if is_dark else btn.darker(106).name()
    btn_pressed = btn.darker(110).name() if is_dark else btn.darker(114).name()
    btn_disabled_bg = _rgba(btn, 0.35)
    input_disabled_bg = _rgba(base, 0.42)
    disabled_text = _rgba(text, 0.38)
    header_bg = win.lighter(122).name() if is_dark else win.darker(106).name()
    track_bg = _rgba(QColor(255, 255, 255) if is_dark else QColor(0, 0, 0), 0.14)
    scroll_handle = _rgba(QColor(255, 255, 255) if is_dark else QColor(0, 0, 0), 0.25)
    scroll_hover = _rgba(QColor(255, 255, 255) if is_dark else QColor(0, 0, 0), 0.40)

    chevrons = _write_chevron_svgs(
        color=btn_text.name(),
        disabled_color=QColor(135, 140, 145).name() if is_dark else QColor(160, 165, 170).name(),
    )

    return f"""
QGroupBox {{
    border: 1px solid {border};
    border-radius: 6px;
    margin-top: 2px;
    padding: 24px 8px 8px 8px;
}}
QGroupBox::title {{
    subcontrol-origin: padding;
    subcontrol-position: top center;
    padding: 4px 8px;
    color: {text.name()};
}}
QPushButton {{
    background-color: {btn_bg};
    color: {btn_text.name()};
    border: 1px solid {border_strong};
    border-radius: 5px;
    padding: 4px 10px;
    min-height: 18px;
}}
QPushButton:hover {{
    background-color: {btn_hover};
    border-color: {highlight.name()};
}}
QPushButton:pressed {{
    background-color: {btn_pressed};
}}
QPushButton:disabled {{
    background-color: {btn_disabled_bg};
    color: {disabled_text};
    border-color: {border_disabled};
}}
QLineEdit, QSpinBox {{
    background-color: {base.name()};
    color: {text.name()};
    border: 1px solid {border_strong};
    border-radius: 5px;
    padding: 4px 8px;
    min-height: 18px;
}}
QLineEdit:focus, QSpinBox:focus {{
    border-color: {highlight.name()};
}}
QLineEdit:disabled, QSpinBox:disabled {{
    background-color: {input_disabled_bg};
    color: {disabled_text};
    border-color: {border_disabled};
}}
QSpinBox::up-button, QSpinBox::down-button {{
    subcontrol-origin: border;
    width: 20px;
    border: none;
    background: transparent;
}}
QSpinBox::up-button {{
    subcontrol-position: top right;
}}
QSpinBox::down-button {{
    subcontrol-position: bottom right;
}}
QSpinBox::up-arrow {{
    image: url("{chevrons["up"]}");
    width: 10px;
    height: 10px;
}}
QSpinBox::up-arrow:disabled {{
    image: url("{chevrons["up_disabled"]}");
}}
QSpinBox::down-arrow {{
    image: url("{chevrons["down"]}");
    width: 10px;
    height: 10px;
}}
QSpinBox::down-arrow:disabled {{
    image: url("{chevrons["down_disabled"]}");
}}
QComboBox {{
    combobox-popup: 0;
    background-color: {btn_bg};
    color: {btn_text.name()};
    border: 1px solid {border_strong};
    border-radius: 6px;
    padding: 4px 26px 4px 8px;
    min-height: 18px;
}}
QComboBox:hover {{
    background-color: {btn_hover};
    border-color: {highlight.name()};
}}
QComboBox:focus {{
    border-color: {highlight.name()};
}}
QComboBox:disabled {{
    background-color: {btn_disabled_bg};
    color: {disabled_text};
    border-color: {border_disabled};
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    background: transparent;
}}
QComboBox::down-arrow {{
    image: url("{chevrons["down"]}");
    width: 12px;
    height: 12px;
}}
QComboBox::down-arrow:disabled {{
    image: url("{chevrons["down_disabled"]}");
}}
QComboBox QAbstractItemView {{
    background-color: {base.name()};
    color: {text.name()};
    border: 1px solid {border_strong};
    border-radius: 8px;
    padding: 4px;
    selection-background-color: {highlight.name()};
    selection-color: {hl_text.name()};
    outline: 0;
}}
QComboBox QAbstractItemView::item {{
    padding: 5px 10px;
    border-radius: 6px;
    min-height: 20px;
}}
QComboBox QAbstractItemView::item:selected,
QComboBox QAbstractItemView::item:hover {{
    background-color: {highlight.name()};
    color: {hl_text.name()};
    border-radius: 6px;
}}
QRadioButton::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 8px;
    border: 1px solid {border_strong};
    background-color: {base.name()};
}}
QRadioButton::indicator:hover {{
    border-color: {highlight.name()};
}}
QRadioButton::indicator:checked {{
    width: 8px;
    height: 8px;
    border-radius: 8px;
    border: 4px solid {highlight.name()};
    background-color: {hl_text.name()};
}}
QRadioButton::indicator:disabled {{
    border-color: {border_disabled};
    background-color: {input_disabled_bg};
}}
QTreeView, QTreeWidget, QPlainTextEdit {{
    background-color: {base.name()};
    alternate-background-color: {alt_base.name()};
    color: {text.name()};
    border: 1px solid {border};
    border-radius: 5px;
    selection-background-color: {highlight.name()};
    selection-color: {hl_text.name()};
}}
QHeaderView::section {{
    background-color: {header_bg};
    color: {text.name()};
    border: none;
    border-right: 1px solid {border};
    border-bottom: 1px solid {border};
    padding: 5px 8px;
}}
QProgressBar {{
    border: 1px solid {border};
    border-radius: 5px;
    background-color: {track_bg};
    color: {text.name()};
    min-height: 16px;
    max-height: 16px;
    text-align: center;
}}
QProgressBar::chunk {{
    border-radius: 4px;
    background-color: {highlight.name()};
}}
QFrame[frameShape="6"] {{
    border: 1px solid {border};
    border-radius: 6px;
    background-color: {header_bg};
}}
QSplitter::handle {{
    background-color: transparent;
    width: 6px;
}}
QTabWidget::pane {{
    border: 1px solid {border};
    border-radius: 5px;
    top: -1px;
}}
QTabBar::tab {{
    background-color: {win.name()};
    color: {text.name()};
    border: 1px solid {border};
    border-bottom: none;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
    padding: 5px 12px;
    margin-right: 2px;
}}
QTabBar::tab:selected {{
    background-color: {header_bg};
    border-color: {border_strong};
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {scroll_handle};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: {scroll_hover};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
"""


def apply_fallback_style_if_needed(app: QApplication) -> None:
    """Apply a clean Breeze-inspired stylesheet when Qt falls back to Fusion (e.g. inside AppImage)."""
    style_name = app.style().objectName().lower()
    if style_name in ("fusion", "windows"):
        app.setStyleSheet(_build_fallback_stylesheet(app.palette()))
        logger.debug("Applied palette-aware fallback stylesheet over '%s' style", style_name)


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
    apply_fallback_style_if_needed(app)

    icon_path = get_app_icon_path()
    if icon_path.is_file():
        icon = QIcon(str(icon_path))
        app.setWindowIcon(icon)

    window = MainWindow()
    if icon_path.is_file():
        window.setWindowIcon(app.windowIcon())
    window.show()
    return app.exec()
