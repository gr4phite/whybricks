"""Building blocks that look and behave like those in Pybricks Code."""

import re
from collections.abc import Callable
from contextlib import contextmanager
from html import escape

from PySide6.QtCore import QEvent, QEventLoop, QPoint, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QButtonGroup,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QSplitterHandle,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from whybricks.hub.firmware import Hub
from whybricks.i18n import tr
from whybricks.python.modules import EXTENSION, FileNameValidation, validate_file_name
from whybricks.ui.paint import paints
from whybricks.ui.theme import (
    GRAY,
    ON_ORANGE,
    ORANGE,
    ORANGE_HOVER,
    RED,
    YELLOW,
    alpha,
    icon,
    icon_pixmap,
    paint_icon,
    theme,
)


def clear_layout(layout) -> None:
    while item := layout.takeAt(0):
        if widget := item.widget():
            widget.hide()
            widget.deleteLater()
        elif item.layout():
            clear_layout(item.layout())


def new_menu(parent: QWidget) -> QMenu:
    """A menu that is gone after it was closed. Otherwise all of them would stay until the end."""
    menu = QMenu(parent)
    menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    return menu


GUIDE_LINK = "guide#"


def plain(text: str) -> str:
    """For tooltips, which show HTML as soon as the text looks like it. Names of files can look like it."""
    return f"<p>{escape(text)}</p>" if "<" in text else text


def label(text: str, role: str = "", wrap: bool = True, rich: bool = False) -> QLabel:
    """Names and errors come from other people, so HTML has to be asked for. Escape what goes in."""
    result = QLabel()
    result.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
    result.setText(text)
    result.setWordWrap(wrap)
    if rich:
        result.setOpenExternalLinks(False)
        result.linkActivated.connect(lambda link: open_url(link) if link.startswith("https:") else None)
    if role:
        result.setProperty("role", role)
    return result


def guide_link(section: str) -> str:
    """For rich labels, which send it to the main window."""
    return f'<a href="{GUIDE_LINK}{section}">{escape(tr("docs.guide.more"))}</a>'


def button(text: str, on_click: Callable[[], None] | None = None, kind: str = "") -> QPushButton:
    result = QPushButton(text)
    result.setCursor(Qt.CursorShape.PointingHandCursor)
    if kind:
        result.setProperty("kind", kind)
    if on_click:
        result.clicked.connect(lambda: on_click())
    return result


def open_url(url: str) -> None:
    """Only for websites. Other addresses can start programs."""
    address = QUrl(url)
    if address.scheme() in ("https", "http") and address.host():
        QDesktopServices.openUrl(address)


class DocsBrowser(QTextBrowser):
    """Shows documentation from the code of a project, which can be from anybody."""

    def __init__(self) -> None:
        super().__init__()
        self.setOpenLinks(False)
        self.anchorClicked.connect(self.open_link)

    def open_link(self, url: QUrl) -> None:
        open_url(url.toString())

    def loadResource(self, kind: int, name: QUrl) -> None:
        """Pictures could be on another computer, which would then know about it."""
        return None


def paint_spinner(
    painter: QPainter, rect: QRectF, color: str, track: QColor, angle: float, value: float | None
) -> None:
    width = max(2, rect.width() / 10)
    rect = rect.adjusted(width / 2, width / 2, -width / 2, -width / 2)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(track, width))
    painter.drawEllipse(rect)
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    if value is None:
        painter.drawArc(rect, int(-angle * 16), -90 * 16)
    else:
        painter.drawArc(rect, 90 * 16, int(-360 * 16 * max(0.02, value)))


class Spinner(QWidget):
    def __init__(self, size: int = 16, color: str | None = None):
        super().__init__()
        self.setFixedSize(size, size)
        self._color = color
        self._angle = 0
        self._timer = QTimer(self, interval=30)
        self._timer.timeout.connect(self._step)

    def showEvent(self, event) -> None:
        self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()

    def _step(self) -> None:
        self._angle = (self._angle + 12) % 360
        self.update()

    @paints
    def paintEvent(self, event) -> None:
        color = self._color or theme.colors.muted
        paint_spinner(QPainter(self), QRectF(self.rect()), color, alpha(color, 0.25), self._angle, None)


