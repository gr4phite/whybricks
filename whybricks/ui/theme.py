"""Colors, icons and styles that match Pybricks Code (and Blueprint)."""

import json
from dataclasses import dataclass
from functools import cache

from PySide6.QtCore import QByteArray, QObject, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from whybricks.constants import RESOURCES, VENDOR


@dataclass(frozen=True)
class Colors:
    background: str
    main: str
    tabs: str
    text: str
    muted: str
    icon: str
    divider: str
    accent: str
    active: str
    splitter: str
    splitter_hover: str
    card_header: str
    control: str
    control_border: str
    control_hover: str
    input: str
    hover: str
    pressed: str
    logo: str
    terminal: str
    terminal_text: str
    terminal_selection: str
    popup: str
    popup_border: str
    popup_selected: str
    callout: str
    callout_text: str


LIGHT = Colors(
    background="#f6f7f9",
    main="#eaecf1",
    tabs="#e4e7ed",
    text="#1c2127",
    muted="#5f6b7c",
    icon="#5f6b7c",
    divider="#d0d3d9",
    accent="#215db0",
    active="#2d72d2",
    splitter="#dce0e5",
    splitter_hover="#abb3bf",
    card_header="#ffffff",
    control="#fafbfc",
    control_border="#c5cad1",
    control_hover="#edeff2",
    input="#ffffff",
    hover="#e6e8ec",
    pressed="#d3d7de",
    logo="#c5cbd3",
    terminal="#ffffff",
    terminal_text="#000000",
    terminal_selection="#b5d5ff",
    popup="#f3f3f3",
    popup_border="#c8c8c8",
    popup_selected="#0060c0",
    callout="#f3e9e3",
    callout_text="#935610",
)

DARK = Colors(
    background="#252a31",
    main="#2e343d",
    tabs="#323942",
    text="#f6f7f9",
    muted="#abb3bf",
    icon="#abb3bf",
    divider="#4a5059",
    accent="#8abbff",
    active="#4c90f0",
    splitter="#383e47",
    splitter_hover="#5f6b7c",
    card_header="#2f343c",
    control="#383e47",
    control_border="#535a64",
    control_hover="#2f343c",
    input="#1b1f24",
    hover="#343a43",
    pressed="#404854",
    logo="#5f6b7c",
    terminal="#000000",
    terminal_text="#ffffff",
    terminal_selection="#515151",
    popup="#252526",
    popup_border="#454545",
    popup_selected="#04395e",
    callout="#42382f",
    callout_text="#fbb360",
)

BLUE = "#0088ce"
BLUE_HOVER = "#0078b5"
RED = "#cd4246"
RED_HOVER = "#ac2f33"
GREEN = "#238551"
ORANGE = "#fbb360"
ORANGE_HOVER = "#ec9a3c"


