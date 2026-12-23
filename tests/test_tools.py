"""The field, parameters and other tools, with a virtual hub."""

# ruff: noqa: F811

import asyncio

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from tests.conftest import wait_until
from tests.fake_bluez import forever
from tests.test_app import connect, in_dialog, window  # noqa: F401
from tests.test_camera import SEEN, see
from whybricks import rules
from whybricks.constants import RESOURCES
from whybricks.creations import find_creations
from whybricks.hub.session import Runtime
from whybricks.i18n import tr
from whybricks.python.modules import compile_mpy
from whybricks.track import ROBOT, Pose
from whybricks.ui.camera_dialog import CameraDialog
from whybricks.ui.creation_dialogs import PictureDialog, TuneDialog
from whybricks.ui.dialogs import PROGRAMS, ProgramsDialog
from whybricks.ui.wro_dialogs import (
    MissionScoreDialog,
    RobotDialog,
    RunsDialog,
    SheetDialog,
    TennisScoreDialog,
)
from whybricks.wro import MATCH_TIMES, START_ZONES, ClockState, Game, Origin, Unit, load_runs, to_field


def run(window, text=""):
    window._storage.write("main.py", text)
    window.editor_panel.open("main.py")
    wait_until(window.run_button.isEnabled)
    window.run_program()


def stop(window):
    wait_until(window.stop_button.isEnabled)
    window.session.stop_program()
    wait_until(lambda: window.session.runtime == Runtime.IDLE)


async def drive(hub):
    hub.print("start\r\n")
    for i in range(10):
        hub.print(f"x: {i * 10} y: 0 heading: 0\r\n")
        await asyncio.sleep(0.01)
    await asyncio.sleep(3600)


def test_match(bluez, window):
    hub = bluez.add_hub()
    hub.program = drive
    connect(window)
    field = window.field
    # nothing happens as long as it is closed
    run(window)
    wait_until(lambda: len(window.telemetry.rows) == 10)
    assert field.clock.state == ClockState.READY
    stop(window)

    window._field_button.click()
    assert field.isVisible()
    field._draw_button.click()
    assert len(field.map.balls.orange) == 9 and field.clock.length in MATCH_TIMES
    run(window)
    wait_until(lambda: field.clock.is_running and len(window.telemetry.rows) == 10)
    assert field.map.pose_of(ROBOT) == Pose(START_ZONES[0].x + 90, START_ZONES[0].y, 0)

    # a match goes on without this robot
    stop(window)
    wait_until(lambda: window.session.runtime == Runtime.IDLE)
    assert field.clock.is_running

    # by default, the end of a match leaves the robot alone
    run(window)
    wait_until(lambda: window.session.runtime == Runtime.RUNNING)
    field.clock.length = 0
    wait_until(lambda: field.clock.state == ClockState.DONE)
    QTest.qWait(100)
    assert window.session.runtime == Runtime.RUNNING
    window._settings.setValue("wro/stop", True)
    field.clock.start()
    wait_until(lambda: window.session.runtime == Runtime.IDLE)
    window.grab()


def test_mission_ends_with_the_program(bluez, window):
    hub = bluez.add_hub()
    hub.program = forever
    connect(window)
    window._field_button.click()
    window.field.set_game(Game.EMPTY)
    assert window.field.clock.length == 120
    run(window)
    wait_until(lambda: window.field.clock.is_running)
    stop(window)
    wait_until(lambda: window.field.clock.state == ClockState.DONE)


def test_robot_can_start_in_any_direction(window):
    window._field_button.click()
    field = window.field
    robot_map = field.map
    robot_map.turn(180)
    robot_map.turn(-90)
    assert robot_map.start.heading == 90
    # it stays turned when it is dragged into a start zone
    zone = START_ZONES[1]
    begin = robot_map.to_widget(robot_map.start.x, robot_map.start.y).toPoint()
    end = robot_map.to_widget(zone.x + 15, zone.y - 10).toPoint()
    QTest.mousePress(robot_map, Qt.MouseButton.LeftButton, pos=begin)
    move(robot_map, end)
    QTest.mouseRelease(robot_map, Qt.MouseButton.LeftButton, pos=end)
    assert robot_map.start == Pose(zone.x, zone.y, 90)

    # facing down, so forward is down
    window.telemetry.write("x: 100 y: 0 heading: 0\n", 0)
    pose = robot_map.pose_of(ROBOT)
    assert (round(pose.x), round(pose.y), pose.heading) == (zone.x, zone.y + 100, 90)

    # the program knows that it is turned, so forward is still to the right
    def choose(dialog: RobotDialog):
        dialog._fields[-1].setValue(90)
        dialog._finish()

    in_dialog(window, RobotDialog, choose)
    field.set_up_robot()
    window.telemetry.write("x: 100 y: 0 heading: 90\n", 0)
    pose = robot_map.pose_of(ROBOT)
    assert (round(pose.x), round(pose.y), pose.heading) == (zone.x + 100, zone.y, 90)
    # it is remembered for the project
    field.load()
    assert robot_map.start == Pose(zone.x, zone.y, 90) and robot_map.start_heading == 90


