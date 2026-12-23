"""Matches a picture of a camera with the field, to know what each pixel shows."""

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSettings, Qt, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from whybricks.camera import MIN_POINTS, CalibrationError, Camera, Projection, even_lines
from whybricks.i18n import tr
from whybricks.track import Track
from whybricks.ui.field import CAMERA_BLUE, FieldMap
from whybricks.ui.paint import paints
from whybricks.ui.theme import ON_ORANGE, ORANGE, alpha
from whybricks.ui.widgets import Dialog, IconButton, Switch, button, label
from whybricks.ui.wro_dialogs import Counter
from whybricks.wro import BALL_LINES, BALL_PLACES, FIELD_HEIGHT, FIELD_WIDTH, Game, Origin, from_field

MAX_COLUMNS = 32
# larger pictures are only slower
MAX_WIDTH = 1920
GRAB = 10
SNAP = 30


def paint_marker(painter: QPainter, place: QPointF, text: str, selected: bool) -> None:
    """A cross at the exact place, with the number next to it."""
    for color, width in (("#ffffff", 4), ("#1c2127", 1.5)):
        painter.setPen(QPen(QColor(color), width))
        painter.drawLine(place + QPointF(-8, 0), place + QPointF(8, 0))
        painter.drawLine(place + QPointF(0, -8), place + QPointF(0, 8))
    area = QRectF(place.x() + 5, place.y() - 21, 16, 16)
    painter.setPen(QPen(QColor("#ffffff" if selected else ON_ORANGE), 2 if selected else 1))
    painter.setBrush(QColor(ORANGE))
    painter.drawRect(area)
    painter.setPen(QColor(ON_ORANGE))
    painter.drawText(area, Qt.AlignmentFlag.AlignCenter, text)


def tennis_crossings() -> list[QPointF]:
    """Places on the field of Double Tennis that are easy to recognize."""
    half = [QPointF(x, y) for y in BALL_LINES for x in (143, *BALL_PLACES)]
    return half + [QPointF(FIELD_WIDTH - p.x(), FIELD_HEIGHT - p.y()) for p in half]


