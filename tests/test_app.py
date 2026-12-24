"""Uses the app like a person would, with a virtual hub."""

import asyncio
import zipfile

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.conftest import wait_until
from tests.fake_bluez import FakeBootloader, echo, forever
from whybricks.constants import VENDOR
from whybricks.files import FileStorage
from whybricks.hub import ble
from whybricks.hub.firmware import Hub
from whybricks.hub.protocol import PYBRICKS_SERVICE
from whybricks.hub.runner import AsyncRunner
from whybricks.hub.session import Link, Runtime
from whybricks.python.completion import CompletionStatus
from whybricks.python.modules import compile_multi_mpy
from whybricks.route import Route, Stop
from whybricks.ui.dialogs import (
    HubChooser,
    NameDialog,
    NewFileDialog,
    ReplaceAction,
    ReplaceDialog,
    TextDialog,
)
from whybricks.ui.firmware_dialog import FirmwareDialog
from whybricks.ui.main_window import MainWindow
from whybricks.ui.theme import theme
from whybricks.wro import Game, Unit

pytestmark = pytest.mark.skipif(not VENDOR.exists(), reason="run scripts/fetch_assets.py first")

CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    monkeypatch.setattr("whybricks.hub.usb.find_hubs", lambda: [])
    monkeypatch.setenv("WHYBRICKS_FILES", str(tmp_path / "projects"))
    monkeypatch.setenv("WHYBRICKS_WRO", str(tmp_path / "wro"))
    monkeypatch.setattr("whybricks.ui.sounds.play", lambda name: None)
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("appearance/darkMode", False)
    theme.load(settings)
    runner = AsyncRunner()
    result = MainWindow(settings, FileStorage(tmp_path / "files"), runner)
    result.resize(1280, 800)
    result.show()
    result.activateWindow()
    result.start()
    yield result
    result.close()
    runner.stop()


def in_dialog(window, kind, action):
    """Does something as soon as a dialog is open. Dialogs block until they are closed."""

    def check():
        dialog = next((d for d in window.findChildren(kind) if d.isVisible()), None)
        if dialog and action(dialog) is not False:
            timer.stop()

    timer = QTimer(window, interval=20)
    timer.timeout.connect(check)
    timer.start()


def connect(window):
    def choose(dialog: HubChooser):
        if not dialog._hubs:
            return False
        QTest.keyClick(dialog._list, Qt.Key.Key_Return)

    in_dialog(window, HubChooser, choose)
    QTest.mouseClick(window.bluetooth_button, Qt.MouseButton.LeftButton)
    wait_until(lambda: window.session.runtime == Runtime.IDLE)


def test_stop_scanning_right_away(bluez, window):
    async def scan() -> None:
        scanner = ble.HubScanner(PYBRICKS_SERVICE, lambda hubs: None)
        start = asyncio.create_task(scanner.start())
        await asyncio.sleep(0)
        await scanner.stop()
        await start

    window._runner.submit(scan()).result(10)
    assert not bluez.scanning


def test_run_connects_first(bluez, window):
    hub = bluez.add_hub()
    window._storage.write("main.py", "print(1)\n")
    window.editor_panel.open("main.py")

    # nothing happens later if somebody closes the list
    window.activateWindow()
    wait_until(window.isActiveWindow)
    closed = []
    in_dialog(window, HubChooser, lambda dialog: closed.append(dialog.reject()))
    QTest.keyClick(window, Qt.Key.Key_F5)
    assert closed and not window._run_next
    wait_until(lambda: not bluez.scanning)
    connect(window)
    assert "hello" not in window.terminal.text
    window.session.disconnect_hub()
    wait_until(lambda: window.session.link == Link.DISCONNECTED)

    def choose(dialog: HubChooser):
        if not dialog._hubs:
            return False
        QTest.keyClick(dialog._list, Qt.Key.Key_Return)

    in_dialog(window, HubChooser, choose)
    QTest.mouseClick(window.run_button, Qt.MouseButton.LeftButton)
    wait_until(lambda: "hello" in window.terminal.text)
    assert list(hub.modules()) == ["main"] and not window._run_next