class ToolbarButton(QAbstractButton):
    """A large button in the main toolbar."""

    def __init__(self, icon_name: str, name: str):
        super().__init__()
        self.icon_name = icon_name
        self.first = self.last = True
        self.busy = False
        self.progress: float | None = None
        self._angle = 0
        self.setAccessibleName(name)
        self.setFixedSize(66, 58)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._timer = QTimer(self, interval=30)
        self._timer.timeout.connect(self._step)

    def set_state(self, *, icon_name: str | None = None, enabled: bool = True, tooltip: str = "",
                  busy: bool = False, progress: float | None = None) -> None:  # fmt: skip
        self.icon_name = icon_name or self.icon_name
        self.busy, self.progress = busy, progress
        if busy != self._timer.isActive():
            self._timer.start() if busy else self._timer.stop()
        if tooltip != self.toolTip():
            self.setToolTip(plain(tooltip))
            self.setAccessibleDescription(tooltip)
        self.setEnabled(enabled and not busy)
        self.update()

    def _step(self) -> None:
        self._angle = (self._angle + 12) % 360
        self.update()

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            self.update()
        return super().event(event)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(ORANGE)
        if not self.isEnabled():
            color = alpha(ORANGE, 0.5)
        elif self.isDown() or self.underMouse() or self.isChecked():
            color = QColor(ORANGE_HOVER)

        # only the outer corners of a group are round
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        path.addRoundedRect(rect, 2, 2)
        if not self.first:
            path.addRect(rect.adjusted(0, 0, -4, 0))
        if not self.last:
            path.addRect(rect.adjusted(4, 0, 0, 0))
        painter.fillPath(path, color)

        area = QRectF((self.width() - 50) / 2, (self.height() - 50) / 2, 50, 50)
        if not self.isEnabled() and not self.busy:
            painter.setOpacity(0.4)
        if self.busy:
            inner = area.adjusted(4, 4, -4, -4)
            paint_spinner(painter, inner, ON_ORANGE, alpha(ON_ORANGE, 0.3), self._angle, self.progress)
        else:
            paint_icon(painter, self.icon_name, area, ON_ORANGE)

        if self.hasFocus():
            painter.setPen(QPen(alpha(ON_ORANGE, 0.9), 2))
            painter.drawRect(rect.adjusted(4, 4, -4, -4))


class ToolbarGroup(QWidget):
    def __init__(self, *buttons: ToolbarButton):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for i, b in enumerate(buttons):
            b.first, b.last = i == 0, i == len(buttons) - 1
            layout.addWidget(b)


class FloatingButton(QAbstractButton):
    """A small blue button that floats above the editor."""

    def __init__(self, icon_name: str, parent: QWidget):
        super().__init__(parent)
        self._icon_name = icon_name
        self.setFixedSize(40, 40)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            self.update()
        return super().event(event)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(ORANGE_HOVER if self.underMouse() or self.isChecked() else ORANGE))
        painter.drawRoundedRect(self.rect(), 2, 2)
        paint_icon(painter, self._icon_name, QRectF(11, 11, 18, 18), ON_ORANGE)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(alpha(ON_ORANGE, 0.9), 2))
            painter.drawRect(self.rect().adjusted(3, 3, -3, -3))


