"""Draws the numbers that a program prints."""

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from whybricks.i18n import tr
from whybricks.telemetry import Telemetry
from whybricks.ui.paint import paints
from whybricks.ui.theme import alpha, theme
from whybricks.ui.widgets import GUIDE_LINK, IconButton, clear_layout, guide_link, label, scrollable

# more lines than there are colors would look alike
MAX_LINES = 8
LEGEND_WIDTH = 170
MIN_SPAN = 0.05


def nice_step(span: float, count: int) -> float:
    """The distance between round numbers, so that about as many as wanted fit."""
    raw = span / max(1, count)
    power = 10 ** math.floor(math.log10(raw))
    return power * next(f for f in (1, 2, 5, 10) if f * power >= raw * 0.999)


def ticks(low: float, high: float, count: int) -> list[tuple[float, str]]:
    step = nice_step(high - low, count)
    digits = max(0, -math.floor(math.log10(step)))
    first = math.ceil(low / step)
    # adding 0 turns -0 into 0
    values = [i * step + 0.0 for i in range(first, math.floor(high / step) + 1)]
    return [(v, f"{v:.{digits}f}") for v in values]


class LegendItem(QAbstractButton):
    """The name and value of a line. A click hides the line."""

    def __init__(self, name: str, index: int, on_click: Callable[[], None]):
        super().__init__()
        self._name = name
        self._index = index
        self.value = ""
        self.setCheckable(True)
        self.setChecked(True)
        self.setFixedHeight(24)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(name)
        self.setToolTip(f"{name}\n{tr('graph.legendTooltip')}")
        self.toggled.connect(lambda: on_click())

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        c = theme.colors
        if self.underMouse():
            painter.fillRect(self.rect(), QColor(c.hover))
        color = QColor(theme.graph_colors[self._index])
        square = QRectF(6, 7, 10, 10)
        if self.isChecked():
            painter.fillRect(square, color)
        else:
            painter.setPen(QPen(color, 2))
            painter.drawRect(square.adjusted(1, 1, -1, -1))
        painter.setPen(QColor(c.text if self.isChecked() else c.muted))
        metrics = self.fontMetrics()
        right = metrics.horizontalAdvance(self.value)
        painter.drawText(
            QRectF(0, 0, self.width() - 6, 24),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            self.value,
        )
        width = self.width() - 22 - 6 - right - 8
        name = metrics.elidedText(self._name, Qt.TextElideMode.ElideRight, width)
        painter.drawText(QRectF(22, 0, width, 24), Qt.AlignmentFlag.AlignVCenter, name)
        if self.hasFocus():
            painter.setPen(QColor(c.active))
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