def move(widget, position: QPoint):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent

    left = Qt.MouseButton.LeftButton
    point = QPointF(position)
    place = QPointF(widget.mapToGlobal(position))
    event = QMouseEvent(QEvent.Type.MouseMove, point, place, left, left, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)


def test_scores(window):
    field = window.field

    def enter(dialog: TennisScoreDialog):
        dialog.orange.field.setValue(2)
        assert dialog._result.text().startswith("0 : 4")
        dialog._note.setText("good")
        dialog._finish()

    in_dialog(window, TennisScoreDialog, enter)
    field.enter_score()
    next(d for d in window.findChildren(RunsDialog) if d.isVisible()).reject()

    field.set_game(Game.EMPTY)

    def write(dialog: SheetDialog):
        dialog.input.setPlainText("Tower")
        assert not dialog._accept.isEnabled()
        dialog.input.setPlainText("Tower: 20 x 2\nNotes: black, white")
        dialog._accept.click()

    def count(dialog: MissionScoreDialog):
        ((_, counter),) = dialog._counters
        counter._plus.click()
        counter._plus.click()
        assert not counter._plus.isEnabled()
        dialog._finish()

    in_dialog(window, SheetDialog, write)
    in_dialog(window, MissionScoreDialog, count)
    field.enter_score()
    runs = load_runs(window._storage.folder / "runs.csv")
    assert [(r.game, r.score, r.against, r.note) for r in runs] == [
        ("tennis", 0, 4, "good"),
        ("empty", 40, None, ""),
    ]
    field.draw()
    assert sorted(field._order[0][1]) == ["black", "white"]


def test_parameters(bluez, window):
    received = []

    async def listen(hub):
        while True:
            received.append((await hub.read_stdin()).decode())

    hub = bluez.add_hub()
    hub.program = listen
    connect(window)
    text = "from pybricks.tools import wait\nKP = 2.5\nON = True\nwhile True:\n    wait(10)\n"
    window._storage.write("main.py", text)
    window.editor_panel.open("main.py")
    window.parameters_button.click()
    panel = window.parameters_panel
    wait_until(lambda: len(panel.rows) == 2)
    row = panel.rows[0]
    row.field.setText("3")
    QTest.keyClick(row.field, Qt.Key.Key_Return)
    assert panel.values == {("main.py", "KP"): 3.0}

    run(window, text)
    wait_until(lambda: panel.is_live and window.session.runtime == Runtime.RUNNING)
    assert "_whybricks" in hub.modules()
    QTest.keyClick(row.field, Qt.Key.Key_Up)
    panel.rows[1].switch.click()
    wait_until(lambda: "".join(received) == "0 KP 3.1\n0 ON False\n")
    # files only change if the user wants that
    assert window.editor_panel.text == text
    panel._save.click()
    assert window.editor_panel.text == text.replace("2.5", "3.1").replace("True\nwhile", "False\nwhile")
    assert not panel.values

    stop(window)
    wait_until(lambda: not panel.is_live)
    # without the panel, programs are not changed
    window.parameters_button.click()
    run(window, text)
    wait_until(lambda: window.session.runtime == Runtime.RUNNING)
    assert list(hub.modules()) == ["main"]