class IconButton(QAbstractButton):
    """A button without text, such as those in the file list."""

    def __init__(self, icon_name: str, tooltip: str, on_click: Callable[[], None], color: str | None = None):
        super().__init__()
        self.icon_name = icon_name
        self.color = color
        self.count = 0
        self.setToolTip(plain(tooltip))
        self.setAccessibleName(tooltip)
        self.setFixedSize(30, 30)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda: on_click())

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            self.update()
        return super().event(event)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.underMouse() or self.isDown():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(alpha(self.color or theme.colors.muted, 0.35 if self.isDown() else 0.18))
            painter.drawRoundedRect(self.rect(), 2, 2)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(theme.colors.active), 1.5))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 2, 2)
        area = QRectF((self.width() - 16) / 2, (self.height() - 16) / 2, 16, 16)
        if not self.isEnabled():
            painter.setOpacity(0.4)
        paint_icon(painter, self.icon_name, area, self.color or theme.colors.icon)
        if self.count:
            text = str(self.count) if self.count < 100 else "99+"
            font = self.font()
            font.setPixelSize(10)
            painter.setFont(font)
            width = max(14, painter.fontMetrics().horizontalAdvance(text) + 6)
            badge = QRectF(self.width() - width, 0, width, 14)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(ORANGE))
            painter.drawRoundedRect(badge, 7, 7)
            painter.setPen(QColor(ON_ORANGE))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)

    def set_state(self, enabled: bool, count: int = 0) -> None:
        self.setEnabled(enabled)
        self.count = count
        self.update()


class MenuButton(QAbstractButton):
    """An item in the settings, optionally a link to a website."""

    def __init__(self, icon_name: str, text: str, on_click: Callable[[], None], external: bool = False):
        super().__init__()
        self._icon_name = icon_name
        self._external = external
        self.setText(text)
        self.setAccessibleName(text)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.clicked.connect(lambda: on_click())

    def set(self, icon_name: str, text: str) -> None:
        self._icon_name = icon_name
        self.setText(text)
        self.setAccessibleName(text)
        self.updateGeometry()

    def sizeHint(self) -> QSize:
        width = 32 + self.fontMetrics().horizontalAdvance(self.text()) + 8
        return QSize(width + (16 if self._external else 0), 30)

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            self.update()
        return super().event(event)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = theme.colors
        if self.underMouse() or self.isDown():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c.pressed if self.isDown() else c.hover))
            painter.drawRoundedRect(self.rect(), 2, 2)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(c.active), 1.5))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 2, 2)
        paint_icon(painter, self._icon_name, QRectF(8, 7, 16, 16), c.icon)
        painter.setPen(QColor(c.text))
        painter.drawText(QRect(32, 0, self.width() - 32, 30), Qt.AlignmentFlag.AlignVCenter, self.text())
        if self._external:
            x = 36 + self.fontMetrics().horizontalAdvance(self.text())
            paint_icon(painter, "share", QRectF(x, 5, 12, 12), c.icon)


class DropButton(QAbstractButton):
    """Shows the current choice and opens a menu to make another one."""

    def __init__(self, icon_name: str, tooltip: str, on_click: Callable[[], None]):
        super().__init__()
        self._icon_name = icon_name
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setFixedHeight(30)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda: on_click())

    def sizeHint(self) -> QSize:
        return QSize(60, 30)

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            self.update()
        return super().event(event)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = theme.colors
        if self.underMouse() or self.isDown():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c.pressed if self.isDown() else c.hover))
            painter.drawRoundedRect(self.rect(), 2, 2)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(c.active), 1.5))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 2, 2)
        paint_icon(painter, self._icon_name, QRectF(5, 7, 16, 16), c.icon)
        width = self.width() - 29 - 18
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, width)
        painter.setPen(QColor(c.text))
        painter.drawText(QRectF(29, 0, width, 30), Qt.AlignmentFlag.AlignVCenter, text)
        end = 29 + self.fontMetrics().horizontalAdvance(text)
        paint_icon(painter, "caret-down", QRectF(end + 2, 7, 16, 16), c.icon)