class Plot(QWidget):
    """The lines. Scroll to zoom, drag to move and double-click to see everything."""

    hovered = Signal()

    def __init__(self, telemetry: Telemetry):
        super().__init__()
        self._telemetry = telemetry
        self.hidden: set[str] = set()
        self.separate = False
        # how many seconds are visible, or None for all
        self._span: float | None = None
        # the last visible time, or None to follow the newest
        self._end: float | None = None
        self._mouse: float | None = None
        self._dragged: tuple[float, float] | None = None
        self.setMouseTracking(True)
        self.setMinimumWidth(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def names(self) -> list[str]:
        return list(self._telemetry.series)[:MAX_LINES]

    # time

    def reset(self) -> None:
        self._span = self._end = None
        self.update()

    def _limits(self) -> tuple[float, float]:
        rows = self._telemetry.rows
        return (rows[0][0], max(rows[-1][0], rows[0][0] + MIN_SPAN)) if rows else (0.0, 1.0)

    def view(self) -> tuple[float, float]:
        first, last = self._limits()
        if self._span is None:
            return first, last
        end = last if self._end is None else min(last, max(self._end, first + self._span))
        return max(first, end - self._span), end

    def _set_view(self, start: float, span: float) -> None:
        first, last = self._limits()
        if span >= last - first:
            self.reset()
            return
        self._span = max(MIN_SPAN, span)
        end = max(first, start) + self._span
        self._end = None if end >= last else end
        self.update()

    def _area(self) -> QRectF:
        """Where all lines are, between the labels."""
        return QRectF(self.rect()).adjusted(56, 10, -12, -24)

    def _time_at(self, x: float) -> float:
        start, end = self.view()
        area = self._area()
        return start + (x - area.left()) / max(1, area.width()) * (end - start)

    @property
    def hovered_time(self) -> float | None:
        """The time of the closest measurement to the mouse."""
        if self._mouse is None or not self._telemetry.rows:
            return None
        rows = self._telemetry.rows
        wanted = self._time_at(self._mouse)
        i = bisect_left(rows, wanted, key=lambda r: r[0])
        times = [r[0] for r in rows[max(0, i - 1) : i + 1]]
        start, end = self.view()
        return min(max(min(times, key=lambda t: abs(t - wanted)), start), end)

    def value(self, name: str) -> float:
        """The newest value, or the one at the mouse."""
        times, values = self._telemetry.series[name]
        time = self.hovered_time
        return values[-1 if time is None else max(0, bisect_right(times, time) - 1)]

    # mouse

    def wheelEvent(self, event) -> None:
        if not self._telemetry.rows or not event.angleDelta().y():
            return
        start, end = self.view()
        factor = 0.8 ** (event.angleDelta().y() / 120)
        time = min(max(self._time_at(event.position().x()), start), end)
        self._set_view(time - (time - start) * factor, (end - start) * factor)
        self.hovered.emit()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragged = (event.position().x(), self.view()[0])

    def mouseMoveEvent(self, event) -> None:
        x = event.position().x()
        area = self._area()
        self._mouse = x if area.left() <= x <= area.right() else None
        if self._dragged and self._span is not None:
            start_x, start = self._dragged
            first, last = self._limits()
            moved = start - (x - start_x) / max(1, area.width()) * self._span
            self._set_view(min(max(first, moved), last - self._span), self._span)
        self.hovered.emit()
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        self._dragged = None

    def mouseDoubleClickEvent(self, event) -> None:
        self.reset()

    def leaveEvent(self, event) -> None:
        self._mouse = None
        self.hovered.emit()
        self.update()

    # painting

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = theme.colors
        painter.fillRect(self.rect(), QColor(c.terminal))
        font = self.font()
        font.setPixelSize(12)
        painter.setFont(font)
        names = [n for n in self.names() if n not in self.hidden]
        area = self._area()
        if not self._telemetry.rows:
            return
        if area.width() < 20 or area.height() < 10:
            return

        start, end = self.view()

        def x_of(time: float) -> float:
            return area.left() + (time - start) / (end - start) * area.width()

        painter.setPen(QColor(c.muted))
        for time, text in ticks(start, end, int(area.width() / 80)):
            painter.drawText(
                QRectF(x_of(time) - 40, area.bottom() + 4, 80, 16), Qt.AlignmentFlag.AlignCenter, f"{text} s"
            )

        groups = [[n] for n in names] if self.separate else [names]
        gap = 14
        height = (area.height() - gap * (len(groups) - 1)) / max(1, len(groups))
        for i, group in enumerate(groups):
            if group and height > 4:
                part = QRectF(area.left(), area.top() + i * (height + gap), area.width(), height)
                self._paint_group(painter, part, group, start, end, x_of)

    def _paint_group(
        self, painter: QPainter, area: QRectF, names: list[str], start: float, end: float, x_of
    ) -> None:
        c = theme.colors
        lines = {n: self._points(n, start, end, int(area.width())) for n in names}
        values = [v for points in lines.values() for _, v in points]
        low, high = (min(values), max(values)) if values else (0.0, 1.0)
        # also when all values are the same
        margin = (high - low) * 0.05 or max(1.0, abs(high) * 0.1)
        low, high = low - margin, high + margin

        def y_of(value: float) -> float:
            return area.bottom() - (value - low) / (high - low) * area.height()

        for value, text in ticks(low, high, max(1, int(area.height() / 32))):
            y = round(y_of(value)) + 0.5
            painter.setPen(QPen(QColor(c.divider), 1))
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            painter.setPen(QColor(c.muted))
            label = QRectF(0, y - 8, area.left() - 6, 16)
            painter.drawText(label, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, text)

        painter.save()
        painter.setClipRect(area.adjusted(0, -2, 0, 2))
        order = self.names()
        for name, points in lines.items():
            pen = QPen(QColor(theme.graph_colors[order.index(name)]), 2)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            polygon = QPolygonF([QPointF(x_of(t), y_of(v)) for t, v in points])
            painter.drawPoint(polygon[0]) if len(points) == 1 else painter.drawPolyline(polygon)
        painter.restore()

        time = self.hovered_time
        if time is not None:
            x = x_of(time)
            painter.setPen(QPen(alpha(c.muted, 0.8), 1))
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            painter.setPen(QPen(QColor(c.terminal), 2))
            for name in names:
                times = self._telemetry.series[name][0]
                value = self.value(name)
                if times[0] <= time and low <= value <= high:
                    painter.setBrush(QColor(theme.graph_colors[order.index(name)]))
                    painter.drawEllipse(QPointF(x, y_of(value)), 5, 5)
            painter.setBrush(Qt.BrushStyle.NoBrush)

    def _points(self, name: str, start: float, end: float, width: int) -> list[tuple[float, float]]:
        """What to draw of a line. If there is more than fits, the peaks remain."""
        times, values = self._telemetry.series[name]
        # one more on each side, so that the line continues to the edge
        first = max(0, bisect_left(times, start) - 1)
        last = min(len(times), bisect_right(times, end) + 1)
        step = (last - first) // max(1, width)
        if step < 3:
            return list(zip(times[first:last], values[first:last], strict=True))
        points = []
        # the same groups each time, or the line would flicker
        for i in range(first - first % step, last, step):
            chunk = values[i : i + step]
            points += [(times[i], min(chunk)), (times[i], max(chunk))]
        return points


class Graph(QWidget):
    save_wanted = Signal()
    # a section of it
    guide_wanted = Signal(str)

    def __init__(self, telemetry: Telemetry):
        super().__init__()
        self._telemetry = telemetry
        self._items: dict[str, LegendItem] = {}
        self.setObjectName("graph")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

        self.plot = Plot(telemetry)
        self.plot.hovered.connect(self._update_values)
        code = '<code>print("speed:", 250, "angle:", 90)</code>'
        self._empty = label(
            f"{tr('graph.empty')}<br>{code}<br>{guide_link('see-numbers-as-a-graph')}",
            "muted",
            rich=True,
        )
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty.linkActivated.connect(lambda link: self.guide_wanted.emit(link.removeprefix(GUIDE_LINK)))
        QVBoxLayout(self.plot).addWidget(self._empty)
        self._separate = IconButton("graph-separate", tr("graph.separate"), self._toggle_separate)
        self._save = IconButton("import", tr("graph.save"), self.save_wanted.emit)
        self._clear = IconButton("trash", tr("graph.clear"), telemetry.clear)

        side = QWidget()
        side.setFixedWidth(LEGEND_WIDTH)
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 4, 4, 0)
        column.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addStretch()
        for b in (self._separate, self._save, self._clear):
            row.addWidget(b)
        column.addLayout(row)
        content = QWidget()
        self._legend = QVBoxLayout(content)
        self._legend.setContentsMargins(0, 0, 0, 0)
        self._legend.setSpacing(0)
        column.addWidget(scrollable(content), 1)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.plot, 1)
        layout.addWidget(side)

        # numbers can come in faster than it is useful to paint them
        self._timer = QTimer(self, singleShot=True, interval=40)
        self._timer.timeout.connect(self.refresh)
        telemetry.changed.connect(self._schedule)
        theme.changed.connect(self.refresh)
        self.refresh()

    def showEvent(self, event) -> None:
        self.refresh()

    def _schedule(self) -> None:
        if self.isVisible() and not self._timer.isActive():
            self._timer.start()

    def refresh(self) -> None:
        names = self.plot.names()
        if names != list(self._items):
            clear_layout(self._legend)
            self._items = {n: LegendItem(n, i, self._update_hidden) for i, n in enumerate(names)}
            for name, item in self._items.items():
                item.setChecked(name not in self.plot.hidden)
                self._legend.addWidget(item)
            self._legend.addStretch()
        if not self._telemetry.rows:
            self.plot.reset()
        self._empty.setVisible(not self._telemetry.rows)
        self._separate.set_state(len(names) > 1)
        for b in (self._save, self._clear):
            b.set_state(bool(names))
        self._update_values()
        self.plot.update()

    def _update_values(self) -> None:
        for name, item in self._items.items():
            if name in self._telemetry.series:
                item.value = f"{self.plot.value(name):.6g}"
                item.update()

    def _update_hidden(self) -> None:
        self.plot.hidden = {n for n, item in self._items.items() if not item.isChecked()}
        self.plot.update()

    def _toggle_separate(self) -> None:
        self.plot.separate = not self.plot.separate
        self._separate.icon_name = "graph" if self.plot.separate else "graph-separate"
        text = tr("graph.together" if self.plot.separate else "graph.separate")
        self._separate.setToolTip(text)
        self._separate.setAccessibleName(text)
        self._separate.update()
        self.plot.update()