class Theme(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.dark = False
        self.zoom = 0

    @property
    def colors(self) -> Colors:
        return DARK if self.dark else LIGHT

    def load(self, settings: QSettings) -> None:
        self._settings = settings
        system = QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        saved = settings.value("appearance/darkMode")
        self.dark = system if saved is None else saved in (True, "true")
        self.zoom = int(settings.value("appearance/zoom", 0))
        self.apply()

    def set_dark(self, dark: bool) -> None:
        self.dark = dark
        self._settings.setValue("appearance/darkMode", dark)
        self.apply()

    def set_zoom(self, zoom: int) -> None:
        self.zoom = max(-4, min(12, zoom))
        self._settings.setValue("appearance/zoom", self.zoom)
        self.changed.emit()

    def apply(self) -> None:
        QApplication.instance().setStyleSheet(style_sheet(self.colors))
        self.changed.emit()

    @property
    def code_font(self) -> QFont:
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPixelSize(18 + 2 * self.zoom)
        font.setStyleHint(QFont.StyleHint.Monospace)
        return font


theme = Theme()


@cache
def _icon_paths() -> dict[str, list[str]]:
    return json.loads((VENDOR / "icons.json").read_text())


@cache
def _renderer(name: str, color: str) -> QSvgRenderer:
    file = RESOURCES / "icons" / f"{name}.svg"
    if file.exists():
        svg = file.read_text().replace('fill="#ffffff"', f'fill="{color}"')
    else:
        paths = "".join(f'<path d="{d}" fill-rule="evenodd"/>' for d in _icon_paths()[name])
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="{color}">{paths}</svg>'
    return QSvgRenderer(QByteArray(svg.encode()))


def paint_icon(painter: QPainter, name: str, rect: QRectF, color: str) -> None:
    _renderer(name, color).render(painter, rect)


def icon_pixmap(name: str, color: str, size: int = 16) -> QPixmap:
    ratio = QApplication.instance().devicePixelRatio()
    pixmap = QPixmap(QSize(size, size) * ratio)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    paint_icon(painter, name, QRectF(0, 0, size, size), color)
    painter.end()
    return pixmap


def icon(name: str, color: str | None = None, size: int = 16) -> QIcon:
    return QIcon(icon_pixmap(name, color or theme.colors.icon, size))


def alpha(color: str, value: float) -> QColor:
    result = QColor(color)
    result.setAlphaF(value)
    return result


def style_sheet(c: Colors) -> str:
    def rgba(color: str, value: float) -> str:
        q = QColor(color)
        return f"rgba({q.red()},{q.green()},{q.blue()},{value})"

    return f"""
    * {{ font-size: 14px; color: {c.text}; }}
    QToolTip {{ background: #404854; color: #f6f7f9; border: none; padding: 6px 8px; }}
    #window, #statusFill {{ background: {c.main}; }}
    #sidebar, #docs {{ background: {c.background}; }}
    #tabbar {{ background: {c.tabs}; }}
    #statusbar {{ background: {BLUE}; }}
    #statusbar * {{ color: #f6f7f9; }}
    #card {{ background: {c.background}; border-radius: 2px; }}
    #cardHeader, #cardFooter {{ background: {c.card_header}; }}
    #cardHeader {{ border-bottom: 1px solid {c.divider}; }}
    #cardFooter {{ border-top: 1px solid {c.divider}; }}
    #popover {{ background: {c.card_header}; border: 1px solid {c.divider}; border-radius: 2px; }}
    #codePopup {{ background: {c.popup}; border: 1px solid {c.popup_border}; }}
    QLabel {{ background: transparent; }}
    QLabel[role="heading"] {{ font-weight: 600; }}
    QLabel[role="title"] {{ font-size: 18px; }}
    QLabel[role="muted"] {{ color: {c.muted}; }}
    QLabel[role="help"] {{ color: {c.muted}; font-size: 12px; }}
    QLabel[role="callout"] {{ background: {c.callout}; color: {c.callout_text}; padding: 14px; }}

    QPushButton {{
        background: {c.control}; border: 1px solid {c.control_border}; border-radius: 2px;
        padding: 0 7px; min-height: 28px;
    }}
    QPushButton:hover {{ background: {c.control_hover}; }}
    QPushButton:pressed, QPushButton:checked {{ background: {c.pressed}; }}
    QPushButton:focus {{ border-color: {c.active}; }}
    QPushButton:disabled {{ color: {rgba(c.muted, 0.6)}; background: {c.hover}; border-color: {c.hover}; }}
    QPushButton[kind="primary"] {{ background: {BLUE}; border-color: {BLUE}; color: white; }}
    QPushButton[kind="primary"]:hover, QPushButton[kind="primary"]:focus {{ background: {BLUE_HOVER}; }}
    QPushButton[kind="primary"]:disabled {{
        background: {rgba(BLUE, 0.5)}; border-color: transparent; color: {rgba("#ffffff", 0.6)};
    }}
    QPushButton[kind="danger"] {{ background: {RED}; border-color: {RED}; color: white; }}
    QPushButton[kind="danger"]:hover, QPushButton[kind="danger"]:focus {{ background: {RED_HOVER}; }}
    QPushButton[kind="minimal"] {{ background: transparent; border: 1px solid transparent; }}
    QPushButton[kind="minimal"]:hover {{ background: {c.hover}; }}
    QPushButton[kind="minimal"]:pressed {{ background: {c.pressed}; }}
    QPushButton[kind="minimal"]:focus {{ border-color: {c.active}; }}
    #statusbar QPushButton[kind="minimal"]:hover {{ background: rgba(255,255,255,0.15); }}
    QPushButton[kind="hub"] {{ border-radius: 8px; padding: 9px; background: {c.control}; }}
    QPushButton[kind="hub"]:hover {{ background: {c.control_hover}; }}
    QPushButton[kind="hub"]:checked {{ background: {c.pressed}; }}
    QPushButton[kind="hub"]:disabled {{ background: transparent; }}

    QLineEdit {{
        background: {c.input}; border: 1px solid {c.control_border}; border-radius: 2px;
        padding: 0 9px; min-height: 28px; selection-background-color: {c.active}; selection-color: white;
    }}
    QLineEdit:focus {{ border-color: {c.active}; }}
    QLineEdit[invalid="true"] {{ border-color: {RED}; }}

    QListWidget, QTextBrowser, QTreeWidget {{
        background: {c.input}; border: 1px solid {c.divider}; outline: none;
        selection-background-color: {c.active}; selection-color: white;
    }}
    QListWidget::item {{ min-height: 28px; padding-left: 6px; }}
    QListWidget::item:hover {{ background: {c.hover}; }}
    QListWidget::item:selected {{ background: {c.active}; color: white; }}
    QTextBrowser[role="plain"] {{ background: transparent; border: none; }}
    #dropzone {{ border: 2px dashed {c.divider}; color: {c.muted}; padding: 18px; border-radius: 2px; }}
    #dropzone:hover {{ border-color: {c.active}; }}

    QMenu {{ background: {c.card_header}; border: 1px solid {c.divider}; padding: 5px; }}
    QMenu::item {{ padding: 6px 24px 6px 8px; border-radius: 2px; }}
    QMenu::item:selected {{ background: {c.hover}; }}
    QMenu::item:disabled {{ color: {rgba(c.muted, 0.6)}; }}
    QMenu::separator {{ height: 1px; background: {c.divider}; margin: 5px 0; }}
    QMenu::icon {{ padding-left: 6px; }}

    QCheckBox::indicator, QRadioButton::indicator {{
        width: 14px; height: 14px; border: 1px solid {c.muted}; background: {c.input};
    }}
    QCheckBox::indicator {{ border-radius: 2px; }}
    QRadioButton::indicator {{ border-radius: 8px; }}
    QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
        background: {BLUE}; border-color: {BLUE};
    }}
    QRadioButton::indicator:checked {{ image: none; border: 4px solid {BLUE}; background: white; width: 8px; height: 8px; }}
    QCheckBox::indicator:checked {{ image: url({(RESOURCES / "icons" / "check.svg").as_posix()}); }}
    QCheckBox::indicator:disabled {{ border-color: {c.divider}; background: {c.hover}; }}

    QProgressBar {{ background: rgba(255,255,255,0.3); border: none; border-radius: 4px; max-height: 8px; min-height: 8px; }}
    QProgressBar::chunk {{ background: white; border-radius: 4px; }}

    QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 14px; margin: 0; }}
    QScrollBar:horizontal {{ background: transparent; height: 14px; margin: 0; }}
    QScrollBar::handle {{ background: {rgba(c.muted, 0.45)}; border-radius: 4px; margin: 3px; }}
    QScrollBar::handle:hover {{ background: {rgba(c.muted, 0.8)}; }}
    QScrollBar::handle:vertical {{ min-height: 30px; }}
    QScrollBar::handle:horizontal {{ min-width: 30px; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
        background: none; border: none; width: 0; height: 0;
    }}
    """