class Divider(QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(1)

    @paints
    def paintEvent(self, event) -> None:
        QPainter(self).fillRect(self.rect(), QColor(theme.colors.divider))


class Switch(QAbstractButton):
    def __init__(self, text: str):
        super().__init__()
        self.setText(text)
        self.setAccessibleName(text)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def sizeHint(self) -> QSize:
        return QSize(36 + self.fontMetrics().horizontalAdvance(self.text()) + 4, 22)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = theme.colors
        painter.setPen(QPen(QColor(c.active), 2) if self.hasFocus() else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(ORANGE) if self.isChecked() else alpha(c.muted, 0.35))
        painter.drawRoundedRect(QRectF(1, 3, 28, 16), 8, 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(15 if self.isChecked() else 3, 5, 12, 12))
        painter.setPen(QColor(c.text))
        painter.drawText(QRect(36, 0, self.width() - 36, 22), Qt.AlignmentFlag.AlignVCenter, self.text())


# splitters


class _Grip(QWidget):
    """The part of a splitter that shows that it can be moved."""

    def __init__(self, handle: "Handle", splitter: QSplitter):
        super().__init__(splitter)
        self._handle = handle
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.horizontal = splitter.orientation() == Qt.Orientation.Horizontal
        self.setFixedSize(15, 27) if self.horizontal else self.setFixedSize(27, 14)

    def follow(self) -> None:
        self.move(self._handle.geometry().center() - self.rect().center())
        self.setVisible(self._handle.isVisible())
        self.raise_()

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._handle.color))
        painter.drawRoundedRect(self.rect(), 4, 4)
        name = "drag-handle-vertical" if self.horizontal else "drag-handle-horizontal"
        center = QRectF(self.rect()).center()
        rect = QRectF(center.x() - 8, center.y() - 8, 16, 16)
        paint_icon(painter, name, rect, theme.colors.muted)


class Handle(QSplitterHandle):
    def __init__(self, orientation: Qt.Orientation, splitter: QSplitter):
        super().__init__(orientation, splitter)
        with splitter.adding_decoration():
            self._grip = _Grip(self, splitter)

    @property
    def color(self) -> str:
        return theme.colors.splitter_hover if self.underMouse() else theme.colors.splitter

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            self.update()
            self._grip.update()
        if event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide):
            QTimer.singleShot(0, self._grip.follow)
        return super().event(event)

    @paints
    def paintEvent(self, event) -> None:
        QPainter(self).fillRect(self.rect(), QColor(self.color))


class Splitter(QSplitter):
    def __init__(self, orientation: Qt.Orientation):
        super().__init__(orientation)
        self.setHandleWidth(4)
        self.setChildrenCollapsible(False)

        self._ignore_children = False

    @contextmanager
    def adding_decoration(self):
        """Splitters think that every child is a pane, unless told otherwise."""
        self._ignore_children = True
        yield
        self._ignore_children = False

    def childEvent(self, event) -> None:
        if not (event.added() and self._ignore_children):
            super().childEvent(event)

    def createHandle(self) -> QSplitterHandle:
        return Handle(self.orientation(), self)


# overlays


def shadow(widget: QWidget, blur: int = 24, offset: int = 6) -> None:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, offset)
    effect.setColor(QColor(0, 0, 0, 90))
    widget.setGraphicsEffect(effect)