class PictureView(QWidget):
    """The picture. Click to add a point, or drag points and lines."""

    pressed = Signal(QPointF)
    moved = Signal(int, QPointF)
    line_moved = Signal(int, float)
    removed = Signal(int)
    chosen = Signal(int)
    hovered = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.image = QImage()
        self.points: list[QPointF | None] = []
        self.selected = -1
        self.lines: list[float] = []
        self.mark: QPointF | None = None
        self._dragged: tuple[str, int] | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMinimumSize(300, 230)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName(tr("camera.picture"))

    def _area(self) -> QRectF:
        size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF(
            (self.width() - size.width()) / 2,
            (self.height() - size.height()) / 2,
            size.width(),
            size.height(),
        )

    def _to_widget(self, point: QPointF) -> QPointF:
        area = self._area()
        return area.topLeft() + point * (area.width() / max(1, self.image.width()))

    def _from_widget(self, position: QPointF) -> QPointF:
        area = self._area()
        point = (position - area.topLeft()) * (self.image.width() / max(1, area.width()))
        x, y = min(max(point.x(), 0), self.image.width()), min(max(point.y(), 0), self.image.height())
        return QPointF(round(x, 1), round(y, 1))

    def _find(self, position: QPointF) -> tuple[str, int] | None:
        for i, point in enumerate(self.points):
            if point is not None and (self._to_widget(point) - position).manhattanLength() < GRAB:
                return "point", i
        for i, x in enumerate(self.lines):
            if abs(self._to_widget(QPointF(x, 0)).x() - position.x()) < GRAB / 2:
                return "line", i
        return None

    def mousePressEvent(self, event) -> None:
        if self.image.isNull():
            return
        found = self._find(event.position())
        if event.button() == Qt.MouseButton.RightButton:
            if found and found[0] == "point":
                self.removed.emit(found[1])
        elif found:
            self._dragged = found
            if found[0] == "point":
                self.chosen.emit(found[1])
        elif self._area().contains(event.position()):
            self.pressed.emit(self._from_widget(event.position()))

    def mouseMoveEvent(self, event) -> None:
        if self.image.isNull():
            return
        point = self._from_widget(event.position())
        if self._dragged:
            kind, index = self._dragged
            if kind == "point":
                self.moved.emit(index, point)
            else:
                self.line_moved.emit(index, point.x())
        else:
            kind = (self._find(event.position()) or ("",))[0]
            shape = {"point": Qt.CursorShape.OpenHandCursor, "line": Qt.CursorShape.SplitHCursor}
            self.setCursor(shape.get(kind, Qt.CursorShape.CrossCursor))
        self.hovered.emit(point if self._area().contains(event.position()) else None)

    def mouseReleaseEvent(self, event) -> None:
        self._dragged = None

    def leaveEvent(self, event) -> None:
        self.hovered.emit(None)

    def keyPressEvent(self, event) -> None:
        moves = {
            Qt.Key.Key_Left: QPointF(-1, 0),
            Qt.Key.Key_Right: QPointF(1, 0),
            Qt.Key.Key_Up: QPointF(0, -1),
            Qt.Key.Key_Down: QPointF(0, 1),
        }
        point = self.points[self.selected] if 0 <= self.selected < len(self.points) else None
        if event.key() in moves and point is not None:
            self.moved.emit(self.selected, point + moves[event.key()])
        elif event.key() == Qt.Key.Key_Delete and point is not None:
            self.removed.emit(self.selected)
        else:
            super().keyPressEvent(event)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor("#111418"))
        if self.image.isNull():
            painter.setPen(QColor("#abb3bf"))
            flags = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
            painter.drawText(self.rect().adjusted(20, 20, -20, -20), flags, tr("camera.noPicture"))
            return
        area = self._area()
        painter.drawImage(area, self.image)
        font = self.font()
        font.setPixelSize(12)
        painter.setFont(font)
        edges = [area.left(), *(self._to_widget(QPointF(x, 0)).x() for x in self.lines), area.right()]
        if self.lines:
            for x in edges[1:-1]:
                for color, width in ((alpha("#000000", 0.5), 4), (QColor(CAMERA_BLUE), 2)):
                    painter.setPen(QPen(color, width))
                    painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            for i, (left, right) in enumerate(zip(edges, edges[1:])):
                place = QRectF((left + right) / 2 - 10, area.bottom() - 20, 20, 16)
                painter.fillRect(place, alpha("#000000", 0.6))
                painter.setPen(QColor("#ffffff"))
                painter.drawText(place, Qt.AlignmentFlag.AlignCenter, str(i))
        for i, point in enumerate(self.points):
            if point is not None:
                paint_marker(painter, self._to_widget(point), str(i + 1), i == self.selected)
        if self.mark is not None:
            painter.setPen(QPen(QColor("#ffffff"), 2))
            painter.setBrush(QColor(CAMERA_BLUE))
            painter.drawEllipse(self._to_widget(self.mark), 5, 5)