def test_picture_and_melody(bluez, window):
    hub = bluez.add_hub()
    window._storage.write("main.py", "from pybricks.hubs import PrimeHub\n")
    window.editor_panel.open("main.py")
    connect(window)

    def draw(dialog: PictureDialog):
        QTest.mouseClick(dialog._grid, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
        dialog._add_button.click()
        dialog._change("right")
        dialog.name.setText("DOT")
        dialog._finish()

    in_dialog(window, PictureDialog, draw)
    window.make_creation(PictureDialog)

    def compose(dialog: TuneDialog):
        grid = dialog._grid
        QTest.mouseClick(grid, Qt.MouseButton.LeftButton, pos=QPoint(grid.LEFT + 5, 5))
        dialog._finish()

    in_dialog(window, TuneDialog, compose)
    window.make_creation(TuneDialog)
    found = find_creations(window.editor_panel.text)
    assert list(found) == ["MELODY", "DOT"]
    assert [f[0][:2] for f in found["DOT"].creation.frames] == [(100, 0), (0, 100)]
    assert len(found["MELODY"].creation.notes) == 1
    assert not hub.modules()


def test_camera(window):
    window._storage.write("main.py", "import umath\n")
    window.editor_panel.open("main.py")
    robot = Pose(500, 400, -90)

    def match(dialog: CameraDialog):
        assert not dialog._save.isEnabled()
        picture = QImage(320, 240, QImage.Format.Format_RGB32)
        picture.fill(0xFFFFFF)
        dialog.set_picture(picture)
        dialog._map.set_start(robot)
        for place in SEEN:
            on_field = to_field(Pose(*place), robot, Origin.START_RIGHT)
            dialog._picture.pressed.emit(QPointF(*see(*place)))
            dialog._map.pressed.emit(QPointF(on_field.x, on_field.y))
        assert dialog.camera.average_error() < 1
        dialog._hover_picture(QPointF(*see(300, 50)))
        assert "300 mm ahead and 50 mm to the right" in dialog._readout.text()
        dialog._columns.field.setValue(3)
        window.grab()
        dialog._finish(True)

    in_dialog(window, CameraDialog, match)
    window.map_camera()
    assert (window._storage.folder / "camera.png").exists()
    assert len(window.field.map.camera.lines) == 2
    names = {}
    exec(window.editor_panel.text.replace("import umath", ""), names)
    x, y = names["camera_to_field"](*see(300, 50))
    assert (round(x), round(y)) == (300, 50)

    # doing it again replaces the code
    in_dialog(window, CameraDialog, lambda dialog: dialog._finish(True))
    window.map_camera()
    text = window.editor_panel.text
    assert text.count("CAMERA = (") == text.count("def camera_column") == text.count("# For pictures") == 1


def test_rules_in_docs(window, monkeypatch):
    docs = window.docs
    window.show()

    def fail():
        raise OSError("offline")

    monkeypatch.setattr(rules, "download_rules", fail)
    window._show_rules("tennis")
    wait_until(lambda: "download" in docs._message.text())

    def download():
        folder = rules._folder() / "2027"
        folder.mkdir(parents=True)
        (folder / rules.COMPLETE).touch()
        for name in ("tennis", "mission"):
            (folder / f"{rules.RULES[name]}.pdf").write_bytes(make_pdf())

    monkeypatch.setattr(rules, "download_rules", download)
    docs.open_rules("tennis")
    wait_until(lambda: docs._rules is not None and docs._document.pageCount() == 1)
    assert docs._rules.isVisible()
    docs.open_rules("senior")
    assert "2027" in docs._message.text()


def make_pdf() -> bytes:
    from PySide6.QtCore import QBuffer
    from PySide6.QtGui import QPainter, QPdfWriter

    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buffer)
    painter = QPainter(writer)
    painter.drawText(100, 100, "rules")
    painter.end()
    return bytes(buffer.data())