class Dialog(QWidget):
    """A dialog inside of the main window."""

    finished = Signal(object)

    def __init__(self, window: QWidget, title: str = "", icon_name: str = "", width: int = 500):
        super().__init__(window)
        self.result: object = None
        self._loop: QEventLoop | None = None
        self._previous_focus = QApplication.focusWidget()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        self.card = QFrame(self)
        self.card.setObjectName("card")
        self._width = width
        self._header: QFrame | None = None
        self.card.setAccessibleName(title)
        shadow(self.card, 40, 14)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        if title:
            header = QFrame()
            header.setObjectName("cardHeader")
            header.setFixedHeight(39)
            row = QHBoxLayout(header)
            row.setContentsMargins(16, 0, 4, 0)
            if icon_name:
                picture = QLabel()
                picture.setPixmap(icon_pixmap(icon_name, theme.colors.icon))
                row.addWidget(picture)
                row.addSpacing(4)
            row.addWidget(label(title, wrap=False), 1)
            row.addWidget(IconButton("cross", tr("close"), self.reject))
            layout.addWidget(header)
            self._header = header

        # small windows can be too small for a dialog
        content = QWidget()
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(16, 16, 16, 16)
        self.body.setSpacing(8)
        self._scrolled = content
        self._area = scrollable(content)
        layout.addWidget(self._area, 1)
        # stays visible while the rest scrolls
        self._footer = QVBoxLayout()
        self._footer.setContentsMargins(16, 0, 16, 16)
        layout.addLayout(self._footer)

        window.installEventFilter(self)

    def add_buttons(self, *buttons: QPushButton) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 8, 0, 0)
        row.addStretch()
        for b in buttons:
            row.addWidget(b)
        self._footer.addLayout(row)

    def popup(self) -> None:
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self._place()
        for toaster in self.window().findChildren(Toaster):
            toaster.raise_()
        self.focus_first()

    def focus_first(self) -> None:
        for widget in self.card.findChildren(QWidget):
            if widget.focusPolicy() & Qt.FocusPolicy.TabFocus and widget.isVisible() and widget.isEnabled():
                if not isinstance(widget, IconButton):
                    widget.setFocus()
                    return
        self.setFocus()

    def exec(self) -> object:
        """Shows the dialog and waits until it is closed."""
        self.popup()
        self._loop = QEventLoop()
        self._loop.exec()
        return self.result

    def accept(self, result: object = True) -> None:
        self._close(result)

    @property
    def has_changes(self) -> bool:
        """If closing the dialog would lose something."""
        return False

    def confirm_discard(self) -> bool:
        if not self.has_changes:
            return True
        question = Dialog(self.parentWidget(), width=360)
        question.body.addWidget(label(tr("dialog.discard")))
        discard = button(tr("dialog.discardButton"), question.accept, "danger")
        question.add_buttons(discard, button(tr("dialog.keepButton"), question.reject, "primary"))
        return bool(question.exec())

    def reject(self) -> None:
        # it can be closed by something else while the question is there
        if self.confirm_discard() and isValid(self):
            self._close(None)

    def close_now(self) -> None:
        """Without a question, because the app closes."""
        self._close(None)

    def _close(self, result: object) -> None:
        if not self.isVisible():
            return
        self.result = result
        self.parentWidget().removeEventFilter(self)
        self.hide()
        if self._previous_focus:
            try:
                self._previous_focus.setFocus()
            except RuntimeError:
                # it was deleted while the dialog was open
                pass
        self.finished.emit(result)
        if self._loop:
            self._loop.quit()
        self.close()

    def _place(self) -> None:
        width = min(self._width, max(240, self.width() - 20))
        self.body.activate()
        inner = self._scrolled.minimumSizeHint().width()
        height = self.body.heightForWidth(max(width, inner)) if self.body.hasHeightForWidth() else -1
        height = max(height, self.body.minimumSize().height())
        if inner > width:
            height += self._area.horizontalScrollBar().sizeHint().height()
        around = self._footer.sizeHint().height() + (self._header.height() if self._header else 0)
        height = min(height + around, self.height() - 20)
        self.card.setGeometry(
            (self.width() - width) // 2, max(10, (self.height() - height) // 2), width, height
        )

    def refresh(self) -> None:
        """Call this when the contents changed size."""
        QTimer.singleShot(0, self, self._place_if_visible)

    def _place_if_visible(self) -> None:
        if self.isVisible():
            self._place()

    def eventFilter(self, watched, event: QEvent) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
            self._place()
        return False

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            self.refresh()
        return super().event(event)

    @paints
    def paintEvent(self, event) -> None:
        QPainter(self).fillRect(self.rect(), alpha("#111418", 0.7))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # a click next to the dialog is easy to do by accident
        if not self.has_changes and not self.card.geometry().contains(event.position().toPoint()):
            self.reject()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
        # otherwise the editor would get keys that no control in here wants

    def focusNextPrevChild(self, forward: bool) -> bool:
        """Keeps the keyboard focus in the dialog."""
        widgets = [
            w
            for w in self.card.findChildren(QWidget)
            if w.focusPolicy() & Qt.FocusPolicy.TabFocus and w.isVisible() and w.isEnabled()
        ]
        if not widgets:
            return False
        current = QApplication.focusWidget()
        index = widgets.index(current) if current in widgets else (-1 if forward else 0)
        widgets[(index + (1 if forward else -1)) % len(widgets)].setFocus(Qt.FocusReason.TabFocusReason)
        return True