def test_from_new_file_to_running_program(bluez, window):
    hub = bluez.add_hub()

    def create(dialog: NewFileDialog):
        QTest.keyClicks(dialog._name.input, "my robot")
        assert not dialog._accept.isEnabled()
        dialog._name._fix()
        assert dialog._name.input.text() == "my_robot"
        QTest.keyClick(dialog._name.input, Qt.Key.Key_Return)

    in_dialog(window, NewFileDialog, create)
    window.create_file()
    assert window.editor_panel.active == "my_robot.py"
    assert "MoveHub" in window.editor_panel.text
    assert window._sidebar.currentWidget() is window.explorer
    # it connects first
    assert "Connect" in window.run_button.toolTip()

    connect(window)
    assert window.run_button.isEnabled() and "Connect" not in window.run_button.toolTip()
    assert window.status_bar._hub.text() == "Rover"

    QTest.keyClick(window, Qt.Key.Key_F5)
    wait_until(lambda: "hello" in window.terminal.text)
    assert list(hub.modules()) == ["my_robot"]

    # programs that need to be stopped
    hub.program = forever
    wait_until(window.run_button.isEnabled)
    QTest.mouseClick(window.run_button, Qt.MouseButton.LeftButton)
    wait_until(window.stop_button.isEnabled)
    QTest.keyClick(window, Qt.Key.Key_F6)
    wait_until(window.run_button.isEnabled)

    # the REPL gets the focus, so that you can type right away
    hub.program = echo
    QTest.mouseClick(window.repl_button, Qt.MouseButton.LeftButton)
    wait_until(lambda: window.session.runtime == Runtime.RUNNING)
    wait_until(lambda: QApplication.focusWidget() is window.terminal)
    QTest.keyClicks(window.terminal, "1 + 1")
    wait_until(lambda: "1 + 1" in window.terminal.text)

    window.stop_button.click()
    wait_until(lambda: window.session.runtime == Runtime.IDLE)
    window.bluetooth_button.click()
    wait_until(lambda: window.session.link == Link.DISCONNECTED)
    assert not window.toaster.toasts


def test_unsaved_changes_are_used(bluez, window):
    hub = bluez.add_hub()
    window._storage.write("main.py", "import helper\n")
    window._storage.write("helper.py", "")
    window.editor_panel.open("helper.py")
    QTest.keyClicks(window.editor_panel.editor, "x = 'typed just now'")
    window.editor_panel.open("main.py")
    connect(window)
    window.run_program()
    wait_until(lambda: "hello" in window.terminal.text)
    assert b"typed just now" in hub.modules()["helper"]


def test_go_to_error_in_other_file(bluez, window):
    bluez.add_hub()
    window._storage.write("main.py", "import helper\n")
    window._storage.write("helper.py", "x = 1\n\ny = = 2\n")
    window.editor_panel.open("main.py")
    connect(window)
    window.run_program()
    wait_until(lambda: window.toaster.get("mpy.error"))
    toast = window.toaster.get("mpy.error")
    toast.content.itemAt(2).layout().itemAt(0).widget().click()
    assert window.editor_panel.active == "helper.py"
    assert window.editor_panel.editor.textCursor().selectedText() == "y = = 2"


def test_reconnect_button(bluez, window, monkeypatch):
    monkeypatch.setattr("whybricks.hub.session.FIND_AGAIN_TIME", 1)
    hub = bluez.add_hub()
    connect(window)

    def vanish():
        hub.disconnect()
        hub.advertising = False

    # it tries by itself first
    bluez.call(vanish)
    wait_until(lambda: window.toaster.get("connection"))
    hub.advertising = True
    window.toaster.get("connection").content.itemAt(1).layout().itemAt(0).widget().click()
    wait_until(lambda: window.session.runtime == Runtime.IDLE)


