"""Colors, icons and styles of the app."""

import re
from dataclasses import dataclass
from functools import cache

from PySide6.QtCore import QObject, QRectF, QSettings, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QPainter,
    QPainterPath,
    QPalette,
    QPixmap,
    QTransform,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from whybricks.constants import RESOURCES
from whybricks.settings import read_number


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
    on_active: str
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
    accent="#ad4a00",
    active="#c2540a",
    on_active="#ffffff",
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
    terminal_selection="#ffd3ad",
    popup="#f3f3f3",
    popup_border="#c8c8c8",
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
    accent="#ffab66",
    active="#ff964a",
    on_active="#2a1200",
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
    terminal_selection="#6b4423",
    popup="#252526",
    popup_border="#454545",
    callout="#42382f",
    callout_text="#fbb360",
)

# Lines in graphs. Neighbors can be told apart with color blindness, so keep the order.
GRAPH_LIGHT = ("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948")
GRAPH_DARK = ("#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9", "#e66767")

ORANGE = "#f98426"
ORANGE_HOVER = "#ec7110"
# white is hard to read on orange
ON_ORANGE = "#2a1200"
GRAY = "#404854"
RED = "#cd4246"
RED_HOVER = "#ac2f33"
GREEN = "#238551"
YELLOW = "#f5cf4d"


