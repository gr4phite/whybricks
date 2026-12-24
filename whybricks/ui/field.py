"""Shows the robot on a WRO field, next to the clock of the match."""

import logging
import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF, QSettings, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QImage,
    QKeySequence,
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
from whybricks.robot import (
    MAX_ROBOTS,
    Robot,
    find_hits,
    keep_at_walls,
    load_robots,
    make_new,
    save_robots,
    with_robot,
)
from whybricks.route import Move, Route, Stop
from whybricks.settings import read_bool
from whybricks.telemetry import Telemetry
from whybricks.track import ROBOT, TRAIL_STEP, Pose, Track
from whybricks.ui import sounds
from whybricks.ui.paint import paints
from whybricks.ui.route_panel import DIALOG_MARGIN, RouteDialog, RoutePanel
from whybricks.ui.theme import ON_ORANGE, ORANGE, RED, alpha, icon, theme
from whybricks.ui.widgets import GUIDE_LINK, DropButton, IconButton, guide_link, label, new_menu, scrollable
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
    BARRIER,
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
# the robot stops this far from a wall by itself
SNAP_TO_WALL = 15
# the buttons that float above this, with some space
FLOATING_HEIGHT = 54
INFO_HEIGHT = 104
BALL_ORANGE = "#ffa024"
BALL_PURPLE = "#8b3fc7"
TRAIL = "#d6246e"
CAMERA_BLUE = "#00a3e8"
COMPASS_PURPLE = "#8a4fd0"
WHITE, INK = "#ffffff", "#1c2127"
FIELD = QRectF(0, 0, FIELD_WIDTH, FIELD_HEIGHT)

# in pixels: how close the mouse has to be, and how far it moves before it is a drag
STOP_SIZE = 9
KNOB_SIZE = 6
GRAB = 12
LINE_GRAB = 7
DRAG_DISTANCE = 4
# stops line up with these directions, in degrees
STRAIGHT = 45
# how far a knob turns at once
KNOB_STEP = 15
MAX_UNDO = 200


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
    left, top, right, bottom = BARRIER
    painter.fillRect(QRectF(left, top, right - left, bottom - top), QColor("#9aa3ad"))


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


def paint_robot(
    painter: QPainter, robot: Robot, pose: Pose, pixel: float, faint: bool = False, color: str = ORANGE
) -> None:
    painter.save()
    painter.translate(pose.x, pose.y)
    painter.rotate(pose.heading or 0)
    pen = QPen(QColor(ON_ORANGE), 2 * pixel)
    if faint:
        pen.setStyle(Qt.PenStyle.DashLine)
    painter.setPen(pen)
    painter.setBrush(alpha(color, 0.15 if faint else 0.9))
    painter.drawRect(QRectF(robot.front - robot.length, -robot.left, robot.length, robot.width))
    # points to the front, around the turning point
    painter.setBrush(Qt.BrushStyle.NoBrush if faint else QColor(ON_ORANGE))
    a = min(robot.length, robot.width) / 4
    painter.drawPolygon(QPolygonF([QPointF(a * 1.3, 0), QPointF(-a * 0.7, -a), QPointF(-a * 0.7, a)]))
    painter.restore()


@dataclass
class Drag:
    """What the mouse holds: a "stop", its "knob", the "start" or the "start knob"."""

    kind: str
    begin: QPointF
    index: int = -1
    # from the mouse to the middle of it, on the field
    offset: QPointF | None = None
    is_right: bool = False
    has_moved: bool = False
    # if the route before it can already be restored
    is_remembered: bool = False


