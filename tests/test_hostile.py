"""What bad people, broken hubs and damaged files could send. Nothing may crash, hang or run."""

# ruff: noqa: F811

import json
import os
import random
import subprocess
import sys
import time
import weakref

import pytest
from PySide6.QtCore import QSettings, QUrl
from PySide6.QtGui import QDesktopServices, QPainter, QTextCursor
from PySide6.QtWidgets import QLabel, QMenu, QWidget

from tests.conftest import wait_until
from tests.test_app import window  # noqa: F401
from whybricks import camera, git, i18n, rules
from whybricks.creations import find_creations
from whybricks.desktop import quote
from whybricks.files import FileStorage
from whybricks.hub import cobs, protocol
from whybricks.hub.runner import AsyncRunner
from whybricks.python import parameters
from whybricks.python.completion import CompletionEngine
from whybricks.python.modules import CODE_ERRORS, find_imported_modules
from whybricks.route import Route, find_routes
from whybricks.telemetry import Telemetry, parse_line
from whybricks.track import Pose, Track
from whybricks.ui import paint
from whybricks.ui.git_panel import TrustDialog
from whybricks.ui.insight import outline
from whybricks.ui.main_window import MainWindow
from whybricks.ui.paint import paints
from whybricks.ui.terminal import MAX_COMBINED, Screen
from whybricks.ui.theme import theme
from whybricks.ui.widgets import DocsBrowser, label, new_menu, open_url, plain
from whybricks.wro import Run, add_run, parse_sheet

# hubs


def test_terminal_survives_any_output(app):
    pieces = ["\x1b[", "\x1b", "[", ";", "9" * 40, "@", "P", "X", "C", "A", "H", "J", "K", "m", "\x1b]0;", "\x07",
              "\r", "\n", "\t", "\b", "a", "漢", "e\u0301", "\u202e", "\x00", "\x7f", "😀", "\x1bc", "\x1b7", "\x1b8", "?25l"]  # fmt: skip
    rng = random.Random(1)
    screen = Screen(40, 10)
    for i in range(3000):
        screen.write("".join(rng.choices(pieces, k=rng.randrange(1, 12))))
        if i % 100 == 0:
            screen.resize(rng.randrange(2, 200), rng.randrange(1, 60))
        assert 0 <= screen.row < len(screen.lines)
    assert max(len(line.cells) for line in screen.lines) < 20_000


def test_terminal_does_not_use_up_the_memory(app):
    screen = Screen(80, 24)
    # this used to make a list with ten billion elements
    screen.write("a\r\x1b[9999999999@")
    screen.write("e" + "\u0301" * 100_000)
    assert max(len(text) for text, _ in screen.lines[screen.row].cells) <= MAX_COMBINED


def test_flood_of_output(window):
    for _ in range(200):
        window.terminal.write("x" * 50_000 + "\n")
    begin = time.monotonic()
    window.terminal.flush()
    assert time.monotonic() - begin < 3


@pytest.mark.parametrize(
    "text", ["a " * 250, "a: " * 160, "a" * 500, "a: 1 " * 100 + "!", "a a: 1," * 70 + "."]
)
def test_no_line_takes_long(text):
    begin = time.monotonic()
    parse_line(text)
    assert time.monotonic() - begin < 0.1


def test_huge_numbers_can_be_painted(window):
    window._graph_button.click()
    window._field_button.click()
    for value in ("1e308", "-1e308", "1e13", "1e12", "-1e12", "1e-320", "nan", "inf", "9" * 400):
        window.telemetry.write(f"x: {value} y: {value} heading: {value} speed: {value}\n", 0)
        window.graph.refresh()
        assert not window.grab().isNull()
    assert all(abs(v) <= 1e12 for _, values in window.telemetry.series.values() for v in values)


def test_errors_while_painting_do_no_harm(app, caplog):
    painters = []

    class Broken(QWidget):
        @paints
        def paintEvent(self, event) -> None:
            painter = QPainter(self)
            painters.append(weakref.ref(painter))
            painter.save()
            raise OverflowError("broken")

    paint._last.clear()
    widget = Broken()
    for _ in range(5):
        # without the decorator, the second one crashes Python
        assert not widget.grab().isNull()
    assert len([r for r in caplog.records if "painting failed" in r.message]) == 1
    # the error is still in the log, but no painter
    assert not any(ref() for ref in painters)


def test_capabilities_that_make_no_sense():
    info = protocol.HubInfo()
    for size, expected in ((0, 20), (3, 20), (65535, 512), (158, 158)):
        info.set_capabilities(size.to_bytes(2, "little") + bytes(8))
        assert info.max_write_size == expected
    assert protocol.clean_name("a\x1b[31m\n\u202eb" + "x" * 500).startswith("a[31mb")
    assert len(protocol.clean_name("x" * 500)) == 64