def test_bluetooth_off_can_be_turned_on(bluez, window):
    bluez.add_hub()
    bluez.call(bluez.set_powered, False)
    window.bluetooth_button.click()
    toast = window.toaster.get("bluetooth_off")
    in_dialog(window, HubChooser, lambda d: bool(d._hubs) and (d._connect() or True))
    toast.content.itemAt(1).layout().itemAt(0).widget().click()
    wait_until(lambda: window.session.runtime == Runtime.IDLE)


def test_install_firmware_on_move_hub(bluez, window):
    device = bluez.add_hub(FakeBootloader, name="LEGO Bootloader")

    def go_through(dialog: FirmwareDialog):
        dialog._next.click()
        assert not dialog._next.isEnabled(), "the license has to be accepted first"
        dialog._accepted = True
        dialog._go(2)
        dialog._hub_name = "Rover"
        dialog._next.click()
        in_dialog(window, HubChooser, lambda d: bool(d._hubs) and (d._connect() or True))
        dialog._next.click()

    in_dialog(window, FirmwareDialog, go_through)
    window.settings_panel.install_button.click()
    wait_until(lambda: device.started, 60)
    wait_until(lambda: not window.installer.busy)
    assert b"Rover\0" in device.flash


@pytest.mark.parametrize("hub", Hub)
@pytest.mark.parametrize("restore", [False, True])
def test_every_page_of_the_firmware_wizard(window, hub, restore):
    window._settings.setValue("hubPicker/selectedHub", hub.value)
    dialog = FirmwareDialog(window, window._settings, restore)
    dialog.popup()
    for page in range(len(dialog._pages)):
        dialog._go(page)
        QApplication.processEvents()
    dialog._manual = True
    dialog._go(page)
    dialog.reject()


def test_completion(window):
    window._storage.write("main.py", "from pybricks.hubs import PrimeHub\nhub = PrimeHub()\n")
    window._storage.write("helper.py", "def do_something(speed): pass")
    window.editor_panel.open("main.py")
    wait_until(lambda: window.engine.status == CompletionStatus.READY, 30)
    editor = window.editor_panel.editor
    popup = window.editor_panel._completion
    QTest.keyClick(editor, Qt.Key.Key_End, CTRL)
    QTest.keyClicks(editor, "hub.")
    wait_until(popup.isVisible)
    QTest.keyClicks(editor, "spk")
    assert [popup._list.item(0).data(Qt.ItemDataRole.UserRole)["label"]] == ["speaker"]
    QTest.keyClick(editor, Qt.Key.Key_Return)
    QTest.keyClicks(editor, ".beep(")
    wait_until(window.editor_panel._signature.isVisible)
    assert "frequency" in window.editor_panel._signature._signature.text()
    assert window.editor_panel.text.endswith("hub.speaker.beep()")

    # user modules
    QTest.keyClick(editor, Qt.Key.Key_Home, CTRL)
    QTest.keyClicks(editor, "from hel")
    wait_until(popup.isVisible)
    QTest.keyClick(editor, Qt.Key.Key_Tab)
    assert window.editor_panel.text.startswith("from helper")


def test_import_and_backup(window, tmp_path, monkeypatch):
    archive = tmp_path / "backup.zip"
    with zipfile.ZipFile(archive, "w") as file:
        file.writestr("one.py", "new")
        file.writestr("../two.py", "2")
        file.writestr("readme.txt", "")
    window._storage.write("one.py", "old")
    window.editor_panel.open("one.py")

    in_dialog(window, ReplaceDialog, lambda d: d.accept((ReplaceAction.REPLACE, True)))
    window.import_files([str(archive)])
    assert window._storage.names() == ["one.py", "two.py"]
    assert window.editor_panel.text == "new"
    window.editor_panel.editor.undo()
    assert window.editor_panel.text == "old"

    target = tmp_path / "out.zip"
    monkeypatch.setattr(window, "_ask_where_to_save", lambda *args: target)
    window.archive_files()
    with zipfile.ZipFile(target) as file:
        assert file.namelist() == ["one.py", "two.py"]
        assert file.read("one.py") == b"old"