class FieldMap(QWidget):
    """The field from above. Drag the robot to where it starts, or drag elsewhere to measure."""

    start_changed = Signal()
    hovered = Signal()
    route_changed = Signal()
    setup_wanted = Signal()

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
        self.robot = Robot.simple("", 200, 200)
        self.has_knobs = True
        self.margin = MARGIN
        self.origin = Origin.START_RIGHT
        self._unit = Unit.MM
        self._camera: Camera | None = None
        self._projection: Projection | None = None
        # to look back at an earlier moment
        self.time: float | None = None
        self.mouse: QPointF | None = None
        self.measured: tuple[QPointF, QPointF] | None = None
        self._drag: Drag | None = None
        # places to drive to, or nothing if it is not planned now
        self.route: Route | None = None
        self.selected = -1
        # what new stops get. The right mouse button makes the other kind.
        self.is_compass = False
        self._undo: list[Route] = []
        self._plan_key: object = None
        self._plan: tuple[list[Move], set[int]] = ([], set())
        self._redo: list[Route] = []
        self._background: QPixmap | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMinimumSize(200, 110)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        track.changed.connect(self.update)

    def sizeHint(self) -> QSize:
        return QSize(480, 240)

    def heightForWidth(self, width: int) -> int:
        return round((width - 2 * self.margin) * FIELD_HEIGHT / FIELD_WIDTH) + 2 * self.margin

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
        width, height = self.width() - 2 * self.margin, self.height() - 2 * self.margin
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

    def name_of(self, setting: str) -> str:
        """Each robot has its own on each field."""
        name = f"{setting}-{self.game.value}"
        return f"{name}-{self.robot.id}" if self.robot.id else name

    def set_start(self, start: Pose) -> None:
        self.start = start
        self.update()
        self.start_changed.emit()

    # mouse

    def _is_on_start(self, point: QPointF) -> bool:
        return self.robot.covers(self.start, point.x(), point.y())

    def wheelEvent(self, event) -> None:
        if not self._is_on_start(self._from_widget(event.position())):
            return
        fine = event.modifiers() & Qt.KeyboardModifier.ControlModifier
        steps = event.angleDelta().y() / 120
        self.turn(round(-steps * (1 if fine else KNOB_STEP)))

    def turn(self, angle: float) -> None:
        self.set_start(Pose(self.start.x, self.start.y, turn_to(self.start.heading + angle)))

    def make_turn_menu(self) -> QMenu:
        menu = new_menu(self)
        for name, angle in (("left", -90), ("right", 90), ("around", 180)):
            action = menu.addAction(tr(f"field.turn.{name}"))
            action.triggered.connect(lambda _, angle=angle: self.turn(angle))
        if self.has_knobs:
            menu.addSeparator()
            menu.addAction(tr("field.robotSetup")).triggered.connect(self.setup_wanted.emit)
        return menu

    # route

    @property
    def moves(self) -> list[Move]:
        return self.plan[0]

    @property
    def plan(self) -> tuple[list[Move], set[int]]:
        """The motions, and the numbers of those without enough space."""
        key = (self.route, self.start, self.start_heading, self.robot, self.game)
        if key != self._plan_key:
            moves = self.route.moves(self.frame, self.start_heading) if self.route else []
            self._plan_key, self._plan = key, (moves, find_hits(self.robot, moves, self.game))
        return self._plan

    @property
    def selected_stop(self) -> Stop | None:
        stops = self.route.stops if self.route else ()
        return stops[self.selected] if 0 <= self.selected < len(stops) else None

    def set_route(self, route: Route | None, selected: int = -1, remember: bool = True) -> None:
        if remember and route is not None and self.route is not None and route != self.route:
            self._undo.append(self.route)
            del self._undo[:-MAX_UNDO]
            self._redo.clear()
        self.route, self.selected = route, selected
        if self._drag and self._drag.index >= (len(route.stops) if route else 0):
            # what the mouse held is gone
            self._drag = None
        self.update()
        self.route_changed.emit()

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    def undo(self) -> None:
        self._go_back(self._undo, self._redo)

    def redo(self) -> None:
        self._go_back(self._redo, self._undo)

    def _go_back(self, old: list[Route], new: list[Route]) -> None:
        if old and self.route is not None and self._drag is None:
            new.append(self.route)
            route = old.pop()
            self.set_route(route, min(self.selected, len(route.stops) - 1), remember=False)

    def forget_changes(self) -> None:
        self._drag = None
        self._undo.clear()
        self._redo.clear()

    def remove_selected(self) -> None:
        if self.selected_stop and self._drag is None:
            self.set_route(self.route.remove(self.selected), self.selected - 1)

    def set_stop_compass(self, index: int, on: bool) -> None:
        if self.route is not None:
            self.set_route(self.route.with_compass(on, self.frame, self.start_heading, index), index)

    def press_route_key(self, event) -> bool:
        """Returns if the key did something."""
        if self.route is None:
            return False
        keys = Qt.Key
        steps = {keys.Key_Left: (-1, 0), keys.Key_Right: (1, 0), keys.Key_Up: (0, -1), keys.Key_Down: (0, 1)}
        if event.matches(QKeySequence.StandardKey.Undo):
            self.undo()
        elif event.matches(QKeySequence.StandardKey.Redo):
            self.redo()
        elif event.key() in (keys.Key_Delete, keys.Key_Backspace):
            self.remove_selected()
        elif event.key() in steps and (stop := self.selected_stop) and self._drag is None:
            size = 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            x, y = (v * size for v in steps[event.key()])
            place = self._from_field(stop.x + x, stop.y + y)
            self.set_route(self.route.change(self.selected, x=place.x(), y=place.y()), self.selected)
        else:
            return False
        return True

    def keyPressEvent(self, event) -> None:
        if not self.press_route_key(event):
            super().keyPressEvent(event)

    @staticmethod
    def _from_field(x: float, y: float) -> QPointF:
        """The closest place that is on the field."""
        return QPointF(min(max(x, 0), FIELD_WIDTH), min(max(y, 0), FIELD_HEIGHT))

    def _pose_at(self, index: int) -> Pose:
        """Where the robot stands when it is done with a stop, or at the start with -1."""
        if index < 0:
            return self.start
        stop = self.route.stops[index]
        heading = self.route.headings(self.frame, self.start_heading)[index][1]
        return Pose(stop.x, stop.y, self.frame.heading + heading)

    def _knob_distance(self) -> float:
        """In pixels, always outside of the robot."""
        return max(self.robot.front * self._scale() + 14, 30)

    def _knob_of(self, pose: Pose) -> QPointF:
        a = math.radians(pose.heading or 0)
        place = self.to_widget(pose.x, pose.y) + QPointF(math.cos(a), math.sin(a)) * self._knob_distance()
        # next to a wall it has to be visible too
        edge = KNOB_SIZE + 2
        return QPointF(
            min(max(place.x(), edge), self.width() - edge), min(max(place.y(), edge), self.height() - edge)
        )

    def _has_start_knob(self) -> bool:
        if not self.has_knobs:
            return False
        if self.route is not None or (self._drag and self._drag.kind == "start knob"):
            return True
        if self.mouse is None:
            return False
        distance = math.hypot(self.mouse.x() - self.start.x, self.mouse.y() - self.start.y)
        return distance * self._scale() < self._knob_distance() + GRAB

    def _find(self, position: QPointF) -> tuple[str, int]:
        """What is at a place in this widget, and the number of the stop."""

        def distance_to(place: QPointF) -> float:
            return math.hypot(place.x() - position.x(), place.y() - position.y())

        def is_near(place: QPointF) -> bool:
            return distance_to(place) < GRAB

        if stop := self.selected_stop:
            knob = self._knob_of(self._pose_at(self.selected))
            if is_near(knob) and distance_to(knob) < distance_to(self.to_widget(stop.x, stop.y)):
                return "knob", self.selected
        stops = self.route.stops if self.route else ()
        # the last one is on top
        for i in reversed(range(len(stops))):
            if is_near(self.to_widget(stops[i].x, stops[i].y)):
                return "stop", i
        if self._has_start_knob() and is_near(self._knob_of(self.start)):
            return "start knob", -1
        if self._is_on_start(self._from_widget(position)):
            return "start", -1
        places = [self.to_widget(p.x, p.y) for p in (self.start, *stops)]
        for i, (a, b) in enumerate(zip(places, places[1:])):
            line = b - a
            length = QPointF.dotProduct(line, line)
            if not length:
                continue
            along = QPointF.dotProduct(position - a, line) / length
            away = position - (a + line * along)
            if 0 < along < 1 and math.hypot(away.x(), away.y()) < LINE_GRAB:
                return "line", i
        return "", -1

    def _add_stop(self, index: int, point: QPointF, is_other: bool) -> None:
        kind = self.is_compass != is_other
        point = self._line_up(index, point)
        stop = Stop(round(point.x()), round(point.y()), compass=kind, turn_compass=kind)
        self.set_route(self.route.insert(index, stop), index)

    def _line_up(self, index: int, point: QPointF, snaps: bool = True) -> QPointF:
        """Close to a straight way, it is probably meant to be one."""
        last = self._pose_at(index - 1)
        reach = GRAB * 0.75 / self._scale()
        x, y = point.x() - last.x, point.y() - last.y
        if not snaps or math.hypot(x, y) < 2 * reach:
            return point
        best = point
        directions = [self.frame.heading + i * STRAIGHT for i in range(360 // STRAIGHT)]
        # without a turn, also backwards
        directions += [last.heading, last.heading + 180]
        for direction in directions:
            a = math.radians(direction)
            along, away = x * math.cos(a) + y * math.sin(a), abs(y * math.cos(a) - x * math.sin(a))
            if along > 0 and away < reach:
                reach = away
                best = QPointF(last.x + along * math.cos(a), last.y + along * math.sin(a))
        return self._from_field(best.x(), best.y())

    def _turn_knob(self, drag: Drag, position: QPointF, fine: bool, is_other: bool) -> None:
        pose = self._pose_at(drag.index)
        away = position - self.to_widget(pose.x, pose.y)
        if math.hypot(away.x(), away.y()) < 4:
            return
        step = 1 if fine else KNOB_STEP
        angle = math.degrees(math.atan2(away.y(), away.x()))
        if drag.kind == "start knob":
            self.set_start(Pose(pose.x, pose.y, turn_to(round(angle / step) * step)))
            return
        arrival = self.route.headings(self.frame, self.start_heading)[drag.index][0]
        is_compass = self.is_compass != is_other
        zero = self.frame.heading + (0 if is_compass else arrival)
        turn = round(turn_to(round((angle - zero) / step) * step))
        if not turn_to(turn - (arrival if is_compass else 0)):
            turn = None
        route = self.route.change(drag.index, turn=turn, turn_compass=is_compass)
        if route != self.route:
            self.set_route(route, drag.index, remember=not drag.is_remembered)
            drag.is_remembered = True

    def make_stop_menu(self, index: int) -> QMenu:
        menu = new_menu(self)
        stop = self.route.stops[index]

        def add_switch(key: str, on: bool, change: Callable[[bool], None]) -> None:
            action = menu.addAction(tr(key))
            action.setCheckable(True)
            action.setChecked(on)
            action.triggered.connect(change)

        def set_backwards(on: bool) -> None:
            self.set_route(self.route.change(index, backwards=on), index)

        add_switch("route.backwards", stop.backwards, set_backwards)
        add_switch("route.compass", stop.compass, lambda on: self.set_stop_compass(index, on))
        menu.addSeparator()
        remove = menu.addAction(icon("trash"), tr("route.removeStop"))
        remove.triggered.connect(lambda: self.set_route(self.route.remove(index), index - 1))
        return menu

    @property
    def hint(self) -> str:
        """What else the mouse can do while it drags."""
        kind = self._drag.kind if self._drag and self._drag.has_moved else ""
        if kind == "knob":
            return tr("route.hint.toRegular" if self.is_compass else "route.hint.toCompass")
        return {"stop": tr("route.hint.stop"), "start knob": tr("route.hint.knob")}.get(kind, "")

    def _show_menu_at(self, kind: str, index: int, place: QPoint) -> None:
        if kind in ("stop", "knob"):
            self.set_route(self.route, index)
            self.make_stop_menu(index).exec(place)
        elif kind in ("start", "start knob"):
            self.make_turn_menu().exec(place)

    # mouse events

    def contextMenuEvent(self, event) -> None:
        # while planning, the right button can also drag, so the menu comes when it is released
        if self.route is None or event.reason() != event.Reason.Mouse:
            self._show_menu_at(*self._find(QPointF(event.pos())), event.globalPos())

    def mouseDoubleClickEvent(self, event) -> None:
        is_start = self._find(event.position())[0] == "start"
        if event.button() == Qt.MouseButton.LeftButton and is_start and self.route is None and self.has_knobs:
            self._drag = None
            self.setup_wanted.emit()
        else:
            self.mousePressEvent(event)

    def mousePressEvent(self, event) -> None:
        is_right = event.button() == Qt.MouseButton.RightButton
        is_left = event.button() == Qt.MouseButton.LeftButton
        if self._drag or not (is_left or (is_right and self.route is not None)):
            return
        self.setFocus()
        position = event.position()
        point = self._from_widget(position)
        self.measured = None
        kind, index = self._find(position)
        if kind in ("", "line"):
            if self.route is None:
                self.measured = (point, point)
                self.update()
                return
            index = index if kind else len(self.route.stops)
            is_other = is_right or bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._add_stop(index, point, is_other)
            self._drag = Drag("stop", position, index, QPointF(), is_right, is_remembered=True)
        else:
            pose = self._pose_at(index)
            self._drag = Drag(kind, position, index, QPointF(pose.x, pose.y) - point, is_right)
            if index >= 0 and index != self.selected:
                self.set_route(self.route, index)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        position = event.position()
        point = self._from_widget(position)
        self.mouse = point
        if self._drag:
            self._move_drag(self._drag, position, event.modifiers())
        elif event.buttons() & Qt.MouseButton.LeftButton and self.measured:
            self.measured = (self.measured[0], point)
        else:
            kind = self._find(position)[0]
            shapes = Qt.CursorShape
            shape = {"": shapes.CrossCursor, "start": shapes.OpenHandCursor}.get(
                kind, shapes.PointingHandCursor
            )
            self.setCursor(shape)
        self.hovered.emit()
        self.update()

    def _move_drag(self, drag: Drag, position: QPointF, modifiers: Qt.KeyboardModifier) -> None:
        if not drag.has_moved and (position - drag.begin).manhattanLength() < DRAG_DISTANCE:
            return
        drag.has_moved = True
        fine = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        if drag.kind in ("knob", "start knob"):
            is_other = drag.is_right or bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
            self._turn_knob(drag, position, fine, is_other)
            return
        place = (position - self._corner()) / self._scale() + drag.offset
        place = self._from_field(place.x(), place.y())
        if drag.kind == "start":
            self.set_start(self._snap(round(place.x()), round(place.y())))
            return
        place = self._line_up(drag.index, place, not fine)
        route = self.route.change(drag.index, x=round(place.x()), y=round(place.y()))
        if route != self.route:
            self.set_route(route, drag.index, remember=not drag.is_remembered)
            drag.is_remembered = True

    def _snap(self, x: float, y: float) -> Pose:
        heading = self.start.heading
        if self.game == Game.TENNIS:
            for zone in START_ZONES:
                place = self.robot.centered(zone.x, zone.y, heading)
                if math.hypot(place.x - x, place.y - y) < SNAP_DISTANCE:
                    return place
        # against the wall, and never through it
        left, top, right, bottom = self.robot.bounds(Pose(x, y, heading))
        if left < SNAP_TO_WALL:
            x -= left
        elif right > FIELD_WIDTH - SNAP_TO_WALL:
            x -= right - FIELD_WIDTH
        if top < SNAP_TO_WALL:
            y -= top
        elif bottom > FIELD_HEIGHT - SNAP_TO_WALL:
            y -= bottom - FIELD_HEIGHT
        return Pose(round(x), round(y), heading)

    def mouseReleaseEvent(self, event) -> None:
        drag, self._drag = self._drag, None
        if self.measured and self.measured[0] == self.measured[1]:
            self.measured = None
        self.hovered.emit()
        self.update()
        if drag is None or drag.has_moved:
            return
        if drag.is_right:
            # a new stop has no menu yet
            if not (drag.kind == "stop" and drag.is_remembered):
                self._show_menu_at(drag.kind, drag.index, event.globalPosition().toPoint())
        elif drag.kind == "start" and self.route and self.route.stops:
            # drive back to where it started
            point = self._from_widget(event.position())
            middle = QPointF(self.start.x, self.start.y)
            if (point - middle).manhattanLength() * self._scale() < GRAB:
                point = middle
            self._add_stop(len(self.route.stops), point, False)

    def leaveEvent(self, event) -> None:
        self.mouse = None
        self.hovered.emit()
        self.update()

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
        if self.margin == MARGIN:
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
        if self.route:
            self._paint_sweep(painter, 1 / scale)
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

        painter.setFont(self.font())
        if self.route:
            self._paint_route(painter)
        if self._has_start_knob():
            self._paint_knob(painter, self.start, ON_ORANGE)
        self._paint_drag_label(painter)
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
        if pose.heading is None:
            pose = Pose(pose.x, pose.y, self.start.heading)
        paint_robot(painter, self.robot, pose, pixel, faint)

    def _paint_sweep(self, painter: QPainter, pixel: float) -> None:
        """The space that the robot needs, and where it stands at each stop."""
        moves, hits = self.plan
        for bad, color, opacity in ((False, CAMERA_BLUE, 0.22), (True, RED, 0.4)):
            chosen = [move for i, move in enumerate(moves) if (i in hits) == bad]
            if not chosen:
                continue
            # everything together, so that nothing gets darker where they overlap
            ratio = self.devicePixelRatioF()
            layer = QPixmap(self.size() * ratio)
            layer.setDevicePixelRatio(ratio)
            layer.fill(Qt.GlobalColor.transparent)
            on_layer = QPainter(layer)
            on_layer.setRenderHint(QPainter.RenderHint.Antialiasing)
            on_layer.translate(self._corner())
            on_layer.scale(self._scale(), self._scale())
            on_layer.setPen(Qt.PenStyle.NoPen)
            on_layer.setBrush(QColor(color))
            for move in chosen:
                self._paint_move(on_layer, move)
            on_layer.end()
            painter.save()
            painter.resetTransform()
            painter.setOpacity(opacity)
            painter.drawPixmap(0, 0, layer)
            painter.restore()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(len(self.route.stops)):
            painter.setPen(QPen(QColor(INK if i == self.selected else CAMERA_BLUE), 1.5 * pixel))
            painter.drawPolygon(QPolygonF([QPointF(*p) for p in self.robot.outline(self._pose_at(i))]))

    def _paint_move(self, painter: QPainter, move: Move) -> None:
        robot, start = self.robot, move.start
        outlines = robot.sweep(move)
        for corners in (outlines[0], outlines[-1]):
            painter.drawPolygon(QPolygonF([QPointF(*p) for p in corners]))
        if move.is_drive:
            return
        # in between, each corner and the middle of each side draws a part of a circle
        front, back, left, right = (
            robot.front,
            robot.front - robot.length,
            -robot.left,
            robot.width - robot.left,
        )
        for x in (front, 0, back):
            for y in (left, 0, right):
                size = math.hypot(x, y)
                angle = start.heading + math.degrees(math.atan2(y, x))
                area = QRectF(start.x - size, start.y - size, 2 * size, 2 * size)
                painter.drawPie(area, round(-16 * angle), round(-16 * move.amount))

    def _paint_route(self, painter: QPainter) -> None:
        """In pixels, so that the numbers can be read at any size."""
        stops = self.route.stops
        places = [self.to_widget(p.x, p.y) for p in (self.start, *stops)]
        for color, width in ((WHITE, 5), (CAMERA_BLUE, 2.5)):
            for i, stop in enumerate(stops):
                pen = QPen(QColor(color), width)
                if stop.backwards and color != WHITE:
                    pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.drawLine(places[i], places[i + 1])
        for i, stop in enumerate(stops):
            place = places[i + 1]
            color = COMPASS_PURPLE if stop.compass else CAMERA_BLUE
            if i == self.selected:
                self._paint_turn(painter, i)
            elif stop.turn is not None:
                a = math.radians(self._pose_at(i).heading)
                painter.setPen(QPen(QColor(COMPASS_PURPLE if stop.turn_compass else CAMERA_BLUE), 3))
                painter.drawLine(place, place + QPointF(math.cos(a), math.sin(a)) * 20)
            painter.setPen(QPen(QColor(INK if i == self.selected else WHITE), 2))
            painter.setBrush(QColor(color))
            painter.drawEllipse(place, STOP_SIZE, STOP_SIZE)
            painter.setPen(QColor(WHITE))
            area = QRectF(place.x() - STOP_SIZE, place.y() - STOP_SIZE, 2 * STOP_SIZE, 2 * STOP_SIZE)
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, str(i + 1))

    def _paint_turn(self, painter: QPainter, index: int) -> None:
        """An arc from where the turn is counted, to the knob that changes it."""
        stop = self.route.stops[index]
        arrival, last = self.route.headings(self.frame, self.start_heading)[index]
        place = self.to_widget(stop.x, stop.y)
        color = COMPASS_PURPLE if stop.turn_compass else CAMERA_BLUE
        size = self._knob_distance()
        zero = 0 if stop.turn_compass else arrival
        if stop.turn is not None:
            a = math.radians(self.frame.heading + zero)
            begin = place + QPointF(math.cos(a), math.sin(a)) * size
            area = QRectF(place.x() - size, place.y() - size, 2 * size, 2 * size)
            # Qt counts the other way around
            angles = (round(-16 * (self.frame.heading + zero)), round(-16 * turn_to(last - zero)))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for c, width in ((WHITE, 5), (color, 2.5)):
                painter.setPen(QPen(QColor(c), width))
                painter.drawArc(area, *angles)
                painter.setPen(QPen(QColor(c), width - 1, Qt.PenStyle.DotLine))
                painter.drawLine(place, begin)
        self._paint_knob(painter, self._pose_at(index), color)

    def _paint_knob(self, painter: QPainter, pose: Pose, color: str) -> None:
        place, knob = self.to_widget(pose.x, pose.y), self._knob_of(pose)
        for c, width in ((WHITE, 5), (color, 2.5)):
            painter.setPen(QPen(QColor(c), width))
            painter.drawLine(place, knob)
        painter.setPen(QPen(QColor(color), 2.5))
        painter.setBrush(QColor(WHITE))
        painter.drawEllipse(knob, KNOB_SIZE, KNOB_SIZE)

    def _paint_drag_label(self, painter: QPainter) -> None:
        """What the program has to do for the thing that is being dragged."""
        drag = self._drag
        if not drag or not drag.has_moved or drag.kind == "start":
            return
        if drag.kind == "start knob":
            text = f"{self.start.heading:g}°"
        else:
            is_knob = drag.kind == "knob"
            moves = [m for m in self.moves if m.index == drag.index and m.is_last == is_knob]
            text = ", ".join(m.write(self.unit) for m in moves)
        if not text:
            return
        pose = self._pose_at(drag.index)
        place = self._knob_of(pose) if "knob" in drag.kind else self.to_widget(pose.x, pose.y)
        width = painter.fontMetrics().horizontalAdvance(text) + 16
        # on the side of the knob that is away from the robot
        a = math.radians(pose.heading or 0) if "knob" in drag.kind else -math.pi / 2
        place += QPointF(math.cos(a) * (width / 2 + 14), math.sin(a) * 28)
        x = min(max(place.x() - width / 2, 2), self.width() - width - 2)
        y = min(max(place.y() - 12, 2), self.height() - 26)
        area = QRectF(x, y, width, 24)
        painter.fillRect(area, QColor(INK))
        painter.setPen(QColor(WHITE))
        painter.drawText(area, Qt.AlignmentFlag.AlignCenter, text)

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
    # a section of it
    guide_wanted = Signal(str)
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
        self._route_button = IconButton("route", tr("route.start"), self.plan_route)
        self.route_panel = RoutePanel(self.map, storage, settings)
        self.route_panel.hide()
        self._route_dialog: RouteDialog | None = None
        self.robots: list[Robot] = []
        # otherwise it is only a guess, with the largest size that is allowed
        self._has_robots = False
        self.route_panel.put_wanted.connect(self._put_route)
        self.route_panel.copy_wanted.connect(self.copy_wanted.emit)
        self.route_panel.routes_wanted.connect(self.routes_wanted.emit)
        self.route_panel.close_wanted.connect(self.stop_planning)
        self.route_panel.large_wanted.connect(self.plan_route)
        self.route_panel.robots_wanted.connect(self._show_robots)
        self.map.setup_wanted.connect(self.set_up_robot)
        self.route_panel.resized.connect(self._fit_route)
        self._draw_button = IconButton("dice", "", self.draw)
        self._info = label("", "muted", rich=True)
        self._info.setContentsMargins(6, 0, 6, 0)
        self._info.linkActivated.connect(self._open_link)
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
        self._column = layout = QVBoxLayout(self)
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
        self._load_robots()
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
        self._choose_robot()
        self._load_robot()
        self.map.balls = None
        self.map.measured = None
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
        self._set(self.map.name_of("start"), f"{start.x:g} {start.y:g} {start.heading:g}")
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

    def _open_link(self, link: str) -> None:
        if link.startswith(GUIDE_LINK):
            self.guide_wanted.emit(link.removeprefix(GUIDE_LINK))
        else:
            self._retry()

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
        """The panel only gets what the field doesn't need."""
        panel = self.route_panel
        if panel.isHidden() or self._route_dialog:
            return
        used = sum(bar.sizeHint().height() + 4 for bar in self._bars) + self._readout.height() + 16
        used += FLOATING_HEIGHT + (0 if self._info_area.isHidden() else self._info_area.maximumHeight() + 4)
        free = self.height() - used - self.map.heightForWidth(self.width() - 8)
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
            code = '<code>print("x:", x, "y:", y, "heading:", heading)</code>'
            text = f"{tr('field.empty')}<br>{code}<br>{guide_link('see-the-robot-on-the-field')}"
        if text != self._info.text():
            self._info.setText(text)
            self._fit_info()
        self._update_readout()

    def _update_readout(self) -> None:
        field = self.map
        write = field.unit.write
        text = ""
        if field.hint:
            text = field.hint
        elif field.measured:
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

    def plan_route(self) -> None:
        """In a pop-up. After that, the steps stay here, next to the program."""
        if self._route_dialog:
            return
        self.route_panel.show()
        if self.map.route is None:
            self.map.set_route(self.route_panel.last)
        self.route_panel.set_large(True)
        self._route_dialog = dialog = RouteDialog(self._window, self.map, self._readout, self.route_panel)
        self.map.margin = DIALOG_MARGIN
        self._readout.setContentsMargins(DIALOG_MARGIN, 0, DIALOG_MARGIN, 0)
        self.route_panel.setMaximumHeight(16777215)
        dialog.finished.connect(self._take_back)
        dialog.popup()
        self._show_planning()

    def _take_back(self) -> None:
        """Everything that the pop-up borrowed."""
        self._route_dialog = None
        self.map.margin = MARGIN
        self._readout.setContentsMargins(6, 0, 6, 0)
        self.route_panel.set_large(False)
        self._column.insertWidget(self._column.indexOf(self._info_area), self._readout)
        self._column.insertWidget(self._column.indexOf(self._info_area) + 1, self.map, 1)
        self._column.insertWidget(self._column.indexOf(self.map) + 1, self.route_panel)
        for widget in (self._readout, self.map, self.route_panel):
            widget.show()
        if not self.route_panel.last.stops:
            self.stop_planning()
        self._fit_info()

    def _put_route(self, name: str, steps: list[str]) -> None:
        if self._route_dialog:
            self._route_dialog.accept()
        self.route_wanted.emit(name, steps)

    def stop_planning(self) -> None:
        self.route_panel.hide()
        self.map.set_route(None)
        self._show_planning()

    def _show_planning(self) -> None:
        self._route_button.color = ORANGE if self.map.route is not None else None
        self._route_button.update()
        self._update_info()

    # robots

    def _load_robots(self) -> None:
        try:
            self.robots = load_robots(self.robots_path)
        except (OSError, ValueError, RecursionError) as e:
            self.robots = []
            self.failed.emit("robot.failed", e)
        self._has_robots = bool(self.robots)

    @property
    def robots_path(self) -> Path:
        return self._storage.own_path("robots.json")

    def _choose_robot(self) -> None:
        """The one from last time on this field."""
        if not self._has_robots:
            size = self.game.robot_size
            # from before there were several
            size = self._get_numbers(f"robot-{self.game.value}", (size, size))
            robot = Robot.simple(tr("robot.first"), *size)
            self.robots = [robot if robot.is_sane else Robot.simple(robot.name, 200, 200)]
        chosen = str(self._get(f"robot-id-{self.game.value}", ""))
        self.map.robot = next((r for r in self.robots if str(r.id) == chosen), self.robots[0])

    def _load_robot(self) -> None:
        """Each robot has its own start and route."""
        field = self.map
        if self.game == Game.TENNIS:
            first = field.robot.centered(START_ZONES[0].x, START_ZONES[0].y, START_ZONES[0].heading)
        else:
            left, top, _, bottom = field.robot.bounds(Pose(0, 0, 0))
            first = Pose(-left, FIELD_HEIGHT - bottom, 0)
        field.start = Pose(*self._get_numbers(field.name_of("start"), (first.x, first.y, first.heading)))
        (field.start_heading,) = self._get_numbers(field.name_of("heading"), (0.0,))
        self.route_panel.robot_button.setText(field.robot.name)
        self.route_panel.load()
        field.update()

    def choose_robot(self, robot: Robot) -> None:
        self._set(f"robot-id-{self.game.value}", robot.id)
        self.map.robot = robot
        self._load_robot()

    def make_robot_menu(self, parent: QMenu | None = None) -> QMenu:
        menu = parent.addMenu(tr("field.robotMenu")) if parent else new_menu(self._window)
        group = QActionGroup(menu)
        for robot in self.robots:
            action = menu.addAction(robot.name.replace("&", "&&"))
            action.setCheckable(True)
            action.setChecked(robot == self.map.robot)
            group.addAction(action)
            action.triggered.connect(lambda _, robot=robot: self.choose_robot(robot))
        menu.addSeparator()
        menu.addAction(tr("field.robotSetup")).triggered.connect(lambda: self.set_up_robot())
        add = menu.addAction(tr("field.robotAdd"))
        add.setEnabled(len(self.robots) < MAX_ROBOTS)
        add.triggered.connect(lambda: self.add_robot())
        return menu

    def _show_robots(self) -> None:
        b = self.route_panel.robot_button
        self.make_robot_menu().exec(b.mapToGlobal(b.rect().bottomLeft()))

    def add_robot(self) -> None:
        new = make_new(self.robots, self.map.robot, tr("robot.new", number=len(self.robots) + 1))
        self._edit_robot(new, is_new=True)

    def set_up_robot(self) -> None:
        self._edit_robot(self.map.robot)

    def _edit_robot(self, robot: Robot, is_new: bool = False) -> None:
        field = self.map
        old, route = field.start, self.route_panel.last
        can_remove = len(self.robots) > 1 and not is_new
        result = RobotDialog(self._window, robot, old, field.start_heading, can_remove).exec()
        if not result:
            return
        if result == RobotDialog.REMOVE:
            self._save_robots([r for r in self.robots if r.id != robot.id])
            self.choose_robot(self.robots[0])
            return
        changed, start, heading = result
        if start == old:
            start = keep_at_walls(robot, changed, start)
        self._save_robots(with_robot(self.robots, changed))
        field.robot = changed
        # a new one starts with the same plan
        self._set(field.name_of("start"), f"{start.x:g} {start.y:g} {start.heading:g}")
        self._set(field.name_of("heading"), f"{heading:g}")
        self._settings.setValue(self.route_panel.key, route.save())
        self.choose_robot(changed)
        self._update_info()

    def _save_robots(self, robots: list[Robot]) -> None:
        self.robots, self._has_robots = robots, True
        try:
            save_robots(self.robots_path, robots)
        except OSError as e:
            self.failed.emit("robot.failed", e)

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
        self.make_robot_menu(menu)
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
        action.setChecked(self.map.is_compass)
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
