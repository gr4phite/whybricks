"""Shows the robot on a WRO field, next to the clock of the match."""

import logging
import math
import random
from collections.abc import Callable
from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QFont,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QMenu, QSizePolicy, QVBoxLayout, QWidget

from whybricks import rules
from whybricks.camera import CalibrationError, Camera, Projection, load_camera
from whybricks.files import FileStorage
from whybricks.hub.runner import AsyncRunner, UiCaller
from whybricks.i18n import tr
from whybricks.route import Route, Stop
from whybricks.settings import read_bool
from whybricks.telemetry import Telemetry
from whybricks.track import ROBOT, TRAIL_STEP, Pose, Track
from whybricks.ui import sounds
from whybricks.ui.paint import paints
from whybricks.ui.route_panel import RoutePanel
from whybricks.ui.theme import ON_ORANGE, ORANGE, RED, alpha, icon, theme
from whybricks.ui.widgets import DropButton, IconButton, label, new_menu, scrollable
from whybricks.ui.wro_dialogs import (
    ChecklistDialog,
    MissionScoreDialog,
    RobotDialog,
    RunsDialog,
    SheetDialog,
    TennisScoreDialog,
)
from whybricks.wro import (
    BALL_LINES,
    BALL_PLACES,
    FIELD_HEIGHT,
    FIELD_WIDTH,
    MATCH_TIMES,
    MISSION_TIME,
    START_ZONES,
    Balls,
    ClockState,
    Game,
    MatchClock,
    Origin,
    Run,
    Sheet,
    SheetError,
    Unit,
    add_run,
    delete_run,
    draw_balls,
    from_field,
    load_runs,
    parse_sheet,
    to_field,
    turn_to,
)

logger = logging.getLogger(__name__)

MARGIN = 8
SNAP_DISTANCE = 40
# the buttons that float above this
FLOATING_HEIGHT = 46
INFO_HEIGHT = 76
BALL_ORANGE = "#ffa024"
BALL_PURPLE = "#8b3fc7"
TRAIL = "#d6246e"
CAMERA_BLUE = "#00a3e8"
FIELD = QRectF(0, 0, FIELD_WIDTH, FIELD_HEIGHT)


def paint_tennis(painter: QPainter) -> None:
    """The field of Double Tennis, with the sizes from the rules."""
    painter.fillRect(FIELD, QColor("#ffffff"))
    line = QColor("#231f20")
    # each half looks like the other one after half a turn
    for turned in (False, True):
        painter.save()
        if turned:
            painter.translate(FIELD_WIDTH, FIELD_HEIGHT)
            painter.rotate(180)
        painter.fillRect(QRectF(133, 0, 20, FIELD_HEIGHT), line)
        for y in BALL_LINES:
            on_ramp = y > FIELD_HEIGHT / 2
            painter.fillRect(QRectF(0, y - 10, 821 if on_ramp else 1181, 20), line)
        painter.fillRect(QRectF(821, 0, 60, FIELD_HEIGHT), line)
        for x, width, color in ((881, 150, "#75c855"), (1031, 100, "#3870c0"), (1131, 50, "#ee2723")):
            painter.fillRect(QRectF(x, 580, width, 563), QColor(color))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#e8a800"), 5))
        for y in BALL_LINES:
            for x in BALL_PLACES:
                painter.drawEllipse(QPointF(x, y), 25, 25)
        painter.setPen(QPen(QColor("#3ca338"), 6, Qt.PenStyle.DashLine))
        for zone in START_ZONES[:2]:
            painter.drawRect(QRectF(zone.x - 100, zone.y - 100, 200, 200))
        painter.restore()
    painter.fillRect(QRectF(400, 563, 1562, 17), QColor("#9aa3ad"))


def paint_columns(painter: QPainter, polygons: list[list[tuple[float, float]]], pixel: float) -> None:
    """What the camera sees on the field, with a number in each column."""
    for i, polygon in enumerate(polygons):
        if not polygon:
            continue
        shape = QPolygonF([QPointF(*p) for p in polygon])
        painter.setPen(QPen(QColor(CAMERA_BLUE), 2 * pixel))
        painter.setBrush(alpha(CAMERA_BLUE, 0.28 if i % 2 else 0.14))
        painter.drawPolygon(shape)


def load_mat(path: Path) -> QImage:
    """Reads a picture or the first page of a PDF."""
    if path.suffix.lower() != ".pdf":
        return QImage(str(path))
    from PySide6.QtPdf import QPdfDocument

    document = QPdfDocument()
    if document.load(str(path)) != QPdfDocument.Error.None_:
        return QImage()
    picture = document.render(0, QSize(FIELD_WIDTH, FIELD_HEIGHT))
    # pages can be transparent
    result = QImage(picture.size(), QImage.Format.Format_RGB32)
    result.fill(QColor("white"))
    painter = QPainter(result)
    painter.drawImage(0, 0, picture)
    painter.end()
    return result