class PointMap(FieldMap):
    """The field in the dialog. Points come first, then the robot."""

    pressed = Signal(QPointF)
    moved = Signal(int, QPointF)
    removed = Signal(int)
    chosen = Signal(int)

    def __init__(self, original: FieldMap):
        super().__init__(Track())
        self.game = original.game
        self.mat = original.mat
        self.start = original.start
        self.start_heading = original.start_heading
        self.robot = original.robot
        self.has_knobs = False
        self.origin = original.origin
        self.unit = original.unit
        self.points: list[QPointF | None] = []
        self.selected = -1
        self.mark: QPointF | None = None
        self.shows_robot = True
        self._dragged: int | None = None

    def _find_point(self, position: QPointF) -> int | None:
        for i, point in enumerate(self.points):
            if point and (self.to_widget(point.x(), point.y()) - position).manhattanLength() < GRAB:
                return i
        return None

    def _snap_point(self, point: QPointF) -> QPointF:
        if self.game == Game.TENNIS:
            for place in tennis_crossings():
                if (place - point).manhattanLength() < SNAP:
                    return place
        return QPointF(round(point.x()), round(point.y()))

    def _is_on_start(self, point: QPointF) -> bool:
        return self.shows_robot and super()._is_on_start(point)

    def mousePressEvent(self, event) -> None:
        index = self._find_point(event.position())
        if event.button() == Qt.MouseButton.RightButton:
            if index is not None:
                self.removed.emit(index)
        elif index is not None:
            self._dragged = index
            self.chosen.emit(index)
        elif self._is_on_start(self._from_widget(event.position())):
            super().mousePressEvent(event)
        else:
            self.pressed.emit(self._snap_point(self._from_widget(event.position())))

    def mouseMoveEvent(self, event) -> None:
        if self._dragged is not None:
            self.moved.emit(self._dragged, self._snap_point(self._from_widget(event.position())))
        super().mouseMoveEvent(event)

    def contextMenuEvent(self, event) -> None:
        if self._find_point(QPointF(event.pos())) is None:
            super().contextMenuEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._dragged = None
        super().mouseReleaseEvent(event)

    @paints
    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = self.font()
        font.setPixelSize(12)
        painter.setFont(font)
        for i, point in enumerate(self.points):
            if point is not None:
                paint_marker(painter, self.to_widget(point.x(), point.y()), str(i + 1), i == self.selected)
        if self.mark is not None:
            painter.setPen(QPen(QColor("#ffffff"), 2))
            painter.setBrush(QColor(CAMERA_BLUE))
            painter.drawEllipse(self.to_widget(self.mark.x(), self.mark.y()), 5, 5)