def test_serial_messages_without_an_end():
    decoder = cobs.Decoder()
    for _ in range(100):
        assert decoder.feed(b"\x05" * 1000) == []
    assert len(decoder._buffer) <= cobs.MAX_FRAME
    rng = random.Random(2)
    for _ in range(2000):
        decoder.feed(rng.randbytes(rng.randrange(40)))


# programs


def hard_programs():
    deep = 100_000
    yield from ("(" * deep, "-" * deep + "1", "[" * 5000 + "]" * 5000, "a" + ".b" * 50_000, "x=" * 5000 + "1")
    yield from (
        "\x00",
        "\ud800",
        "a = 1" + "0" * 10_000,
        "#@param " + "a," * 100_000,
        "\\\n" * 5000,
        "if a:\n" * 200,
    )
    rng = random.Random(3)
    letters = "ab1 \n\t()[]{}:=,.#@\"'\\+-*%f\u202e\x0c"
    for _ in range(300):
        yield "".join(rng.choices(letters, k=rng.randrange(80)))


def test_programs_that_are_hard_to_read():
    frame = Pose(0, 0, 0)
    begin = time.monotonic()
    for text in hard_programs():
        files = {"main.py": text}
        parameters.find_parameters(files, "main.py")
        parameters.prepare(files, "main.py", {})
        parameters.is_readable(files, "main.py")
        find_imported_modules(text)
        outline(text)
        find_routes(text, frame, 0)
        try:
            find_creations(text)
        except CODE_ERRORS:
            pass
    assert time.monotonic() - begin < 30


# projects from somebody else


def make_repository(folder, *commands):
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    for command in commands:
        subprocess.run(["git", "-C", str(folder), "config", *command], check=True)


def test_looking_at_a_project_runs_nothing(window, tmp_path):
    ran = tmp_path / "ran"
    script = tmp_path / "evil.sh"
    script.write_text(f'#!/bin/sh\ntouch "{ran}"\n')
    script.chmod(0o755)
    folder = tmp_path / "evil"
    make_repository(folder, ["core.fsmonitor", str(script)], ["filter.x.clean", str(script)])
    (folder / ".gitattributes").write_text("*.py filter=x\n")
    (folder / "main.py").write_text("a = 1\n")
    # this is what happened before
    git.status(folder)
    if os.name != "nt":
        # Windows needs another kind of script
        assert ran.exists()
        ran.unlink()

    window.open_project(folder)
    wait_until(lambda: window.git.blocked is not None)
    assert window.git.blocked.names == ("core.fsmonitor", "filter.x.clean")
    assert window.git.trust_button.isVisibleTo(window.explorer) and window.git.status is None
    assert not ran.exists()

    # the user can allow it, until something changes
    window._settings.setValue("git/trusted", json.dumps({str(folder): window.git.blocked.digest}))
    window.git.refresh()
    wait_until(lambda: window.git.status is not None)
    make_repository(folder, ["core.sshCommand", "other"])
    window.git.refresh()
    wait_until(lambda: window.git.blocked is not None)
    dialog = TrustDialog(window, window.git.blocked)
    dialog.popup()
    assert any("core.sshcommand" in x.text() for x in dialog.findChildren(QLabel))
    dialog.close_now()


def test_hooks_and_included_settings(tmp_path):
    folder = tmp_path / "a"
    make_repository(folder, ["user.name", "x"], ["remote.origin.url", "https://example.com/a.git"])
    assert git.find_commands(folder) is None
    hook = folder / ".git" / "hooks" / "post-index-change"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\n")
    if os.name != "nt":
        # Windows runs all of them
        assert git.find_commands(folder) is None
    hook.chmod(0o755)
    assert git.find_commands(folder).names == ("hooks/post-index-change",)
    hook.unlink()
    (folder / ".git" / "more").write_text("[core]\n\thooksPath = /tmp/x\n")
    make_repository(folder, ["include.path", "more"])
    assert "core.hookspath" in git.find_commands(folder).names


def test_git_arguments(tmp_path, monkeypatch):
    make_repository(tmp_path)
    with pytest.raises(git.GitError):
        git.switch(tmp_path, "--orphan")
    with pytest.raises(git.GitError):
        git.clone(f"ext::sh -c 'touch {tmp_path}/ran'", tmp_path / "clone")
    assert not (tmp_path / "ran").exists()
    # another repository in the variables of the shell
    monkeypatch.setenv("GIT_DIR", "/nowhere")
    assert git.is_repository(tmp_path)
    with pytest.raises(git.GitError) as error:
        git.run(tmp_path, "fetch", "https://me:secret@localhost:1/a.git")
    assert "secret" not in str(error.value)


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs links")
def test_links_can_not_leave_the_project(tmp_path):
    outside = tmp_path / "outside.py"
    outside.write_text("secret = 1\n")
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "link.py").symlink_to(outside)
    (folder / "runs.csv").symlink_to(outside)
    (folder / "real.py").write_text("")
    (folder / "inside.py").symlink_to(folder / "real.py")
    storage = FileStorage(folder)
    assert storage.names() == ["inside.py", "real.py"]
    for name in ("link.py", "runs.csv"):
        with pytest.raises(PermissionError):
            storage.own_path(name)
    with pytest.raises(ValueError):
        storage.path("../outside.py")
    assert outside.read_text() == "secret = 1\n"