def test_changes_by_other_programs(window):
    path = window._storage.path("main.py")
    window._storage.write("main.py", "a")
    window.editor_panel.open("main.py")
    path.write_text("b")
    wait_until(lambda: window.editor_panel.text == "b")

    # both changed, so ask
    QTest.keyClicks(window.editor_panel.editor, "mine")
    path.write_text("theirs")
    wait_until(lambda: window.toaster.get("changed.main.py"))
    assert "mine" in window.editor_panel.text


def test_files_are_saved_and_restored(window):
    window._storage.write("main.py", "")
    window._storage.write("other.py", "")
    window.editor_panel.open("other.py")
    window.editor_panel.open("main.py")
    QTest.keyClicks(window.editor_panel.editor, "x = 1")
    wait_until(lambda: window._storage.path("main.py").read_text() == "x = 1", 3)
    window.editor_panel.close_file("main.py")
    assert window.editor_panel.active == "other.py"
    window.editor_panel.close_file("other.py")
    assert window.editor_panel.active is None

    window._settings.setValue(window.editor_panel._open_files_key, '["main.py", "other.py", "gone.py"]')
    window.editor_panel.restore()
    assert window.editor_panel.active == "other.py"


def test_everything_is_still_there_after_a_restart(window):
    window._storage.write("main.py", "")
    window._storage.write("other.py", "KP = 1.5\n")
    window.editor_panel.open("main.py")
    window.editor_panel.open("other.py")
    window.set_main_program("other.py")
    window.parameters_button.click()
    window._update_parameters()
    window.parameters_panel.rows[0].field.step(1)
    window._field_button.click()
    window.field.set_game(Game.EMPTY)
    window.field.set_unit(Unit.CM)
    window.field._route_button.click()
    route = Route((Stop(300, 400, turn=90), Stop(500, 400, backwards=True)))
    window.field.map.set_route(route)
    window.field._route_dialog.reject()
    window.settings_panel.check.click()
    window.close()

    again = MainWindow(window._settings, FileStorage(window._storage.folder), window._runner)
    again.show()
    again.start()
    try:
        assert list(again.editor_panel._files) == ["main.py", "other.py"]
        assert again.editor_panel.active == "other.py" and again.main_program == "other.py"
        assert again.parameters_panel.isVisible() and again.field.isVisible()
        assert again.parameters_panel.values == {("other.py", "KP"): 1.6}
        assert again.field.game == Game.EMPTY and again.field.map.unit == Unit.CM
        assert not again.settings_panel.check.isChecked()
        again.field._route_button.click()
        assert again.field.map.route == route
        # each field has its own
        again.field.set_game(Game.TENNIS)
        assert again.field.map.route == Route()
        again.field._route_dialog.reject()
    finally:
        again.close()


def test_file_open_in_other_window(window, tmp_path):
    other = FileStorage(tmp_path / "files")
    window._storage.write("main.py", "")
    assert other.lock("main.py")
    assert not window.editor_panel.open("main.py")
    assert window.toaster.toasts
    other.unlock("main.py")
    assert window.editor_panel.open("main.py")


def test_rename_open_file(window):
    window._storage.write("old.py", "x")
    window.editor_panel.open("old.py")
    window._storage.rename("old.py", "new.py")
    assert window.editor_panel.active == "new.py"
    QTest.keyClicks(window.editor_panel.editor, "y")
    window.editor_panel.save()
    assert window._storage.names() == ["new.py"]