def drag(robot_map, begin, end, button=Qt.MouseButton.LeftButton, keys=Qt.KeyboardModifier.NoModifier):
    """In pixels, from one place on the field to another."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent

    types, none = QEvent.Type, Qt.MouseButton.NoButton
    steps = [begin + (end - begin) * (i / 4) for i in range(1, 5)]
    events = [(types.MouseButtonPress, begin, button, button)]
    events += [(types.MouseMove, place, none, button) for place in steps]
    events.append((types.MouseButtonRelease, end, button, none))
    for kind, place, pressed, held in events:
        event = QMouseEvent(kind, place, QPointF(robot_map.mapToGlobal(place)), pressed, held, keys)
        QApplication.sendEvent(robot_map, event)


@pytest.fixture
def planner(window):
    """The field in the pop-up, and a function to click on a place on it."""
    window._field_button.click()
    window.field._route_button.click()
    field = window.field.map

    def click(x, y, button=Qt.MouseButton.LeftButton):
        QTest.mouseClick(field, button, pos=field.to_widget(x, y).toPoint())

    return field, click


def test_route(window):
    text = (
        "from pybricks.hubs import PrimeHub\nmy_hub = PrimeHub()\nrobot = DriveBase(1, 2, 3, 4)\ngrab = 1\n"
    )
    window._storage.write("main.py", text)
    window.editor_panel.open("main.py")
    window._terminal_button.click()
    window._field_button.click()
    field, panel = window.field, window.field.route_panel
    field._route_button.click()
    dialog = field._route_dialog
    assert dialog.isVisible() and not panel._copy_button.isEnabled()

    def click(x, y, button=Qt.MouseButton.LeftButton):
        QTest.mouseClick(field.map, button, pos=field.map.to_widget(x, y).toPoint())

    click(670, 220)
    click(670, 780)
    assert len(field.map.route.stops) == 2 and field.map.selected == 1
    # between the others
    click(670, 500)
    assert [round(s.y, -2) for s in field.map.route.stops] == [200, 500, 800]
    QTest.keyClick(field.map, Qt.Key.Key_Delete)
    assert len(field.map.route.stops) == 2
    field.map.set_route(field.map.route, 1)
    panel._turn.click()
    panel._heading.setValue(-90)

    panel.name.setText(" ")
    assert not panel._put_button.isEnabled()
    panel.name.setText("first balls")
    panel._copy_button.click()
    assert QApplication.clipboard().text().startswith("drive forward 5")
    assert window.editor_panel.text == text

    # above the line with the cursor, and nothing else changes
    window.editor_panel.editor.goto_line(4)
    panel._put_button.click()
    lines = window.editor_panel.text.split("\n")
    assert lines[3] == "# Route first balls:" and lines[-2] == "grab = 1"
    assert "# turn -90°" in lines
    assert "\n".join(line for line in lines if not line.startswith("#")) == text

    # now the steps are next to the program
    assert field._route_dialog is None and not dialog.isVisible()
    assert panel.isVisible() and field.map.isVisible() and field.isAncestorOf(panel)
    assert not panel.stop_bar.isVisible()
    window.resize(1280, 720)
    assert field.map.height() >= 0.7 * field.map.heightForWidth(field.map.width())
    assert panel.rect().contains(panel._copy_button.geometry())

    # change it
    panel._enlarge.click()
    panel._clear.click()
    panel.routes_wanted.emit()
    panel.open_route("first balls", panel._routes["first balls"])
    field.map.set_route(field.map.route, 1)
    panel._backwards.click()
    panel._put_button.click()
    assert window.editor_panel.text.count("# Route") == 1 and "# drive backward 5" in window.editor_panel.text

    # in centimeters, also what is measured
    field.set_unit(Unit.CM)
    assert " cm" in panel._list.topLevelItem(0).text(0)
    field.map.mouse = QPointF(field.map.frame.x + 123, field.map.frame.y)
    field._update_readout()
    assert field._readout.text() == "x 12.3, y 0 cm"
    assert window._settings.value("wro/unit") == "cm"

    # it is still there after a look at something else
    panel._close.click()
    assert field.map.route is None and not panel.isVisible()
    field._route_button.click()
    assert len(field.map.route.stops) == 2
    window.grab()


def test_knobs(planner):
    """The left button makes regular turns, the right one compass turns."""
    field, click = planner
    click(520, 220)
    click(520, 500, Qt.MouseButton.RightButton)
    assert [s.compass for s in field.route.stops] == [False, True]
    assert [m.write() for m in field.moves if not m.is_drive] == ["turn to 90°"]
    place = field.to_widget(field.route.stops[1].x, field.route.stops[1].y)
    left = place + QPointF(-60, 0)

    drag(field, field._knob_of(field._pose_at(1)), left)
    assert field.moves[-1].write() == "turn 90°"
    drag(field, field._knob_of(field._pose_at(1)), left + QPointF(0, -60), Qt.MouseButton.RightButton)
    assert field.moves[-1].write() == "turn to -135°"
    drag(field, field._knob_of(field._pose_at(1)), left, keys=Qt.KeyboardModifier.ShiftModifier)
    assert field.moves[-1].write() == "turn to 180°"
    # a drag is one step
    field.undo()
    assert field.moves[-1].write() == "turn to -135°"
    field.undo()
    field.undo()
    assert field.route.stops[1].turn is None
    field.redo()
    assert field.moves[-1].write() == "turn 90°"
    # back to where it came from
    drag(field, field._knob_of(field._pose_at(1)), place + QPointF(0, 60))
    assert field.route.stops[1].turn is None

    # the start has one too
    start = field.to_widget(field.start.x, field.start.y)
    drag(field, field._knob_of(field.start), start + QPointF(1, 60))
    assert field.start.heading == 90 and len(field.route.stops) == 2


def test_stops_line_up(planner):
    field, click = planner
    click(520, 226)
    assert field.route.stops[0].y == field.start.y
    place = field.to_widget(520, 220)
    drag(field, place, field.to_widget(700, 228), keys=Qt.KeyboardModifier.ControlModifier)
    assert field.route.stops[0].y != field.start.y
    # to the start and back, by hand
    QTest.keyClick(field, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert field.route.stops[0].x == pytest.approx(710, abs=3)
    click(field.start.x - 40, field.start.y)
    assert len(field.route.stops) == 2


def test_edit_steps(window, planner):
    field, click = planner
    click(520, 220)
    click(520, 500)
    panel = window.field.route_panel
    for row, value, text in (
        (0, 400, "drive forward 400 mm"),
        (2, 150, "drive forward 150 mm"),
        (1, 45, "turn 45°"),
    ):
        panel._delegate.edited.emit(row, value)
        wait_until(lambda row=row, text=text: panel._list.topLevelItem(row).text(0) == text)
    # what somebody types
    panel._list.editItem(panel._list.topLevelItem(0))
    editor = panel._list.findChild(QLineEdit)
    assert editor.text() == "400"
    QTest.keyClicks(editor, "300")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    wait_until(lambda: panel._list.topLevelItem(0).text(0) == "drive forward 300 mm")


def test_robots(window, planner):
    field, click = planner
    parts = window.field
    click(520, 220)

    def set_size(dialog: RobotDialog):
        dialog.name.setText("Lifter")
        for number, value in zip(dialog._fields, (160, 120, 40)):
            number.setValue(value)
        dialog._finish()

    in_dialog(window, RobotDialog, set_size)
    parts.add_robot()
    robot = field.robot
    assert (robot.name, robot.length, robot.width, robot.front, robot.left) == ("Lifter", 160, 120, 40, 60)
    # it still stands at the wall, and starts with the same route
    assert robot.bounds(field.start)[0] == 0
    assert len(field.route.stops) == 1
    click(700, 700)
    parts.choose_robot(parts.robots[0])
    assert len(field.route.stops) == 1
    parts.load()
    assert [r.name for r in parts.robots] == ["Robot", "Lifter"]
    parts.choose_robot(parts.robots[1])
    assert len(field.route.stops) == 2
    in_dialog(window, RobotDialog, lambda dialog: dialog.accept(RobotDialog.REMOVE))
    parts.set_up_robot()
    assert [r.name for r in parts.robots] == ["Robot"] and field.robot == parts.robots[0]

    # a file that is not right doesn't stop anything
    parts.robots_path.write_text('[{"name": 1}]')
    parts.load()
    assert field.robot.length == 200


def test_positions_in_centimeters(window, tmp_path):
    window._field_button.click()
    field, robot_map = window.field, window.field.map
    start = robot_map.start
    field.set_unit(Unit.CM)
    window.telemetry.write("x: 12.5 y: 3 heading: 0 ball x: 20 ball y: 0\nx: 14 y: 3 heading: 0\n", 0)
    pose = robot_map.pose_of(ROBOT)
    assert (pose.x - start.x, pose.y - start.y) == pytest.approx((140, 30))
    assert robot_map.pose_of("ball").x - start.x == pytest.approx(200)
    assert field._readout.text() == "Robot: x 14, y 3 cm, 0°"
    # the trail is as fine as in mm
    assert len(field.track.paths[ROBOT].trail) == 2

    # drive bases count in mm, whatever the program does
    window.telemetry.clear()
    window.telemetry.write("distance: 250 heading: 0\n", 0)
    assert robot_map.pose_of(ROBOT).x - start.x == pytest.approx(250)
    assert field._readout.text() == "Robot: x 25, y 0 cm, 0°"

    # each project has its own
    here = window._storage.folder
    window.open_project(tmp_path / "other")
    assert robot_map.unit == Unit.CM
    field.set_unit(Unit.MM)
    window.open_project(here)
    assert robot_map.unit == Unit.CM


def test_programs(bluez, window):
    hub = bluez.add_hub()

    def cannot_run(dialog: ProgramsDialog):
        assert not dialog._run.isEnabled()
        dialog._list.setCurrentRow(1)
        dialog._copy.click()

    in_dialog(window, ProgramsDialog, cannot_run)
    window.choose_program()
    assert window.editor_panel.active == "motor_test.py"
    in_dialog(window, ProgramsDialog, cannot_run)
    window.choose_program()
    assert window.editor_panel.active == "motor_test_2.py"

    connect(window)
    window._terminal_button.click()
    text = window.editor_panel.text
    in_dialog(window, ProgramsDialog, lambda dialog: dialog._run.click())
    window.choose_program()
    wait_until(lambda: list(hub.modules()) == ["ports"])
    # where it shows its results
    assert window.terminal.isVisible() and window.editor_panel.text == text


@pytest.mark.parametrize("name", PROGRAMS)
def test_programs_compile(name):
    text = (RESOURCES / "programs" / f"{name}.py").read_text()
    assert compile_mpy(f"{name}.py", text)
    assert tr(f"programs.{name}") and tr(f"programs.{name}.help")