class CameraDialog(Dialog):
    """Returns the camera, its picture and if the code should go in the program."""

    def __init__(
        self,
        window: QWidget,
        settings: QSettings,
        field: FieldMap,
        camera: Camera | None,
        picture: QImage,
        live_picture: Callable[[], QImage | None],
        has_program: bool,
    ):
        super().__init__(window, tr("camera.title"), "camera", max(600, min(1100, window.width() - 40)))
        self._settings = settings
        self._saved: Camera | None = None
        self._projection: Projection | None = None
        # a point in the picture and the same one on the field. One of them can be missing.
        self._pairs: list[tuple[QPointF | None, QPointF | None]] = []

        self._picture = PictureView()
        self._map = PointMap(field)
        self._map.camera = None
        self._on_robot = Switch(tr("camera.onRobot"))
        self._on_robot.setChecked(camera.on_robot if camera else True)
        self._columns = Counter(tr("camera.columns"), MAX_COLUMNS, len(camera.lines) + 1 if camera else 8)
        self._columns.field.setMinimum(1)
        self._reset = IconButton("trash", tr("camera.clear"), self._clear)

        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(button(tr("camera.open"), self._open))
        top.addWidget(button(tr("camera.paste"), self._paste))
        live = button(tr("camera.live"), lambda: self.set_picture(live_picture() or QImage()))
        has_live_picture = live_picture() is not None
        live.setEnabled(has_live_picture)
        live.setToolTip("" if has_live_picture else tr("camera.liveHelp"))
        top.addWidget(live)
        top.addStretch()
        top.addWidget(self._on_robot)
        top.addSpacing(10)
        top.addWidget(label(tr("camera.columns"), wrap=False))
        top.addWidget(self._columns)
        top.addWidget(self._reset)
        self.body.addLayout(top)
        views = QHBoxLayout()
        views.setSpacing(8)
        views.addWidget(self._picture, 1)
        views.addWidget(self._map, 1)
        holder = QWidget()
        holder.setLayout(views)
        views.setContentsMargins(0, 0, 0, 0)
        holder.setFixedHeight(max(230, min(420, window.height() - 300)))
        self.body.addWidget(holder)
        self._message = label("")
        self._readout = label(" ", "muted")
        column = QVBoxLayout()
        column.setSpacing(2)
        column.addWidget(self._message)
        column.addWidget(self._readout)
        self.body.addLayout(column)
        self._save = button(tr("camera.save"), lambda: self._finish(False))
        self._put = button(tr("creation.put"), lambda: self._finish(True), "primary")
        self._put.setVisible(has_program)
        self.add_buttons(self._save, self._put)

        for view, side in ((self._picture, 0), (self._map, 1)):
            view.pressed.connect(lambda point, side=side: self._add(side, point))
            view.moved.connect(lambda index, point, side=side: self._move(side, index, point))
            view.removed.connect(self._remove)
            view.chosen.connect(self._choose)
        self._picture.line_moved.connect(self._move_line)
        self._picture.hovered.connect(self._hover_picture)
        self._map.hovered.connect(self._hover_map)
        self._map.start_changed.connect(self._update)
        self._on_robot.toggled.connect(self._update)
        self._columns.changed.connect(self._columns_changed)
        QShortcut(QKeySequence.StandardKey.Paste, self, self._paste)

        # the picture can be from somewhere else by now
        if camera and (picture.width(), picture.height()) == (camera.width, camera.height):
            self._picture.image = picture
            self._map.start = camera.robot if camera.on_robot else self._map.start
            self._pairs = [(QPointF(*p), QPointF(*f)) for p, f in zip(camera.pixels, camera.places)]
            self._picture.lines = list(camera.lines)
        self._update()
        self._saved = self.camera

    @property
    def has_changes(self) -> bool:
        return bool(self._pairs) and self.camera != self._saved

    # picture

    def set_picture(self, picture: QImage) -> None:
        if picture.isNull():
            self._readout.setText(tr("camera.notAPicture"))
            return
        if picture.width() > MAX_WIDTH:
            picture = picture.scaledToWidth(MAX_WIDTH, Qt.TransformationMode.SmoothTransformation)
        old = self._picture.image.size()
        self._picture.image = picture
        # the same camera can take a new picture
        if old != picture.size():
            self._pairs = [(None, place) for _, place in self._pairs if place]
            self._picture.lines = list(even_lines(picture.width(), self._columns.value))
        self._update()

    def _open(self) -> None:
        folder = self._settings.value("files/importFolder", str(Path.home()))
        file_types = "Pictures (*.png *.jpg *.jpeg *.webp *.bmp)"
        path, _ = QFileDialog.getOpenFileName(self, "", folder, file_types)
        if path:
            self._settings.setValue("files/importFolder", str(Path(path).parent))
            self.set_picture(QImage(path))

    def _paste(self) -> None:
        self.set_picture(QApplication.clipboard().image())

    # points

    def _add(self, side: int, point: QPointF) -> None:
        """Completes a point that is only on the other side, or starts a new one."""
        if self._picture.image.isNull():
            return
        for i, pair in enumerate(self._pairs):
            if pair[side] is None:
                self._move(side, i, point)
                self._choose(i)
                return
        # only one can be incomplete, so clicking again moves it
        for i, pair in enumerate(self._pairs):
            if pair[1 - side] is None:
                self._move(side, i, point)
                return
        self._pairs.append((point, None) if side == 0 else (None, point))
        self._choose(len(self._pairs) - 1)

    def _move(self, side: int, index: int, point: QPointF) -> None:
        pair = list(self._pairs[index])
        pair[side] = point
        self._pairs[index] = tuple(pair)
        self._update()

    def _remove(self, index: int) -> None:
        del self._pairs[index]
        self._choose(-1)

    def _choose(self, index: int) -> None:
        self._picture.selected = self._map.selected = index
        self._update()

    def _clear(self) -> None:
        self._pairs = []
        self._choose(-1)

    # columns

    def _columns_changed(self) -> None:
        self._picture.lines = list(even_lines(self._picture.image.width(), self._columns.value))
        self._update()

    def _move_line(self, index: int, x: float) -> None:
        lines = self._picture.lines
        low = lines[index - 1] + 1 if index else 1
        high = lines[index + 1] - 1 if index + 1 < len(lines) else self._picture.image.width() - 1
        lines[index] = round(min(max(x, low), high), 1)
        self._update()

    # result

    @property
    def camera(self) -> Camera:
        complete = [(p, f) for p, f in self._pairs if p is not None and f is not None]
        size = self._picture.image.size()
        return Camera(
            size.width(),
            size.height(),
            tuple((p.x(), p.y()) for p, _ in complete),
            tuple((f.x(), f.y()) for _, f in complete),
            tuple(self._picture.lines),
            self._on_robot.isChecked(),
            self._map.start if self._on_robot.isChecked() else self._map.frame,
        )

    def _update(self) -> None:
        self._picture.points = [p for p, _ in self._pairs]
        self._map.points = [f for _, f in self._pairs]
        self._map.shows_robot = self._on_robot.isChecked()
        camera = self.camera
        self._projection = None
        count = len(camera.pixels)
        if self._picture.image.isNull():
            text = tr("camera.step.picture")
        elif any(p is None for p, _ in self._pairs):
            index = next(i for i, (p, _) in enumerate(self._pairs) if p is None)
            text = tr("camera.step.inPicture", number=index + 1)
        elif any(f is None for _, f in self._pairs):
            index = next(i for i, (_, f) in enumerate(self._pairs) if f is None)
            text = tr("camera.step.onField", number=index + 1)
        elif count < MIN_POINTS:
            text = tr("camera.step.robot" if self._map.shows_robot and not count else "camera.step.point")
            text += " " + tr("camera.step.count", count=count, needed=MIN_POINTS)
        else:
            text = ""
        if count >= MIN_POINTS:
            try:
                self._projection = camera.projection()
                error = camera.average_error()
                if not text:
                    text = tr("camera.done") if count == MIN_POINTS else tr("camera.error", mm=f"{error:.1f}")
            except (CalibrationError, TypeError, ZeroDivisionError):
                self._projection = None
                text = tr("camera.badPoints")
        self._message.setText(text)
        self._map.camera = camera if self._projection else None
        for b in (self._save, self._put):
            b.setEnabled(self._projection is not None)
        self._reset.setEnabled(bool(self._pairs))
        self._picture.update()
        self._map.update()

    def _finish(self, wants_code: bool) -> None:
        self.accept((self.camera, self._picture.image, wants_code))

    # the same place on the other side

    def _hover_picture(self, point: QPointF | None) -> None:
        self._map.mark = None
        text = " "
        if point is not None and self._projection:
            camera = self.camera
            place = self._projection.apply(point.x(), point.y())
            column = sum(x <= point.x() for x in camera.lines)
            if place:
                x, y = camera.to_field(place, camera.robot)
                self._map.mark = QPointF(x, y)
                unit = self._map.unit
                key = "camera.readoutRobot" if camera.on_robot else "camera.readout"
                values = {
                    "x": unit.write(place[0]),
                    "y": unit.write(place[1]),
                    "unit": unit.value,
                    "column": column,
                }
                text = tr(key, u=round(point.x()), v=round(point.y()), **values)
            else:
                text = tr("camera.horizon")
        self._readout.setText(text)
        self._map.update()

    def _hover_map(self) -> None:
        self._picture.mark = None
        if self._map.mouse is not None and self._projection:
            place = self._map.mouse.x(), self._map.mouse.y()
            camera = self.camera
            if camera.on_robot:
                place = from_field(*place, camera.robot, Origin.START_RIGHT)
            pixel = self._projection.apply_inverse(*place)
            if pixel and 0 <= pixel[0] <= camera.width and 0 <= pixel[1] <= camera.height:
                self._picture.mark = QPointF(*pixel)
        self._picture.update()