def test_projects(window, tmp_path):
    first = window._storage.folder
    window._storage.write("main.py", "")
    window.editor_panel.open("main.py")
    QTest.keyClicks(window.editor_panel.editor, "x = 1")

    def create(dialog: TextDialog):
        for bad in ("", "a/b", ".hidden"):
            dialog.input.setText(bad)
            assert not dialog._accept.isEnabled()
        dialog.input.setText("Crane")
        QTest.keyClick(dialog.input, Qt.Key.Key_Return)

    in_dialog(window, TextDialog, create)
    window.projects.create()
    assert window._storage.folder == tmp_path / "projects" / "Crane"
    assert window._storage.names() == []
    assert window.editor_panel.active is None
    assert window.explorer.project_button.text() == "Crane"
    # nothing was lost
    assert (first / "main.py").read_text() == "x = 1"

    window.open_project(first)
    assert window.editor_panel.active == "main.py"
    menu = window.projects.make(first)
    assert [a.text() for a in menu.actions()][:2] == [first.name, "Crane"]


def test_files_in_folders(window):
    folder = window._storage.folder
    (folder / "robots" / "lib").mkdir(parents=True)
    (folder / ".git").mkdir()
    (folder / ".git" / "hook.py").write_text("")
    (folder / "shared.py").write_text("")
    (folder / "robots" / "rover.py").write_text("import helper, shared\nfrom lib.arm import x")
    (folder / "robots" / "helper.py").write_text("")
    (folder / "robots" / "lib" / "arm.py").write_text("x = 1")
    names = ["shared.py", "robots/helper.py", "robots/lib/arm.py", "robots/rover.py"]
    wait_until(lambda: window._storage.names() == names)

    data = compile_multi_mpy("robots/rover.py", window.editor_panel.contents()["robots/rover.py"],
                             window.editor_panel.contents().get)  # fmt: skip
    assert all(f"{m}\0".encode() in data for m in ("rover", "helper", "shared", "lib.arm"))

    in_dialog(window, NameDialog, lambda d: d._name.input.setText("wheels") or d._finish() or True)
    window.rename_file("robots/helper.py")
    assert "robots/wheels.py" in window._storage.names()


def test_deleted_files_are_closed(window):
    window._storage.write("main.py", "")
    window.editor_panel.open("main.py")
    window._storage.path("main.py").unlink()
    wait_until(lambda: window.editor_panel.active is None)


def test_main_program(bluez, window):
    hub = bluez.add_hub()
    window._storage.write("main.py", "import helper\n")
    window._storage.write("helper.py", "x = 1\n")
    window.editor_panel.open("helper.py")
    connect(window)
    window.explorer.main_wanted.emit("main.py")
    assert "main.py" in window.run_button.toolTip()
    QTest.keyClick(window, Qt.Key.Key_F5)
    wait_until(lambda: "hello" in window.terminal.text)
    assert list(hub.modules()) == ["main", "helper"]

    # another file, just this once
    wait_until(window.run_button.isEnabled)
    window.explorer.run_wanted.emit("helper.py")
    wait_until(lambda: list(hub.modules()) == ["helper"])

    window._storage.rename("main.py", "start.py")
    assert window.main_program == "start.py"
    window._storage.delete("start.py")
    assert window.main_program is None and "helper.py" in window.run_button.toolTip()