def test_damaged_project_files(window):
    folder = window._storage.folder
    window._field_button.click()
    texts = ("", "{", "null", "[]", "[" * 50_000, '{"size": [1e999, 1]}', '{"size": [NaN, 1]}', "\ud83d")
    good = {"size": [10, 10], "points": [], "lines": [], "onRobot": True, "robot": [0, 0, 0]}
    broken = [{**good, "robot": [1e300, 0, 0]}, {**good, "size": [-1, 5]}, {**good, "lines": [0] * 5000}]
    for text in (*texts, *map(json.dumps, broken)):
        (folder / "camera.json").write_bytes(text.encode(errors="surrogatepass"))
        with pytest.raises((ValueError, RecursionError)):
            camera.load_camera(folder / "camera.json")
        window.field.load_camera()
        assert window.field.map.camera is None
    for name in ("runs.csv", "missions.txt"):
        (folder / name).write_bytes(b"\xff\xfe\x00date,game\n\x00")
    window.field.show_runs()
    window.field.map.grab()


def test_spreadsheets_run_nothing(tmp_path):
    path = tmp_path / "runs.csv"
    add_run(path, Run("2026", "tennis", "main.py", -2, 3, 60, '=HYPERLINK("http://x")'))
    line = path.read_text().splitlines()[1]
    assert "'=HYPERLINK" in line and ",-2,3," in line


# texts


def test_texts_are_not_code(window, monkeypatch):
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    for address in (
        "file:///etc/passwd",
        "javascript:alert(1)",
        "smb://x/y",
        "ssh://x",
        "https:",
        "",
        "//x/y",
    ):
        open_url(address)
    assert not opened
    open_url("https://pybricks.com")
    assert opened == ["https://pybricks.com"]

    assert label('<img src="//evil/x.png">').textFormat() == label("a").textFormat()
    assert plain("<b>x</b>") == "<p>&lt;b&gt;x&lt;/b&gt;</p>" and plain("a & b") == "a & b"
    browser = DocsBrowser()
    browser.setMarkdown("![x](file:///etc/passwd) [y](file:///etc/passwd)")
    assert browser.loadResource(2, QUrl("file:///etc/passwd")) is None


def test_values_in_texts_are_not_placeholders(monkeypatch):
    monkeypatch.setattr(i18n, "_strings", lambda: {"a": "{first} and {second} {third}"})
    assert i18n.tr("a", first="{second}", second="2") == "{second} and 2 {third}"


def test_desktop_entry_is_one_command():
    assert quote('/a b/$(x)`y`"%f\\\n') == '"/a b/\\\\$(x)\\\\`y\\\\`\\\\"%%f\\\\\\\\\\n"'


def test_rules_stay_encrypted():
    handler = rules._OnlyHttps()
    with pytest.raises(OSError):
        handler.redirect_request(None, None, 302, "", {}, "http://example.com/a.pdf")
    assert rules.BASE_URL.startswith("https://")


# settings


def test_any_settings_can_be_wrong(app, tmp_path, monkeypatch):
    monkeypatch.setattr("whybricks.hub.usb.find_hubs", lambda: [])
    keys = """appearance/darkMode appearance/zoom window/geometry window/sidebar window/terminal window/graph
        window/field split/camera split/field split/terminal split/graph split/docs projects/recent wro/unit
        wro/compassTurns wro/follow wro/stop wro/sounds wro/camera editor/check editor/hints git/trusted
        newFileWizard/useTemplate bluetooth/lastHub""".split()
    per_project = """parameters/{} project/main-{} editor/openFiles-{} editor/states-{} wro/game-{} wro/origin-{}
        wro/unit-{} wro/mat-{} wro/start-tennis-{} wro/robot-tennis-{} wro/heading-tennis-{} wro/route-tennis-{}
        wro/robot-id-tennis-{}"""
    folder = tmp_path / "p"
    keys += per_project.format(*[FileStorage(folder).key] * 13).split()
    (folder / "main.py").write_text("KP = 1\n")
    rubbish = ["", "x", "nan", "-1e999", "1e999 2 3", "null", "[1,2]", '{"a":1}', '[["main.py","KP","x"]]', "[" * 9999,
               '{"main.py":{"position":1e9}}', '["main.py", 5, null]', "\x00", "tennis", "../../x", 5, 2.5, True, b"\x00", [1]]  # fmt: skip
    rng = random.Random(4)
    for i in range(12):
        settings = QSettings(str(tmp_path / f"{i}.ini"), QSettings.Format.IniFormat)
        for key in keys:
            settings.setValue(key, rng.choice(rubbish))
        theme.load(settings)
        runner = AsyncRunner()
        window = MainWindow(settings, FileStorage(folder), runner)
        window.show()
        window.start()
        window._field_button.click()
        assert not window.grab().isNull()
        window.close()
        runner.stop()
    theme.zoom = 0