class Popover(QFrame):
    """A small message next to the thing that was clicked."""

    def __init__(self, anchor: QWidget, text: str, rich: bool = False):
        super().__init__(anchor.window())
        self.setObjectName("popover")
        shadow(self, 16, 3)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        content = label(text, wrap=False, rich=rich)
        content.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        layout.addWidget(content)
        self.adjustSize()
        self._anchor = anchor

    def popup(self) -> None:
        window = self._anchor.window()
        for other in window.findChildren(Popover):
            if other is not self and other.isVisible():
                other.dismiss()
        top = self._anchor.mapTo(window, QPoint(self._anchor.width() // 2, 0))
        x = max(6, min(top.x() - self.width() // 2, window.width() - self.width() - 6))
        self.move(x, top.y() - self.height() - 10)
        self.show()
        self.raise_()
        QApplication.instance().installEventFilter(self)

    def dismiss(self) -> None:
        QApplication.instance().removeEventFilter(self)
        self.hide()
        self.deleteLater()

    def eventFilter(self, watched, event: QEvent) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress and isinstance(watched, QWidget):
            if watched is not self and not self.isAncestorOf(watched):
                self.dismiss()
        elif event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.dismiss()
            return True
        return False


MAX_TOASTS = 4
MAX_TEXT = 1500


class Toast(QFrame):
    closed = Signal(str)

    COLORS = {"primary": GRAY, "danger": RED, "warning": YELLOW}
    ICONS = {"primary": "info-sign", "danger": "error", "warning": "warning-sign"}

    def __init__(self, parent: QWidget, intent: str, icon_name: str = ""):
        super().__init__(parent)
        self._intent = intent
        self._icon = icon_name or self.ICONS[intent]
        self.text_color = "#1c2127" if intent == "warning" else "#ffffff"
        self.key = ""
        shadow(self, 20, 5)

        self.setStyleSheet(
            f"* {{ color: {self.text_color}; background: transparent; }}"
            f"a {{ color: {self.text_color}; }}"
            "QPushButton { background: rgba(255,255,255,0.18); border: 1px solid rgba(255,255,255,0.35); }"
            "QPushButton:hover, QPushButton:focus { background: rgba(255,255,255,0.32); }"
        )
        row = QHBoxLayout(self)
        row.setContentsMargins(38, 12, 6, 12)
        row.setSpacing(6)
        self.content = QVBoxLayout()
        self.content.setSpacing(8)
        row.addLayout(self.content, 1)
        close = IconButton("cross", tr("close"), self.dismiss, self.text_color)
        row.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)

        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self.dismiss)

    def add_text(self, *texts: str, rich: bool = False) -> None:
        for text in texts:
            widget = label(text if rich else text[:MAX_TEXT], rich=rich)
            widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            self.content.addWidget(widget)

    def add_code(self, text: str) -> None:
        widget = QLabel()
        widget.setTextFormat(Qt.TextFormat.PlainText)
        widget.setText(text[:MAX_TEXT])
        widget.setWordWrap(True)
        widget.setFont(theme.code_font)
        widget.setStyleSheet(f"font-family: '{theme.code_font.family()}'; font-size: 14px;")
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.content.addWidget(widget)

    def add_buttons(self, *buttons: tuple[str, str, Callable[[], None], bool]) -> None:
        """Each button has an icon, a text, an action and whether it closes the toast."""
        row = QHBoxLayout()
        for icon_name, text, action, closes in buttons:

            def run(action=action, closes=closes) -> None:
                if closes:
                    self.dismiss()
                action()

            b = button(f" {text}" if icon_name else text, run)
            if icon_name:
                b.setIcon(icon(icon_name, self.text_color))
            row.addWidget(b)
        row.addStretch()
        self.content.addLayout(row)

    def close_after(self, milliseconds: int) -> None:
        self._timer.start(milliseconds) if milliseconds else self._timer.stop()

    def dismiss(self) -> None:
        self.closed.emit(self.key)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.COLORS[self._intent]))
        painter.drawRoundedRect(self.rect(), 2, 2)
        paint_icon(painter, self._icon, QRectF(12, 12, 16, 16), self.text_color)