class FieldMap(QWidget):
    """The field from above. Drag the robot to where it starts, or drag elsewhere to measure."""

    start_changed = Signal()
    hovered = Signal()
    route_changed = Signal()

    def __init__(self, track: Track):
        super().__init__()
        self._track = track
        self.game = Game.TENNIS
        self.mat = QImage()
        self.balls: Balls | None = None
        self.shows_robot = True
        # how the robot is placed
        self.start = START_ZONES[0]
        # what the program calls that direction. It can be turned and still count from the field.
        self.start_heading = 0.0
        self.robot_size = (200, 200)
        self.origin = Origin.START_RIGHT
        self._unit = Unit.MM
        self._camera: Camera | None = None
        self._projection: Projection | None = None
        # to look back at an earlier moment
        self.time: float | None = None
        self.mouse: QPointF | None = None
        self.measured: tuple[QPointF, QPointF] | None = None
        self._grabbed: QPointF | None = None
        # places to drive to, or nothing if it is not planned now
        self.route: Route | None = None
        self.selected = -1
        self._dragged_stop = -1
        self._background: QPixmap | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMinimumSize(200, 110)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        track.changed.connect(self.update)

    def sizeHint(self) -> QSize:
        return QSize(480, 240)

    def heightForWidth(self, width: int) -> int:
        return round((width - 2 * MARGIN) * FIELD_HEIGHT / FIELD_WIDTH) + 2 * MARGIN

    def set_background(self, mat: QImage) -> None:
        self.mat = mat
        self._background = None
        self.update()

    @property
    def camera(self) -> Camera | None:
        """Shows the part of the field that a camera sees."""
        return self._camera

    @camera.setter
    def camera(self, camera: Camera | None) -> None:
        try:
            self._projection = camera.projection() if camera else None
            self._camera = camera
        except CalibrationError:
            self._camera = self._projection = None
        self.update()

    # positions

    def _scale(self) -> float:
        width, height = self.width() - 2 * MARGIN, self.height() - 2 * MARGIN
        return max(0.01, min(width / FIELD_WIDTH, height / FIELD_HEIGHT))

    def _corner(self) -> QPointF:
        scale = self._scale()
        return QPointF(
            round((self.width() - FIELD_WIDTH * scale) / 2), round((self.height() - FIELD_HEIGHT * scale) / 2)
        )

    def to_widget(self, x: float, y: float) -> QPointF:
        return self._corner() + QPointF(x, y) * self._scale()

    def _from_widget(self, position: QPointF) -> QPointF:
        point = (position - self._corner()) / self._scale()
        return QPointF(min(max(point.x(), 0), FIELD_WIDTH), min(max(point.y(), 0), FIELD_HEIGHT))

    @property
    def frame(self) -> Pose:
        """Where the robot starts, with the direction that the program calls 0."""
        return Pose(self.start.x, self.start.y, self.start.heading - self.start_heading)

    def _place(self, name: str, pose: Pose) -> Pose:
        origin = self.origin
        if name == ROBOT and self._track.is_calculated:
            origin = Origin.START_RIGHT
        return to_field(self.in_mm(name, pose), self.frame, origin)

    def in_mm(self, name: str, pose: Pose) -> Pose:
        """Drive bases always count in mm, but programs can have another unit for positions."""
        size = 1 if name == ROBOT and self._track.is_calculated else self._unit.size
        return Pose(pose.x * size, pose.y * size, pose.heading)

    @property
    def unit(self) -> Unit:
        return self._unit

    @unit.setter
    def unit(self, unit: Unit) -> None:
        self._unit = unit
        self._track.step = TRAIL_STEP / unit.size
        self.update()

    def pose_of(self, name: str) -> Pose:
        """Where something is on the field now, or at the time to look back at."""
        path = self._track.paths.get(name)
        return self._place(name, path.at(self.time)) if path else self.start

    def set_start(self, start: Pose) -> None:
        self.start = start
        self.update()
        self.start_changed.emit()

    # mouse

    def _is_on_start(self, point: QPointF) -> bool:
        distance = math.hypot(point.x() - self.start.x, point.y() - self.start.y)
        return distance <= max(self.robot_size) / 2

    def wheelEvent(self, event) -> None:
        if not self._is_on_start(self._from_widget(event.position())):
            return
        fine = event.modifiers() & Qt.KeyboardModifier.ControlModifier
        steps = event.angleDelta().y() / 120
        self.turn(round(-steps * (1 if fine else 15)))

    # route

    def set_route(self, route: Route | None, selected: int = -1) -> None:
        self.route, self.selected = route, selected
        self.update()
        self.route_changed.emit()

    def _stop_at(self, position: QPointF) -> int:
        """The number of the stop at a place in this widget, or -1."""
        for i, stop in enumerate(self.route.stops if self.route else ()):
            if (self.to_widget(stop.x, stop.y) - position).manhattanLength() < 12:
                return i
        return -1

    def _press_route(self, event) -> bool:
        """Adds a stop, or takes one to move it. Returns if there was something to do."""
        if self.route is None:
            return False
        index = self._stop_at(event.position())
        point = self._from_widget(event.position())
        if index < 0:
            if self._is_on_start(point) and self.route.stops:
                return False
            # after the selected one, or at the end
            index = self.selected + 1 if self.selected >= 0 else len(self.route.stops)
            self.set_route(self.route.insert(index, Stop(round(point.x()), round(point.y()))), index)
        else:
            self.set_route(self.route, index)
        self._dragged_stop = index
        return True

    def make_stop_menu(self, index: int) -> QMenu:
        menu = new_menu(self)
        stop = self.route.stops[index]
        backwards = menu.addAction(tr("route.backwards"))
        backwards.setCheckable(True)
        backwards.setChecked(stop.backwards)
        backwards.triggered.connect(lambda on: self.set_route(self.route.change(index, backwards=on), index))
        remove = menu.addAction(icon("trash"), tr("route.removeStop"))
        remove.triggered.connect(lambda: self.set_route(self.route.remove(index)))
        return menu

    def keyPressEvent(self, event) -> None:
        if self.route and self.selected >= 0 and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.set_route(self.route.remove(self.selected), self.selected - 1)
        else:
            super().keyPressEvent(event)

    def _paint_route(self, painter: QPainter, font: QFont) -> None:
        """In pixels, so that the numbers can be read at any size."""
        places = [self.to_widget(self.start.x, self.start.y)]
        places += [self.to_widget(s.x, s.y) for s in self.route.stops]
        painter.setFont(font)
        for color, width in (("#ffffff", 5), (CAMERA_BLUE, 2.5)):
            for i, stop in enumerate(self.route.stops):
                pen = QPen(QColor(color), width)
                if stop.backwards and color != "#ffffff":
                    pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawLine(places[i], places[i + 1])
        headings = self.route.headings(self.frame, self.start_heading)
        for i, stop in enumerate(self.route.stops):
            place = places[i + 1]
            painter.setPen(QPen(QColor("#1c2127" if i == self.selected else "#ffffff"), 2))
            painter.setBrush(QColor(CAMERA_BLUE))
            painter.drawEllipse(place, 9, 9)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(
                QRectF(place.x() - 9, place.y() - 9, 18, 18), Qt.AlignmentFlag.AlignCenter, str(i + 1)
            )
            if stop.turn is not None:
                angle = math.radians(self.frame.heading + headings[i][1])
                end = place + QPointF(math.cos(angle), math.sin(angle)) * 24
                painter.setPen(QPen(QColor(CAMERA_BLUE), 3))
                painter.drawLine(place + (end - place) * 0.45, end)

    def turn(self, angle: float) -> None:
        self.set_start(Pose(self.start.x, self.start.y, turn_to(self.start.heading + angle)))

    def make_turn_menu(self) -> QMenu:
        menu = new_menu(self)
        for name, angle in (("left", -90), ("right", 90), ("around", 180)):
            action = menu.addAction(tr(f"field.turn.{name}"))
            action.triggered.connect(lambda _, angle=angle: self.turn(angle))
        return menu

    def contextMenuEvent(self, event) -> None:
        index = self._stop_at(QPointF(event.pos()))
        if index >= 0:
            self.set_route(self.route, index)
            self.make_stop_menu(index).exec(event.globalPos())
        elif self._is_on_start(self._from_widget(QPointF(event.pos()))):
            self.make_turn_menu().exec(event.globalPos())

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.setFocus()
        if self._press_route(event):
            return
        point = self._from_widget(event.position())
        self.measured = None
        if self._is_on_start(point):
            self._grabbed = point - QPointF(self.start.x, self.start.y)
        else:
            self.measured = (point, point)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        point = self._from_widget(event.position())
        self.mouse = point
        pressed = event.buttons() & Qt.MouseButton.LeftButton
        if pressed and self._dragged_stop >= 0:
            index = self._dragged_stop
            self.set_route(self.route.change(index, x=round(point.x()), y=round(point.y())), index)
        elif pressed and self._grabbed is not None:
            place = point - self._grabbed
            self.set_start(self._snap(round(place.x()), round(place.y())))
        elif pressed and self.measured:
            self.measured = (self.measured[0], point)
        else:
            shape = Qt.CursorShape.OpenHandCursor if self._is_on_start(point) else Qt.CursorShape.CrossCursor
            self.setCursor(shape)
        self.hovered.emit()
        self.update()

    def _snap(self, x: float, y: float) -> Pose:
        if self.game == Game.TENNIS:
            for zone in START_ZONES:
                if math.hypot(zone.x - x, zone.y - y) < SNAP_DISTANCE:
                    return Pose(zone.x, zone.y, self.start.heading)
        return Pose(min(max(x, 0), FIELD_WIDTH), min(max(y, 0), FIELD_HEIGHT), self.start.heading)

    def mouseReleaseEvent(self, event) -> None:
        self._grabbed = None
        self._dragged_stop = -1
        if self.measured and self.measured[0] == self.measured[1]:
            self.measured = None
        self.hovered.emit()
        self.update()

    def leaveEvent(self, event) -> None:
        self.mouse = None
        self.hovered.emit()

    # painting

    def _get_background(self) -> QPixmap:
        """Large mats take too long to shrink each time."""
        ratio = self.devicePixelRatioF()
        scale = self._scale() * ratio
        size = QSize(max(1, round(FIELD_WIDTH * scale)), max(1, round(FIELD_HEIGHT * scale)))
        if self._background is None or self._background.size() != size:
            self._background = QPixmap(size)
            self._background.fill(QColor("#ffffff"))
            painter = QPainter(self._background)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if self.game == Game.TENNIS:
                painter.scale(scale, scale)
                paint_tennis(painter)
            elif not self.mat.isNull():
                mode = Qt.TransformationMode.SmoothTransformation
                painter.drawImage(0, 0, self.mat.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio, mode))
            painter.end()
            self._background.setDevicePixelRatio(ratio)
        return self._background

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = theme.colors
        painter.fillRect(self.rect(), QColor(c.terminal))
        corner, scale = self._corner(), self._scale()
        painter.drawPixmap(corner, self._get_background())
        painter.setPen(QPen(QColor(c.divider), 1))
        painter.drawRect(QRectF(corner, FIELD.size() * scale))

        painter.save()
        painter.setClipRect(QRectF(corner, FIELD.size() * scale))
        painter.translate(corner)
        painter.scale(scale, scale)
        if self.balls and self.game == Game.TENNIS:
            painter.setPen(QPen(QColor(ON_ORANGE), 1.5 / scale))
            for balls, color in ((self.balls.orange, BALL_ORANGE), (self.balls.purple, BALL_PURPLE)):
                painter.setBrush(QColor(color))
                for x, y in balls:
                    # the real size is hard to see
                    painter.drawEllipse(QPointF(x, y), max(20, 5 / scale), max(20, 5 / scale))
        if self._camera:
            robot = self.pose_of(ROBOT)
            if robot.heading is None:
                robot = Pose(robot.x, robot.y, self.start.heading)
            paint_columns(painter, self._camera.columns(self._projection, robot), 1 / scale)
        paths = self._track.paths
        if ROBOT in paths:
            self._paint_trail(painter, 1 / scale)
            self._paint_robot(painter, self.start, 1 / scale, faint=True)
        for name in paths:
            if name != ROBOT:
                self._paint_thing(painter, self.pose_of(name), 1 / scale)
        if self.shows_robot:
            self._paint_robot(painter, self.pose_of(ROBOT), 1 / scale)
        if self.measured:
            for color, width in (("#ffffff", 5), ("#1c2127", 2)):
                painter.setPen(QPen(QColor(color), width / scale))
                painter.drawLine(*self.measured)
        painter.restore()

        if self.route:
            self._paint_route(painter, self.font())
        for name in paths:
            if name != ROBOT:
                pose = self.pose_of(name)
                place = self.to_widget(pose.x, pose.y) + QPointF(9, 5)
                path = QPainterPath()
                path.addText(place, self.font(), name)
                painter.strokePath(path, QPen(QColor("#ffffff"), 4))
                painter.fillPath(path, QColor("#1c2127"))

    def _paint_trail(self, painter: QPainter, pixel: float) -> None:
        path = self._track.paths[ROBOT]
        places = [self._place(ROBOT, p) for p in (*path.trail, path.poses[-1])]
        line = QPolygonF([QPointF(p.x, p.y) for p in places])
        for color, width in (("#ffffff", 5), (TRAIL, 2.5)):
            pen = QPen(QColor(color), width * pixel)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPolyline(line)

    def _paint_robot(self, painter: QPainter, pose: Pose, pixel: float, faint: bool = False) -> None:
        length, width = self.robot_size
        painter.save()
        painter.translate(pose.x, pose.y)
        painter.rotate(self.start.heading if pose.heading is None else pose.heading)
        pen = QPen(QColor(ON_ORANGE), 2 * pixel)
        if faint:
            pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(alpha(ORANGE, 0.15 if faint else 0.9))
        painter.drawRect(QRectF(-length / 2, -width / 2, length, width))
        # points to the front
        painter.setBrush(Qt.BrushStyle.NoBrush if faint else QColor(ON_ORANGE))
        a = min(length, width) / 4
        painter.drawPolygon(QPolygonF([QPointF(a * 1.3, 0), QPointF(-a * 0.7, -a), QPointF(-a * 0.7, a)]))
        painter.restore()

    def _paint_thing(self, painter: QPainter, pose: Pose, pixel: float) -> None:
        painter.setPen(QPen(QColor("#ffffff"), 2 * pixel))
        painter.setBrush(QColor(TRAIL))
        painter.drawEllipse(QPointF(pose.x, pose.y), 6 * pixel, 6 * pixel)
        if pose.heading is not None:
            a = math.radians(pose.heading)
            end = QPointF(pose.x + 100 * math.cos(a), pose.y + 100 * math.sin(a))
            painter.setPen(QPen(QColor(TRAIL), 2.5 * pixel))
            painter.drawLine(QPointF(pose.x, pose.y), end)