class Theme(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.dark = False
        self.zoom = 0

    @property
    def colors(self) -> Colors:
        return DARK if self.dark else LIGHT

    @property
    def graph_colors(self) -> tuple[str, ...]:
        return GRAPH_DARK if self.dark else GRAPH_LIGHT

    def load(self, settings: QSettings) -> None:
        self._settings = settings
        system = QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        saved = settings.value("appearance/darkMode")
        self.dark = system if saved is None else saved in (True, "true")
        self.zoom = int(read_number(settings, "appearance/zoom", 0, -4, 12))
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
        app = QApplication.instance()
        # style sheets can't change links
        palette = app.palette()
        palette.setColor(QPalette.ColorRole.Link, QColor(self.colors.active))
        app.setPalette(palette)
        app.setStyleSheet(style_sheet(self.colors))
        self.changed.emit()

    @property
    def code_font(self) -> QFont:
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setPixelSize(18 + 2 * self.zoom)
        font.setStyleHint(QFont.StyleHint.Monospace)
        return font


theme = Theme()


ICON_SIZE = 16


@cache
def _icons() -> dict[str, QPainterPath]:
    """Reads the pixels of all icons. Each path is 16 by 16 units."""
    result = {}
    text = "\n".join(line for line in (RESOURCES / "icons.txt").read_text().splitlines() if line[:2] != "# ")
    for block in text.strip().split("\n\n"):
        name, *rows = block.splitlines()
        left, top = (ICON_SIZE - len(rows[0])) // 2, (ICON_SIZE - len(rows)) // 2
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        for y, row in enumerate(rows):
            for run in re.finditer("#+", row):
                path.addRect(left + run.start(), top + y, len(run[0]), 1)
        result[name] = path.simplified()
    return result


def paint_icon(painter: QPainter, name: str, rect: QRectF, color: str) -> None:
    """Paints an icon as large as fits well, with every pixel on the grid of the screen."""
    transform = painter.deviceTransform()
    painter.save()
    if transform.isRotating():
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(rect.topLeft())
        painter.scale(rect.width() / ICON_SIZE, rect.height() / ICON_SIZE)
    else:
        area = transform.mapRect(rect)
        pixel = max(1, int(area.width() / ICON_SIZE + 0.5))
        margin = (area.width() - pixel * ICON_SIZE) / 2
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        target = QTransform(pixel, 0, 0, pixel, round(area.left() + margin), round(area.top() + margin))
        # Qt adds the scale of the screen and the position of the widget to every transform
        inverse, _ = (painter.worldTransform().inverted()[0] * transform).inverted()
        painter.setTransform(target * inverse)
    painter.fillPath(_icons()[name], QColor(color))
    painter.restore()


def _new_pixmap(size: float) -> QPixmap:
    ratio = QApplication.instance().devicePixelRatio()
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    return pixmap


def app_pixmap(size: int) -> QPixmap:
    pixmap = _new_pixmap(size)
    painter = QPainter(pixmap)
    QSvgRenderer(str(RESOURCES / "icons" / "app.svg")).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def icon_pixmap(name: str, color: str, size: float = ICON_SIZE) -> QPixmap:
    ratio = QApplication.instance().devicePixelRatio()
    pixel = max(1, int(size * ratio / ICON_SIZE + 0.5))
    pixmap = _new_pixmap(pixel * ICON_SIZE / ratio)
    painter = QPainter(pixmap)
    paint_icon(painter, name, QRectF(0, 0, pixmap.width() / ratio, pixmap.height() / ratio), color)
    painter.end()
    return pixmap


def icon(name: str, color: str | None = None) -> QIcon:
    # Qt shrinks icons that are too large, which would blur them
    ratio = QApplication.instance().devicePixelRatio()
    return QIcon(icon_pixmap(name, color or theme.colors.icon, ICON_SIZE * int(ratio) / ratio))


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
    #graph, #field {{ background: {c.terminal}; }}
    #clock {{ font-size: 34px; font-weight: 600; }}
    #tabbar {{ background: {c.tabs}; }}
    #statusbar {{ background: {ORANGE}; }}
    #statusbar * {{ color: {ON_ORANGE}; }}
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
    QLabel[role="section"] {{ font-weight: 600; }}
    QLabel[role="warning"] {{ color: {RED}; }}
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
    QPushButton[kind="primary"] {{ background: {ORANGE}; border-color: {ORANGE}; color: {ON_ORANGE}; }}
    QPushButton[kind="primary"]:hover, QPushButton[kind="primary"]:focus {{ background: {ORANGE_HOVER}; }}
    QPushButton[kind="primary"]:disabled {{
        background: {rgba(ORANGE, 0.5)}; border-color: transparent; color: {rgba(c.text, 0.5)};
    }}
    QPushButton[kind="danger"] {{ background: {RED}; border-color: {RED}; color: white; }}
    QPushButton[kind="danger"]:hover, QPushButton[kind="danger"]:focus {{ background: {RED_HOVER}; }}
    QPushButton[kind="minimal"] {{ background: transparent; border: 1px solid transparent; }}
    QPushButton[kind="minimal"]:hover {{ background: {c.hover}; }}
    QPushButton[kind="minimal"]:pressed {{ background: {c.pressed}; }}
    QPushButton[kind="minimal"]:focus {{ border-color: {c.active}; }}
    #statusbar QPushButton[kind="minimal"]:hover {{ background: rgba(0,0,0,0.12); }}
    QPushButton[kind="hub"] {{ border-radius: 8px; padding: 9px; background: {c.control}; }}
    QPushButton[kind="hub"]:hover {{ background: {c.control_hover}; }}
    QPushButton[kind="hub"]:checked {{ background: {c.pressed}; }}
    QPushButton[kind="hub"]:disabled {{ background: transparent; }}

    QLineEdit, QSpinBox, QPlainTextEdit[role="input"] {{
        background: {c.input}; border: 1px solid {c.control_border}; border-radius: 2px;
        padding: 0 9px; min-height: 28px; selection-background-color: {c.active}; selection-color: {c.on_active};
    }}
    QLineEdit:focus, QSpinBox:focus, QPlainTextEdit[role="input"]:focus {{ border-color: {c.active}; }}
    QLineEdit[invalid="true"] {{ border-color: {RED}; }}

    QListWidget, QTextBrowser, QTreeWidget {{
        background: {c.input}; border: 1px solid {c.divider}; outline: none;
        selection-background-color: {c.active}; selection-color: {c.on_active};
    }}
    QHeaderView::section {{
        background: {c.card_header}; color: {c.muted}; border: none; border-bottom: 1px solid {c.divider}; padding: 5px 6px;
    }}
    QListWidget::item {{ min-height: 28px; padding-left: 6px; }}
    QTreeWidget::item {{ min-height: 26px; padding-left: 6px; }}
    QListWidget::item:hover {{ background: {c.hover}; }}
    QListWidget::item:selected {{ background: {c.active}; color: {c.on_active}; }}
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
        width: 16px; height: 16px; border: 1px solid {c.muted}; background: {c.input};
    }}
    QCheckBox::indicator {{ border-radius: 2px; }}
    QRadioButton::indicator {{ border-radius: 9px; }}
    QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
        background: {ORANGE}; border-color: {ORANGE};
    }}
    QRadioButton::indicator:checked {{ image: none; border: 4px solid {ORANGE}; background: white; width: 10px; height: 10px; }}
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