class Toaster(QWidget):
    """Shows messages at the top of the window, the newest one first."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self._toasts: dict[str, Toast] = {}
        self._count = 0
        window.installEventFilter(self)
        self.hide()

    def show_toast(self, toast: Toast, key: str = "", timeout: int = 5000) -> None:
        """Shows a message, replacing the one that has the same key."""
        if not key:
            self._count += 1
            key = f"toast-{self._count}"
        if old := self._toasts.pop(key, None):
            old.hide()
            old.deleteLater()
        toast.key = key
        toast.closed.connect(self.dismiss)
        toast.close_after(timeout)
        self._toasts[key] = toast
        for oldest in list(self._toasts)[:-MAX_TOASTS]:
            self.dismiss(oldest)
        toast.show()
        self._place()

    def get(self, key: str) -> Toast | None:
        return self._toasts.get(key)

    def dismiss(self, key: str) -> None:
        if toast := self._toasts.pop(key, None):
            toast.hide()
            toast.deleteLater()
            self._place()

    @property
    def toasts(self) -> list[Toast]:
        return list(self._toasts.values())

    def _place(self) -> None:
        if not self._toasts:
            self.hide()
            return
        margin, y, widest = 30, 20, 0
        available = self.parentWidget().width() - 40
        sizes = []
        for toast in reversed(self._toasts.values()):
            toast.setMaximumWidth(700)
            width = max(370, min(560, toast.sizeHint().width(), available))
            height = toast.layout().heightForWidth(width)
            if height <= 0:
                height = toast.sizeHint().height()
            sizes.append((toast, width, height))
            widest = max(widest, width)
        for toast, width, height in sizes:
            toast.setGeometry(margin + (widest - width) // 2, y, width, height)
            y += height + 12
        # cover no more than necessary, since clicks don't go through
        self.setGeometry(
            (self.parentWidget().width() - widest) // 2 - margin,
            0,
            widest + 2 * margin,
            min(y + margin, self.parentWidget().height()),
        )
        self.show()
        self.raise_()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            QTimer.singleShot(0, self._place)
        return super().event(event)

    def eventFilter(self, watched, event: QEvent) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self._place()
        return False


# form controls


class HubPicker(QWidget):
    changed = Signal()

    def __init__(self, settings, size: int = 96):
        super().__init__()
        self._settings = settings
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(10)
        self._group = QButtonGroup(self)
        self._buttons: dict[Hub, QPushButton] = {}
        saved = settings.value("hubPicker/selectedHub", Hub.MOVE.value)
        for i, hub in enumerate(Hub):
            b = QPushButton()
            b.setProperty("kind", "hub")
            b.setCheckable(True)
            b.setChecked(hub.value == saved)
            b.setToolTip(hub.label)
            b.setAccessibleName(hub.label)
            b.setFixedSize(size + 20, size + 20)
            ratio = QApplication.instance().devicePixelRatio()
            pixmap = QPixmap(str(hub.image)).scaled(
                QSize(size, size) * ratio,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            pixmap.setDevicePixelRatio(ratio)
            b.setIcon(pixmap)
            b.setIconSize(QSize(size, size))
            b.clicked.connect(lambda _, hub=hub: self._select(hub))
            self._group.addButton(b)
            self._buttons[hub] = b
            grid.addWidget(b, i // 4, i % 4)
        grid.setColumnStretch(4, 1)

    @property
    def hub(self) -> Hub:
        return next((h for h, b in self._buttons.items() if b.isChecked()), Hub.MOVE)

    def _select(self, hub: Hub) -> None:
        self._settings.setValue("hubPicker/selectedHub", hub.value)
        self.changed.emit()


class FileNameField(QWidget):
    changed = Signal()

    def __init__(self, existing: list[str], name: str = ""):
        super().__init__()
        self._existing = existing
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(label(tr("explorer/fileNameFormGroup.label"), "heading"))
        self._help = label("", "help", rich=True)
        self._help.linkActivated.connect(lambda _: self._fix())
        layout.addWidget(self._help)
        self.input = QLineEdit(name)
        self.input.setAccessibleName(tr("explorer/fileNameFormGroup.label"))
        self.input.setTextMargins(0, 0, 40, 0)
        layout.addWidget(self.input)
        tag = QLabel(EXTENSION, self.input)
        tag.setStyleSheet(
            "background: #5f6b7c; color: white; font-size: 12px; border-radius: 2px; padding: 1px 5px;"
        )
        row = QHBoxLayout(self.input)
        row.setContentsMargins(0, 0, 4, 0)
        row.addStretch()
        row.addWidget(tag)
        self.input.textChanged.connect(self._validate)
        self._validate()

    @property
    def file_name(self) -> str:
        return self.input.text() + EXTENSION

    @property
    def is_valid(self) -> bool:
        return self._result == FileNameValidation.OK

    def _validate(self) -> None:
        self._result = validate_file_name(self.input.text(), self._existing)
        prefix = "explorer/fileNameFormGroup.helpText."
        code = "<code>{}</code>".format
        text = {
            FileNameValidation.OK: lambda: tr(prefix + "isOk"),
            FileNameValidation.EMPTY: lambda: tr(prefix + "isEmpty"),
            FileNameValidation.HAS_SPACES: lambda: tr(prefix + "hasSpaces"),
            FileNameValidation.HAS_EXTENSION: lambda: tr(prefix + "hasFileExtension"),
            FileNameValidation.INVALID_FIRST_CHARACTER: lambda: tr(
                prefix + "hasInvalidFirstCharacter", letters=code("a…z"), underscore=code("_")
            ),
            FileNameValidation.INVALID_CHARACTERS: lambda: tr(
                prefix + "hasInvalidCharacters",
                letters=code("a…z"),
                numbers=code("0…9"),
                underscore=code("_"),
            ),
            FileNameValidation.ALREADY_EXISTS: lambda: tr(prefix + "alreadyExists"),
        }[self._result]()
        if self._result in (
            FileNameValidation.HAS_SPACES,
            FileNameValidation.HAS_EXTENSION,
            FileNameValidation.INVALID_CHARACTERS,
        ):
            text += f' <a href="fix" style="color: {theme.colors.accent}">{tr(prefix + "fixIt")}</a>'
        self._help.setText(text)
        self.input.setProperty("invalid", not self.is_valid)
        self.input.style().unpolish(self.input)
        self.input.style().polish(self.input)
        self.changed.emit()

    def _fix(self) -> None:
        self.input.setText(fix_file_name(self.input.text(), self._result))
        self.input.setFocus()


def fix_file_name(name: str, problem: FileNameValidation) -> str:
    if problem == FileNameValidation.HAS_SPACES:
        return re.sub(r"\s+", "_", name.strip())
    if problem == FileNameValidation.HAS_EXTENSION:
        return re.sub(r"\.\w+$", "", name)
    return re.sub(r"[^A-Za-z0-9_]+", "_", name.strip())


def scrollable(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(widget)
    area.viewport().setAutoFillBackground(False)
    widget.setAutoFillBackground(False)
    return area


def bold(text: str) -> str:
    return f"<b>{escape(text)}</b>"
