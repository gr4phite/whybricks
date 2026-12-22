"""Points out the most important buttons."""

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPainterPath, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from whybricks.constants import APP_NAME, LEGO
from whybricks.i18n import tr
from whybricks.ui.theme import alpha, icon_pixmap, theme
from whybricks.ui.widgets import IconButton, bold, button, clear_layout, label, shadow


def inline_icon(name: str) -> str:
    """An icon that can be used inside of text."""
    from PySide6.QtCore import QBuffer, QIODevice

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    icon_pixmap(name, theme.colors.icon).save(buffer, "PNG")
    data = bytes(buffer.data().toBase64()).decode()
    return f'<img src="data:image/png;base64,{data}" width="16" height="16">'


class Tour(QWidget):
    def __init__(self, window: QWidget, steps: list[tuple]):
        """Each step has a function that makes its target visible and returns it, and texts."""
        super().__init__(window)
        self._steps = steps
        self._index = 0
        self._target = QRect()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._card = QFrame(self)
        self._card.setObjectName("card")
        self._card.setFixedWidth(380)
        shadow(self._card, 20, 4)
        self._layout = QVBoxLayout(self._card)
        self._layout.setContentsMargins(16, 6, 10, 12)
        window.installEventFilter(self)
        self.setGeometry(window.rect())
        self.show()
        self.raise_()
        self._show()

    def _show(self) -> None:
        find, texts = self._steps[self._index]
        self._widget = find()
        clear_layout(self._layout)
        top = QHBoxLayout()
        top.addStretch()
        top.addWidget(IconButton("cross", tr("tour.close"), self._stop))
        self._layout.addLayout(top)
        for text in texts:
            widget = label(text)
            widget.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._layout.addWidget(widget)
        self._layout.addSpacing(10)
        row = QHBoxLayout()
        if self._index:
            row.addWidget(button(tr("tour.back"), lambda: self._go(-1), "minimal"))
        row.addStretch()
        is_last = self._index == len(self._steps) - 1
        text = tr("tour.last") if is_last else f"{tr('tour.next')} ({self._index + 1}/{len(self._steps)})"
        self._next = button(text, lambda: self._go(1), "primary")
        row.addWidget(self._next)
        self._layout.addLayout(row)
        # the target may only get its position now
        QTimer.singleShot(0, self._place)

    def _place(self) -> None:
        window = self.parentWidget()
        self.setGeometry(window.rect())
        self._target = QRect(self._widget.mapTo(window, QPoint(0, 0)), self._widget.size()).adjusted(
            -10, -10, 10, 10
        )
        self._layout.activate()
        height = max(self._layout.heightForWidth(380), self._layout.minimumSize().height())
        self._card.resize(380, height)
        below = self._target.bottom() + height + 30 < self.height()
        y = self._target.bottom() + 26 if below else self._target.top() - height - 26
        x = max(10, min(self._target.center().x() - 190, self.width() - 390))
        self._card.move(x, y)
        self._below = below
        self._next.setFocus()
        self.update()

    def _go(self, direction: int) -> None:
        self._index += direction
        if self._index >= len(self._steps):
            self._stop()
        else:
            self._show()

    def _stop(self) -> None:
        self.parentWidget().removeEventFilter(self)
        self.close()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRect(QRectF(self.rect()))
        hole = QPainterPath()
        hole.addRoundedRect(QRectF(self._target), 4, 4)
        painter.fillPath(path.subtracted(hole), alpha("#000000", 0.5))
        if not self._target.isNull():
            x = self._target.center().x()
            y = self._card.y() if self._below else self._card.geometry().bottom()
            tip = -14 if self._below else 14
            arrow = QPainterPath()
            arrow.addPolygon(QPolygonF([QPoint(x - 16, y), QPoint(x, y + tip), QPoint(x + 16, y)]))
            painter.fillPath(arrow, alpha(theme.colors.background, 1))

    def mousePressEvent(self, event) -> None:
        pass

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._stop()

    def eventFilter(self, watched, event: QEvent) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize:
            QTimer.singleShot(0, self._place)
        return False


def make_steps(window) -> list[tuple]:
    def in_sidebar(panel: str, widget: str):
        def find() -> QWidget:
            window.show_sidebar(panel)
            return getattr(getattr(window, panel), widget)

        return find

    steps = "tour.steps."
    return [
        (
            in_sidebar("settings_panel", "tour_button"),
            [
                tr(steps + "welcome.message", appName=APP_NAME),
                tr(steps + "welcome.action", next=bold(tr("tour.next"))),
            ],
        ),
        (
            in_sidebar("settings_panel", "install_button"),
            [tr(steps + "flashPybricksFirmware.message", appName=APP_NAME)],
        ),
        (
            in_sidebar("settings_panel", "restore_button"),
            [tr(steps + "restoreOfficialFirmware.message", lego=LEGO)],
        ),
        (in_sidebar("explorer", "add_button"), [tr(steps + "newFile.message", icon=inline_icon("plus"))]),
        (
            in_sidebar("explorer", "archive_button"),
            [tr(steps + "backupFiles.message", icon=inline_icon("archive"))],
        ),
        (lambda: window.bluetooth_button, [tr(steps + "connectToHub.message")]),
        (
            lambda: window.run_button,
            [
                tr(steps + "downloadAndRun.message", icon=inline_icon("play")),
                tr(steps + "downloadAndRun.runAgain"),
            ],
        ),
    ]