class Field(QWidget):
    """The field, the clock and everything else for WRO."""

    # the robot should stop, because the time is up
    stop_wanted = Signal()
    failed = Signal(str, Exception)
    rules_wanted = Signal(str)
    camera_wanted = Signal()
    # the name and the pseudo code of a route, to put it in the program
    route_wanted = Signal(str, object)
    copy_wanted = Signal(object)
    # the program can have routes to go on with
    routes_wanted = Signal()

    def __init__(
        self,
        telemetry: Telemetry,
        storage: FileStorage,
        settings: QSettings,
        runner: AsyncRunner,
        window: QWidget,
    ):
        super().__init__()
        self._window = window
        self._storage = storage
        self._settings = settings
        self._runner = runner
        self._ui = UiCaller(self)
        # what the program was called that is running, or ran last
        self.program = ""
        self._started_by_program = False
        self._saw_start = False
        self._order: list[tuple[str, list[str]]] = []
        self._loading: Path | str | None = None
        self._needs_mat = False
        self._mat_failed = False
        self.setObjectName("field")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)

        self.track = Track(self)
        telemetry.added.connect(self.track.add)
        telemetry.cleared.connect(self.track.clear)
        telemetry.start_seen.connect(self._start_seen)
        self.map = FieldMap(self.track)
        self.map.start_changed.connect(self._save_start)
        self.map.hovered.connect(self._update_readout)
        self.track.changed.connect(self._update_info)

        self.clock = MatchClock(self)
        self.clock.changed.connect(self._update_clock)
        self.clock.started.connect(lambda: self._play("start"))
        self.clock.marked.connect(lambda: self.game == Game.TENNIS and self._play("mark"))
        self.clock.expired.connect(self._expired)

        self._game_button = DropButton("flag", tr("field.game"), self._show_games)
        self._score_button = IconButton("tick-circle", tr("field.score"), self.enter_score)
        self._menu_button = IconButton("cog", tr("field.options"), self._show_menu)
        self._time = label("", wrap=False, rich=True)
        self._time.setObjectName("clock")
        self._state = label("", "muted")
        self._start_button = IconButton("play", "", self._toggle_clock)
        self._route_button = IconButton("route", tr("route.start"), self._toggle_route)
        self.route_panel = RoutePanel(self.map, storage, settings)
        self.route_panel.hide()
        self.route_panel.put_wanted.connect(self.route_wanted.emit)
        self.route_panel.copy_wanted.connect(self.copy_wanted.emit)
        self.route_panel.routes_wanted.connect(self.routes_wanted.emit)
        self.route_panel.close_wanted.connect(self._toggle_route)
        self.route_panel.resized.connect(self._fit_route)
        self._draw_button = IconButton("dice", "", self.draw)
        self._info = label("", "muted", rich=True)
        self._info.setContentsMargins(6, 0, 6, 0)
        self._info.linkActivated.connect(lambda _: self._retry())
        self._readout = label("", "muted")
        self._readout.setFixedHeight(20)
        self._readout.setContentsMargins(6, 0, 6, 0)

        top = QHBoxLayout()
        top.setSpacing(0)
        for widget in (self._game_button, self._score_button, self._menu_button):
            top.addWidget(widget)
        middle = QHBoxLayout()
        middle.setContentsMargins(6, 0, 0, 0)
        middle.setSpacing(0)
        middle.addWidget(self._time)
        middle.addSpacing(10)
        middle.addWidget(self._state, 1)
        middle.addWidget(self._route_button)
        middle.addWidget(self._draw_button)
        middle.addWidget(self._start_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        layout.addLayout(top)
        layout.addLayout(middle)
        layout.addWidget(self._readout)
        # long texts scroll, so that the field always has its place
        self._info_area = scrollable(self._info)
        layout.addWidget(self._info_area)
        layout.addWidget(self.map, 1)
        layout.addWidget(self.route_panel)
        layout.addSpacing(FLOATING_HEIGHT)
        self._bars = (top, middle)
        theme.changed.connect(self._update_clock)

        self.game = Game.TENNIS
        self.load()

    # settings. Each project is for one kind of robot.

    def _get(self, name: str, default: object) -> object:
        return self._settings.value(f"wro/{name}-{self._storage.key}", default)

    def _set(self, name: str, value: object) -> None:
        self._settings.setValue(f"wro/{name}-{self._storage.key}", value)

    def _get_numbers(self, name: str, default: tuple[float, ...]) -> tuple[float, ...]:
        try:
            values = tuple(float(v) for v in str(self._get(name, "")).split())
        except ValueError:
            return default
        is_right = len(values) == len(default) and all(abs(v) < 10_000 for v in values)
        return values if is_right else default

    def _is_on(self, name: str, default: bool) -> bool:
        return read_bool(self._settings, f"wro/{name}", default)

    def load(self) -> None:
        """Call this when another project was opened."""
        # new projects start with the last choice
        unit = self._get("unit", self._settings.value("wro/unit", ""))
        self.map.unit = Unit.CM if unit == Unit.CM.value else Unit.MM
        try:
            self.game = Game(self._get("game", Game.TENNIS.value))
            self.map.origin = Origin(self._get("origin", Origin.START_RIGHT.value))
        except ValueError:
            self.game, self.map.origin = Game.TENNIS, Origin.START_RIGHT
        self.load_camera()
        self._show_game()

    @property
    def camera_path(self) -> Path:
        return self._storage.own_path("camera.json")

    def load_camera(self) -> None:
        try:
            self.map.camera = load_camera(self.camera_path) if self._is_on("camera", True) else None
        except (OSError, ValueError, RecursionError) as e:
            self.map.camera = None
            self.failed.emit("camera.failed", e)

    def show_camera(self, on: bool) -> None:
        self._settings.setValue("wro/camera", on)
        self.load_camera()

    def set_game(self, game: Game) -> None:
        self.game = game
        self._set("game", game.value)
        self._show_game()

    def _show_game(self) -> None:
        game = self.game
        self._game_button.setText(tr(f"field.game.{game.value}"))
        self.map.game = game
        size = game.robot_size
        self.map.robot_size = self._get_numbers(f"robot-{game.value}", (size, size))
        first = START_ZONES[0] if game == Game.TENNIS else Pose(size / 2, FIELD_HEIGHT - size / 2, 0)
        start = self._get_numbers(f"start-{game.value}", (first.x, first.y, first.heading))
        self.map.start = Pose(*start)
        (self.map.start_heading,) = self._get_numbers(f"heading-{game.value}", (0.0,))
        self.map.balls = None
        self.map.measured = None
        self.route_panel.load()
        self.map.set_background(QImage())
        self._order = []
        self._needs_mat = game.has_official_mat or game == Game.OTHER
        self._mat_failed = False
        self._loading = None
        if self.isVisible():
            self._load_mat()
        self._draw_time()
        name = "field.draw.balls" if game == Game.TENNIS else "field.draw.missions"
        self._draw_button.setToolTip(tr(name))
        self._draw_button.setAccessibleName(tr(name))
        self._update_info()

    def _save_start(self) -> None:
        start = self.map.start
        self._set(f"start-{self.game.value}", f"{start.x:g} {start.y:g} {start.heading:g}")
        self._update_info()

    # mats

    def showEvent(self, event) -> None:
        self._load_mat()

    def _load_mat(self) -> None:
        """Mats take a moment to read, and longer to download. Only if somebody looks."""
        if not self._needs_mat:
            return
        self._needs_mat = False
        name = self.game.value
        if self.game.has_official_mat:
            self._loading = name
            read = lambda: load_mat(rules.find(rules.MATS[name]) or rules.download_mat(name))  # noqa: E731
        elif self.game == Game.OTHER:
            self._loading = path = Path(str(self._get("mat", "")))
            read = lambda: load_mat(path)  # noqa: E731
        else:
            return
        wanted = self._loading

        def done(future) -> None:
            self._ui(lambda: self._did_load(wanted, future))

        self._runner.in_thread(read).add_done_callback(done)

    def _did_load(self, wanted: Path | str, future) -> None:
        if wanted != self._loading:
            # something else was chosen in the meantime
            return
        self._loading = None
        error = future.exception()
        if not error and future.result().isNull():
            error = ValueError(str(wanted))
        if error:
            logger.warning("no game mat: %r", error)
            self._mat_failed = True
        else:
            self.map.set_background(future.result())
        self._update_info()

    def choose_mat(self) -> None:
        folder = self._settings.value("files/importFolder", str(Path.home()))
        file_types = "Pictures and PDF Files (*.png *.jpg *.jpeg *.webp *.pdf)"
        path, _ = QFileDialog.getOpenFileName(self, "", folder, file_types)
        if path:
            self._settings.setValue("files/importFolder", str(Path(path).parent))
            self._set("mat", path)
            self.set_game(Game.OTHER)

    # clock

    def _draw_time(self) -> None:
        self.clock.reset(MISSION_TIME if self.game.is_mission else self._draw_length())

    def _draw_length(self) -> int:
        return random.choice(MATCH_TIMES)

    def draw(self) -> None:
        """Draws what is left to chance before each match."""
        if self.game == Game.TENNIS:
            self.map.balls = draw_balls()
        else:
            sheet = self._get_sheet()
            if sheet is None or not sheet.groups:
                self.edit_sheet()
                sheet = self._get_sheet()
            self._order = sheet.shuffled if sheet else []
            if not self._order:
                return
        self._draw_time()
        self.map.update()
        self._update_info()

    def _toggle_clock(self) -> None:
        if self.clock.is_running:
            self.clock.stop()
        else:
            self._start_clock(by_program=False)

    def _start_clock(self, by_program: bool) -> None:
        if self.clock.state == ClockState.DONE:
            self._draw_time()
        self._started_by_program = by_program
        self.clock.start()

    def program_started(self) -> None:
        self._saw_start = False
        if self.isVisible() and self._is_on("follow", True) and not self.clock.is_running:
            self._start_clock(by_program=True)

    def _start_seen(self) -> None:
        """The program waited for something and starts only now."""
        if self.clock.is_running and self._started_by_program and not self._saw_start:
            self.clock.start()
        self._saw_start = True

    def program_ended(self) -> None:
        # a match goes on with the other robots
        if self._started_by_program and self.game.is_mission:
            self.clock.stop()

    def _expired(self) -> None:
        self._play("end")
        if self._is_on("stop", False):
            self.stop_wanted.emit()

    def _play(self, name: str) -> None:
        if self._is_on("sounds", True):
            sounds.play(name)

    def _update_clock(self) -> None:
        clock = self.clock
        is_late = clock.is_running and clock.length - clock.elapsed <= 10
        self._time.setText(f'<span style="color:{RED}">{clock.text}</span>' if is_late else clock.text)
        if clock.state == ClockState.READY:
            text = tr("field.clock.ready")
        elif clock.is_running:
            text = tr("field.clock.running", seconds=int(clock.elapsed))
        else:
            text = tr("field.clock.done", seconds=int(clock.elapsed))
        self._state.setText(text)
        # it would start over
        self._draw_button.setEnabled(not clock.is_running)
        self._game_button.setEnabled(not clock.is_running)
        icon_name, name = ("stop", "stop") if clock.is_running else ("play", "start")
        if self._start_button.icon_name != icon_name or not self._start_button.toolTip():
            self._start_button.icon_name = icon_name
            self._start_button.setToolTip(tr(f"field.clock.{name}"))
            self._start_button.setAccessibleName(tr(f"field.clock.{name}"))
            self._start_button.update()

    # what is under the mouse, or where the robot is

    def look_back(self, time: float | None) -> None:
        self.map.time = time
        self.map.update()
        self._update_info()

    @property
    def _is_lost(self) -> bool:
        """If the robot is far outside, so that nobody would see it."""
        if ROBOT not in self.track.paths:
            return False
        pose = self.map.pose_of(ROBOT)
        return not (-300 < pose.x < FIELD_WIDTH + 300 and -300 < pose.y < FIELD_HEIGHT + 300)

    def _fit_info(self) -> None:
        text = self._info.text()
        height = self._info.heightForWidth(max(100, self.width() - 8)) if text else 0
        self._info_area.setMaximumHeight(min(height, INFO_HEIGHT))
        # one line, if the window is really small
        self._info_area.setMinimumHeight(min(height, 20))
        self._info_area.setVisible(bool(text))
        self._fit_route()

    def _fit_route(self) -> None:
        """Nobody can plan on a tiny field, so the panel only gets what the field doesn't need."""
        panel = self.route_panel
        if panel.isHidden():
            return
        used = sum(bar.sizeHint().height() + 4 for bar in self._bars) + self._readout.height() + 16
        used += FLOATING_HEIGHT + (0 if self._info_area.isHidden() else self._info_area.maximumHeight() + 4)
        field = self.map.heightForWidth(self.width() - 8)
        free = self.height() - used - field
        # a bit smaller is fine, if that's enough to not have to scroll
        free = max(free, min(panel.compact_height, free + field // 5))
        panel.setMaximumHeight(max(panel.minimumSizeHint().height(), min(panel.sizeHint().height(), free)))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_info()

    def _retry(self) -> None:
        self._needs_mat, self._mat_failed = True, False
        self._load_mat()
        self._update_info()

    def _update_info(self) -> None:
        if self._loading:
            text = tr("field.mat.loading")
        elif self._mat_failed:
            key = "field.mat.offline" if self.game.has_official_mat else "field.mat.failed"
            text = f'{tr(key)} <a href="retry">{tr("tryAgain")}</a>'
        elif self._is_lost:
            text = tr("field.lost", unit=self.map.unit.value)
        elif self._order:
            text = "<br>".join(
                f"<b>{escape(name)}</b>: "
                + " · ".join(f"{i}. {escape(item)}" for i, item in enumerate(items, 1))
                for name, items in self._order
            )
        elif ROBOT in self.track.paths or self.map.route is not None:
            text = ""
        else:
            text = f'{tr("field.empty")}<br><code>print("x:", x, "y:", y, "heading:", heading)</code>'
        if text != self._info.text():
            self._info.setText(text)
            self._fit_info()
        self._update_readout()

    def _update_readout(self) -> None:
        field = self.map
        write = field.unit.write
        text = ""
        if field.measured:
            start, end = field.measured
            x, y = end.x() - start.x(), end.y() - start.y()
            angle = turn_to(math.degrees(math.atan2(y, x)) - field.frame.heading)
            text = tr(
                "field.measured",
                distance=write(math.hypot(x, y)),
                unit=field.unit.value,
                heading=round(angle),
            )
        elif field.mouse:
            x, y = from_field(field.mouse.x(), field.mouse.y(), field.frame, field.origin)
            text = tr("field.mouse", x=write(x), y=write(y), unit=field.unit.value)
        elif ROBOT in self.track.paths:
            pose = field.in_mm(ROBOT, self.track.paths[ROBOT].at(field.time))
            text = tr(
                "field.robot",
                x=write(pose.x),
                y=write(pose.y),
                unit=field.unit.value,
                heading=round(pose.heading or 0),
            )
        self._readout.setText(text)

    # route

    def _toggle_route(self) -> None:
        is_on = self.map.route is None
        self.route_panel.setVisible(is_on)
        self.map.set_route(self.route_panel.last if is_on else None)
        self._fit_route()
        name = "route.stop" if is_on else "route.start"
        self._route_button.setToolTip(tr(name))
        self._route_button.setAccessibleName(tr(name))
        self._route_button.color = ORANGE if is_on else None
        self._route_button.update()
        self._update_info()

    # menus

    def _show_games(self) -> None:
        self.make_game_menu().exec(self._game_button.mapToGlobal(self._game_button.rect().bottomLeft()))

    def make_game_menu(self) -> QMenu:
        menu = new_menu(self._window)
        group = QActionGroup(menu)
        for game in Game:
            action = menu.addAction(tr(f"field.game.{game.value}"))
            action.setCheckable(True)
            action.setChecked(game == self.game)
            group.addAction(action)
            choose = self.choose_mat if game == Game.OTHER else lambda game=game: self.set_game(game)
            action.triggered.connect(lambda _, choose=choose: choose())
        return menu

    def _show_menu(self) -> None:
        self.make_menu().exec(self._menu_button.mapToGlobal(self._menu_button.rect().bottomLeft()))

    def make_menu(self) -> QMenu:
        menu = new_menu(self._window)

        def add(key: str, on_click: Callable[[], None]) -> None:
            menu.addAction(tr(key)).triggered.connect(lambda: on_click())

        def add_switch(key: str, name: str, default: bool) -> QAction:
            action = menu.addAction(tr(key))
            action.setCheckable(True)
            action.setChecked(self._is_on(name, default))
            action.toggled.connect(lambda on: self._settings.setValue(f"wro/{name}", on))
            return action

        add_switch("field.follow", "follow", True)
        add_switch("field.stop", "stop", False)
        add_switch("field.sounds", "sounds", True)
        menu.addSeparator()
        add("field.robotSetup", self.set_up_robot)
        units = menu.addMenu(tr("field.unit"))
        unit_group = QActionGroup(units)
        for unit in Unit:
            action = units.addAction(tr(f"field.unit.{unit.value}"))
            action.setCheckable(True)
            action.setChecked(unit == self.map.unit)
            unit_group.addAction(action)
            action.triggered.connect(lambda _, unit=unit: self.set_unit(unit))
        origins = menu.addMenu(tr("field.origin"))
        group = QActionGroup(origins)
        for origin in Origin:
            action = origins.addAction(tr(f"field.origin.{origin.value}"))
            action.setCheckable(True)
            action.setChecked(origin == self.map.origin)
            group.addAction(action)
            action.triggered.connect(lambda _, origin=origin: self.set_origin(origin))
        action = menu.addAction(tr("route.compass"))
        action.setCheckable(True)
        action.setChecked(self.route_panel.last.is_compass)
        action.setToolTip(tr("route.compassHelp"))
        action.toggled.connect(self.route_panel.set_compass)
        menu.setToolTipsVisible(True)
        menu.addSeparator()
        add("camera.menu", self.camera_wanted.emit)
        action = menu.addAction(tr("camera.show"))
        action.setCheckable(True)
        action.setChecked(self._is_on("camera", True))
        action.setEnabled(self.camera_path.exists())
        action.toggled.connect(self.show_camera)
        menu.addSeparator()
        if self.game.is_mission:
            add("field.sheet", self.edit_sheet)
        add("field.runs", self.show_runs)
        add("field.checklist", lambda: ChecklistDialog(self._window, self.game).popup())
        add("field.rules", lambda: self.rules_wanted.emit(self.rules_name))
        return menu

    @property
    def rules_name(self) -> str:
        return self.game.value if self.game.value in rules.RULES else "mission"

    def set_unit(self, unit: Unit) -> None:
        self.map.unit = unit
        self._set("unit", unit.value)
        self._settings.setValue("wro/unit", unit.value)
        self._update_info()
        # the steps have lengths too
        self.map.route_changed.emit()

    def set_origin(self, origin: Origin) -> None:
        self.map.origin = origin
        self._set("origin", origin.value)
        self.map.update()

    def set_up_robot(self) -> None:
        result = RobotDialog(self._window, self.map.robot_size, self.map.start, self.map.start_heading).exec()
        if result:
            self.map.robot_size, start, self.map.start_heading = result
            self._set(f"robot-{self.game.value}", " ".join(f"{v:g}" for v in self.map.robot_size))
            self._set(f"heading-{self.game.value}", f"{self.map.start_heading:g}")
            self.map.set_start(start)

    # scores. These files are in the project, so that a team can share them with git.

    @property
    def _sheet_path(self) -> Path:
        return self._storage.own_path("missions.txt")

    @property
    def _runs_path(self) -> Path:
        return self._storage.own_path("runs.csv")

    def _read_sheet(self) -> str:
        try:
            return self._sheet_path.read_text("utf-8-sig")
        except FileNotFoundError:
            return ""

    def _get_sheet(self) -> Sheet | None:
        try:
            return parse_sheet(self._read_sheet())
        except SheetError:
            # the dialog to edit it shows what is wrong
            return None
        except (OSError, UnicodeDecodeError) as e:
            self.failed.emit("field.sheet.failed", e)
            return None

    def edit_sheet(self) -> None:
        try:
            text = SheetDialog(self._window, self._read_sheet()).exec()
            if text is not None:
                self._sheet_path.write_text(text, "utf-8")
        except (OSError, UnicodeDecodeError) as e:
            self.failed.emit("field.sheet.failed", e)

    def enter_score(self) -> None:
        seconds = int(self.clock.elapsed)
        if self.game == Game.TENNIS:
            result = TennisScoreDialog(self._window, seconds).exec()
        else:
            sheet = self._get_sheet()
            if sheet is None or not sheet.missions:
                self.edit_sheet()
                sheet = self._get_sheet()
            if sheet is None or not sheet.missions:
                return
            result = MissionScoreDialog(self._window, sheet, seconds).exec()
        if not result:
            return
        score, against, seconds, note = result
        now = f"{datetime.now():%Y-%m-%d %H:%M}"
        try:
            add_run(self._runs_path, Run(now, self.game.value, self.program, score, against, seconds, note))
        except OSError as e:
            self.failed.emit("field.runs.failed", e)
            return
        self.show_runs()

    def show_runs(self) -> None:
        try:
            runs = [r for r in load_runs(self._runs_path) if r.game == self.game.value]
        except (OSError, UnicodeDecodeError) as e:
            self.failed.emit("field.runs.failed", e)
            return
        dialog = RunsDialog(self._window, self.game, runs)
        dialog.delete_wanted.connect(self._delete_run)
        dialog.popup()

    def _delete_run(self, run: Run) -> None:
        try:
            delete_run(self._runs_path, run)
        except OSError as e:
            self.failed.emit("field.runs.failed", e)
        self.show_runs()