def test_click_error_of_program(window):
    window._storage.write("main.py", "import lib.arm\n")
    (window._storage.folder / "lib").mkdir()
    window._storage.write("lib/arm.py", "a = 1\n\nb = 1 / 0\n")
    terminal = window.terminal
    terminal.write('Traceback (most recent call last):\r\n  File "lib/arm.py", line 3, in <module>\r\n')
    terminal.write('  File "pybricks/tools.py", line 9, in wait\r\n')
    terminal.flush()
    assert [bool(terminal._links(row)) for row in range(3)] == [False, True, False]
    x = 8 + terminal._cell_width * 10
    point = QPoint(int(x), int(8 + terminal._cell_height * 1.5))
    QTest.mouseClick(terminal.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert window.editor_panel.active == "lib/arm.py"
    assert window.editor_panel.editor.textCursor().selectedText() == "b = 1 / 0"

    # a location that does not fit in one row
    terminal.screen_buffer.resize(20, 10)
    assert sum(bool(terminal._links(row)) for row in range(len(terminal.screen_buffer.lines))) == 2


@pytest.mark.parametrize(
    "word, expected",
    [
        ("go(", ("helper.py", 3, 4)),
        ("spin(1", ("main.py", 6, 4)),
        ("PrimeHub()", "hubs/primehub.html#pybricks.hubs.PrimeHub"),
        ("heading", "hubs/primehub.html#pybricks.hubs.PrimeHub.imu.heading"),
        ("run", "pupdevices/motor.html#pybricks.pupdevices.Motor.run"),
        ("print", "micropython/builtins.html#ubuiltins.print"),
        ("nothing", None),
    ],
)
def test_go_to_definition(window, word, expected):
    window._storage.write("helper.py", "import x\n\ndef go(): pass\n")
    window._storage.write(
        "main.py",
        "from pybricks.hubs import PrimeHub\nfrom pybricks.pupdevices import Motor\n"
        "from helper import go\nhub = PrimeHub()\nleft = Motor(1)\ndef spin(x):\n    left.run(x)\n"
        "go(); spin(1); print(hub.imu.heading()); nothing\n",
    )
    pages = []
    window.editor_panel.docs_wanted.disconnect()
    window.editor_panel.docs_wanted.connect(pages.append)
    window.editor_panel.open("main.py")
    wait_until(lambda: window.engine.status == CompletionStatus.READY, 30)
    editor = window.editor_panel.editor
    cursor = editor.textCursor()
    cursor.setPosition(window.editor_panel.text.rindex(word))
    editor.setTextCursor(cursor)
    editor.ensureCursorVisible()
    point = editor.cursorRect().center() + QPoint(4, 0)
    QTest.mouseClick(editor.viewport(), Qt.MouseButton.LeftButton, CTRL, point)
    if isinstance(expected, tuple):

        def arrived():
            cursor = editor.textCursor()
            place = (window.editor_panel.active, cursor.blockNumber() + 1, cursor.positionInBlock())
            return place == expected

        wait_until(arrived)
    elif expected:
        wait_until(lambda: pages)
        assert pages == [expected]
    else:
        wait_until(lambda: window.toaster.get("definition"))


async def measure(hub):
    for i in range(20):
        hub.print(f"time: {i * 100} speed: {i} angle: {-i}\r\n")
        await asyncio.sleep(0.005)


def test_graph(bluez, window, tmp_path, monkeypatch):
    hub = bluez.add_hub()
    hub.program = measure
    window._storage.write("main.py", "")
    window.editor_panel.open("main.py")
    connect(window)
    window._graph_button.click()
    graph, plot = window.graph, window.graph.plot
    assert graph.isVisible() and not graph._save.isEnabled()

    def run():
        wait_until(window.run_button.isEnabled)
        window.run_program()
        wait_until(lambda: not window.telemetry.rows)
        wait_until(lambda: len(window.telemetry.rows) == 20)

    run()
    wait_until(lambda: list(graph._items) == ["speed", "angle"])
    assert plot.view() == (0, 1.9)
    window._terminal_button.click()
    assert window.terminal.isHidden() and graph.isVisible()

    # the value at the mouse
    area = plot._area().toRect()
    QTest.mouseMove(plot, area.center())
    wait_until(lambda: graph._items["speed"].value in ("9", "10"))
    graph._items["angle"].click()
    assert plot.hidden == {"angle"}
    graph._separate.click()
    plot._set_view(0.5, 1)
    assert plot.view() == (0.5, 1.5)
    window.grab()

    monkeypatch.setattr(window, "_ask_where_to_save", lambda *_: tmp_path / "numbers.csv")
    graph._save.click()
    assert (tmp_path / "numbers.csv").read_text().splitlines()[2] == "0.100,1,-1"
    # each run starts over
    run()
    graph._clear.click()
    wait_until(lambda: not graph._items)
    assert plot.view() == (0, 1)