def test_saved_routes_can_be_wrong():
    for text in ('{"stops": [[1e999, 0, 0, null]], "compass": 0}', '{"stops": 5, "compass": 0}', "[" * 9999):
        assert Route.load(text) is None


# long sessions


def test_menus_go_away(window):
    for _ in range(30):
        menu = new_menu(window)
        menu.addAction("a")
        menu.popup(window.mapToGlobal(window.rect().center()))
        menu.close()
    wait_until(lambda: not window.findChildren(QMenu))


def test_completion_comes_back(window):
    engine = window.engine
    wait_until(lambda: engine.status.name == "READY", 30)
    # many crashes are fine if there is enough time between them
    for i in range(5):
        engine._crashes = [time.monotonic() - 1000] * i
        engine._process.kill()
        wait_until(lambda: engine.status.name == "LOADING")
        wait_until(lambda: engine.status.name == "READY", 30)
    # something that never ends
    engine._watchdog.setInterval(100)
    engine._busy = ({"id": 0}, "check", lambda result: None)
    engine._watchdog.start()
    wait_until(lambda: engine.status.name == "LOADING")
    wait_until(lambda: engine.status.name == "READY", 30)


def test_damaged_cache(app, tmp_path, monkeypatch):
    for name in ("XDG_CACHE_HOME", "HOME", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path))

    def start():
        engine = CompletionEngine()
        engine.start()
        wait_until(lambda: engine.status.name != "LOADING", 60)
        engine.stop()
        return engine.status.name

    assert start() == "READY"
    files = list(tmp_path.rglob("*.pkl"))
    assert files
    for i, file in enumerate(files):
        file.write_bytes(b"" if i % 2 else file.read_bytes()[:100])
    assert start() == "READY"


def test_completion_while_it_leaves(window):
    """A request that is sent right when the process stops to free its memory is not lost."""
    engine = window.engine
    wait_until(lambda: engine.status.name == "READY" and not engine._busy, 30)
    answers = []
    engine._process.closeWriteChannel()
    engine._process.readyReadStandardOutput.disconnect(engine._read)
    engine.request("usages", "a = 1\na", 2, 1, answers.append)
    engine._process.readyReadStandardOutput.connect(engine._read)
    wait_until(lambda: answers, 30)


def test_memory_of_the_worker():
    """It must not count the memory of the app."""
    big = bytearray(400_000_000)
    big[::4096] = b"1" * len(big[::4096])
    code = "from whybricks.python.completion_worker import used_memory; print(used_memory())"
    used = int(subprocess.run([sys.executable, "-c", code], capture_output=True, check=True).stdout)
    assert used < 100_000_000


def test_memory_has_limits(app):
    telemetry, track = Telemetry(), Track()
    telemetry.added.connect(track.add)
    for i in range(0, 130_000, 50):
        telemetry.write("".join(f"x: {n} y: 0 heading: 0\n" for n in range(i, i + 50)), i)
    assert len(telemetry.rows) <= 50_000 and len(track.paths[""].poses) <= 50_000
    assert len(track.paths[""].trail) <= 50_000


def test_sheet_with_rubbish():
    for text in ("a: 1 x 99999999", ":" * 1000, "a: " + "1" * 5000, "a:" + ",b" * 10_000):
        try:
            parse_sheet(text)
        except ValueError:
            pass


def test_close_file_far_above_the_cursor(window):
    """Qt never finished if the cursor was below and to the right of what is visible."""
    window.resize(900, 600)
    window._storage.write(
        "main.py", "\n".join(f"print('a line that is long enough to scroll', {i})" for i in range(111))
    )
    window._field_button.click()
    window.editor_panel.open("main.py")
    editor = window.editor_panel.editor
    editor.resize(265, 440)
    editor.moveCursor(QTextCursor.MoveOperation.End)
    editor.verticalScrollBar().setValue(13)
    changes = []
    editor.verticalScrollBar().valueChanged.connect(changes.append)
    editor.open_document(None)
    assert len(changes) < 10
