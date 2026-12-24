"""What happens when people make mistakes, change their mind or are offline."""

# ruff: noqa: F811

from contextlib import contextmanager
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from tests.conftest import wait_until
from tests.fake_bluez import forever
from tests.test_app import connect, window  # noqa: F401
from tests.test_tools import make_pdf, run, stop
from whybricks import files, rules
from whybricks.creations import find_creations
from whybricks.hub.session import Runtime
from whybricks.i18n import tr
from whybricks.ui.camera_dialog import CameraDialog
from whybricks.ui.creation_dialogs import PictureDialog, TuneDialog
from whybricks.ui.widgets import Dialog
from whybricks.ui.wro_dialogs import RunsDialog, SheetDialog
from whybricks.wro import Game, Run, add_run, load_runs


@contextmanager
def steps(window, *actions):
    """Does one thing after the other, with the dialog that is on top at that time."""
    left, errors = list(actions), []

    def step():
        # a dialog can open another one, which has to go on here
        if left or errors:
            QTimer.singleShot(30, window, step)
        dialogs = [d for d in window.findChildren(Dialog) if d.isVisible()]
        if not dialogs or not (left or errors):
            return
        try:
            if errors:
                raise errors[0]
            left.pop(0)(dialogs[-1])
        except Exception as e:
            # or the dialog would stay open forever
            errors[:] = [e]
            for dialog in dialogs:
                dialog.close_now()

    QTimer.singleShot(30, window, step)
    QTimer.singleShot(5000, window, lambda: [d.close_now() for d in window.findChildren(Dialog)])
    yield
    if errors:
        raise errors.pop()
    assert not left


def press(text):
    def action(dialog):
        next(b for b in dialog.findChildren(QPushButton) if b.text() == tr(text)).click()

    return action


def draw(dialog):
    dialog._grid._set(0, 0, 100)


def click_outside(dialog):
    QTest.mouseClick(dialog, Qt.MouseButton.LeftButton, pos=QPoint(2, 2))
    assert dialog.isVisible()


def open_program(window, text, name="main.py"):
    window._storage.write(name, text)
    window.editor_panel.open(name)


def test_drawing_is_not_lost_by_accident(window):
    open_program(window, "")
    escape = lambda dialog: QTest.keyClick(dialog, Qt.Key.Key_Escape)  # noqa: E731
    # without changes, it just closes
    with steps(window, escape):
        window.make_creation(PictureDialog)
    with steps(
        window, draw, click_outside, escape, press("dialog.keepButton"), lambda dialog: dialog._finish()
    ):
        window.make_creation(PictureDialog)
    assert list(find_creations(window.editor_panel.text)) == ["PICTURE"]
    # with the cursor somewhere else, the next one does not replace the first
    window.editor_panel.editor.goto_line(window.editor_panel.editor.blockCount())
    with steps(window, lambda d: d._finish()):
        window.make_creation(PictureDialog)
    assert list(find_creations(window.editor_panel.text)) == ["PICTURE_2", "PICTURE"]
    before = window.editor_panel.text
    with steps(window, draw, escape, press("dialog.discardButton")):
        window.make_creation(PictureDialog)
    assert window.editor_panel.text == before


def test_closing_the_app_does_not_ask(window):
    open_program(window, "")
    with steps(window, draw, lambda _: window.close()):
        window.make_creation(PictureDialog)
    assert not window.isVisible()


@pytest.mark.parametrize("name", ["hub", "wait", "step", "i", "for", "2x", ""])
def test_names_that_would_break_the_program(window, name):
    text = "from pybricks.tools import wait\nhub = 1\ndef step():\n    pass\nfor i in range(3):\n    pass\n"
    open_program(window, text)

    def check(dialog):
        dialog.name.setText(name)
        assert not dialog._accept.isEnabled()
        dialog._finish()
        assert dialog.isVisible()
        dialog.close_now()

    with steps(window, check):
        window.make_creation(PictureDialog)
    assert window.editor_panel.text == text


def test_melody_without_a_program(window):
    def compose(dialog):
        assert not dialog._accept.isEnabled()
        dialog.open_creation(dialog._examples()["Done"]())
        assert dialog._accept.text() == tr("creation.copy")
        dialog._accept.click()

    with steps(window, compose):
        window.make_creation(TuneDialog)
    assert QApplication.clipboard().text().startswith("MELODY = [")


def test_video(window, monkeypatch, tmp_path):
    open_program(window, "")
    video = Path(__file__).with_name("video.avi")
    broken = tmp_path / "broken.mp4"
    broken.write_text("not a video")

    def read(dialog):
        dialog.read_video(broken)
        wait_until(lambda: dialog._note.text() == tr("picture.video.failed"))
        # another one while the first is not done
        dialog.read_video(video)
        dialog.read_video(video)
        wait_until(lambda: len(dialog._frames) > 1, 20)
        assert dialog._timer.isActive() and dialog.has_changes and dialog._note.isHidden()
        # it can be changed like any other picture
        dialog._remove_frame()
        dialog._finish()

    # reading takes longer than the other steps
    QTimer.singleShot(30, window, lambda: read(window.findChildren(PictureDialog)[0]))
    window.make_creation(PictureDialog)
    video = find_creations(window.editor_panel.text)["VIDEO"].creation
    # 1.5 seconds. Slow computers can miss the last pictures.
    assert 8 <= len(video.frames) <= 14
    levels = {level for frame in video.frames for row in frame for level in row}
    assert len(levels) > 20 and min(levels) < 5 and max(levels) == 100


def test_long_video(window, monkeypatch):
    monkeypatch.setattr("whybricks.ui.video.MAX_FRAMES", 5)
    open_program(window, "")

    def read(dialog):
        dialog.read_video(Path(__file__).with_name("video.avi"))
        wait_until(lambda: len(dialog._frames) > 1, 20)
        assert len(dialog._frames) == 5 and "first" in dialog._note.text()
        dialog.close_now()

    QTimer.singleShot(30, window, lambda: read(window.findChildren(PictureDialog)[0]))
    window.make_creation(PictureDialog)
    assert not window.editor_panel.text


def test_creation_in_a_program_with_a_mistake(window):
    open_program(window, "a b")
    window.make_creation(PictureDialog)
    assert window.toaster.get("creation")
    assert not window.findChildren(PictureDialog)


def test_camera_leaves_other_code_alone(window):
    text = "CAMERA = 5\n"
    open_program(window, text)

    def match(dialog: CameraDialog):
        # nothing useful on the clipboard
        QApplication.clipboard().setText("text")
        dialog._paste()
        assert tr("camera.notAPicture") == dialog._readout.text()
        picture = QImage(200, 100, QImage.Format.Format_RGB32)
        dialog.set_picture(picture)
        for x, y in ((0, 0), (100, 50), (200, 100), (150, 75)):
            dialog._picture.pressed.emit(QPointF(x, y))
            dialog._map.pressed.emit(QPointF(1000 + x, 500 + y))
        # all on one line
        assert not dialog._save.isEnabled() and dialog._message.text() == tr("camera.badPoints")
        dialog._move(0, 1, QPointF(190, 10))
        dialog._move(1, 1, QPointF(1190, 510))
        dialog._move(0, 3, QPointF(10, 90))
        dialog._move(1, 3, QPointF(1010, 590))
        assert dialog._save.isEnabled() and dialog.has_changes
        dialog._put.click()

    with steps(window, match):
        window.map_camera()
    assert window.editor_panel.text == text
    assert "camera_to_field" in QApplication.clipboard().text()

    # the picture was replaced by one with another size, so the points mean nothing
    QImage(50, 50, QImage.Format.Format_RGB32).save(str(window._storage.folder / "camera.png"))

    def check(dialog: CameraDialog):
        assert not dialog._pairs and dialog._message.text() == tr("camera.step.picture")
        dialog.reject()

    with steps(window, check):
        window.map_camera()


def test_changed_parameters_are_kept(bluez, window, tmp_path):
    hub = bluez.add_hub()
    hub.program = forever
    connect(window)
    text = "from pybricks.tools import wait\nKP = 2.5\nSPEED = 100\nwait(1)\n"
    open_program(window, text)
    window.parameters_button.click()
    panel = window.parameters_panel
    wait_until(lambda: len(panel.rows) == 2)
    panel.rows[0].field.step(1)
    assert panel.values == {("main.py", "KP"): 2.6}

    # while somebody types something that is not finished
    window.editor_panel.editor.replace_all(text + "print(")
    window._update_parameters()
    assert len(panel.rows) == 2 and panel.values
    window.editor_panel.editor.replace_all(text)

    # another program, and back
    open_program(window, "KP = 1\n", "other.py")
    window._update_parameters()
    assert [r.parameter.value for r in panel.rows] == [1] and not panel._save.isEnabled()
    window.editor_panel.open("main.py")
    window._update_parameters()
    assert panel.rows[0].field.value == 2.6

    # another project, and back
    here = window._storage.folder
    window.open_project(tmp_path / "second")
    assert not panel.values
    window.open_project(here)
    assert panel.values == {("main.py", "KP"): 2.6}

    # with typed text that is not confirmed, and the panel closed
    window._update_parameters()
    panel.rows[1].field.setText("150")
    window.explorer_button.click()
    wait_until(window.run_button.isEnabled)
    window.run_program()
    toast = window.toaster.get("parameters")
    assert any("KP, SPEED" in label.text() for label in toast.findChildren(QLabel))
    assert panel.values == {("main.py", "KP"): 2.6, ("main.py", "SPEED"): 150}
    wait_until(lambda: panel.is_live)
    panel.undo()
    assert not panel.values and window.editor_panel.text == text
    stop(window)


def test_match_is_not_interrupted(bluez, window):
    hub = bluez.add_hub()
    hub.program = forever
    connect(window)
    window._field_button.click()
    field = window.field
    run(window)
    wait_until(lambda: field.clock.is_running)
    begin = field.clock._begin
    assert not field._draw_button.isEnabled() and not field._game_button.isEnabled()
    # the hub is gone, but the match is not
    window.session.disconnect_hub()
    wait_until(lambda: window.session.runtime == Runtime.DISCONNECTED)
    assert field.clock.is_running and field.clock._begin == begin
    field._start_button.click()
    assert field._draw_button.isEnabled()


def test_offline(window, monkeypatch, tmp_path):
    calls = []

    def fail(*_):
        calls.append(1)
        raise OSError("offline")

    monkeypatch.setattr(rules, "download_mat", fail)
    monkeypatch.setattr(rules, "download_rules", fail)
    field = window.field
    field.set_game(Game.SENIOR)
    field.load()
    # nobody looks at it, so there is nothing to complain about
    QTest.qWait(50)
    assert not calls
    window._field_button.click()
    wait_until(lambda: "Couldn" in field._info.text())
    assert not window.toaster.toasts
    monkeypatch.setattr(rules, "download_mat", lambda name: write_mat(tmp_path / "mat.png"))
    field._info.linkActivated.emit("retry")
    wait_until(lambda: not field.map.mat.isNull())
    assert "Couldn" not in field._info.text()

    # rules that are there stay readable if the update fails
    folder = rules._folder() / "2026"
    folder.mkdir(parents=True)
    (folder / f"{rules.RULES['tennis']}.pdf").write_bytes(make_pdf())
    window._show_rules("tennis")
    assert window.docs._rules.isVisible()
    window.docs._update_rules()
    wait_until(lambda: window.toaster.get("rules"))
    assert window.docs._rules.isVisible()
    window.docs._search.setText("nothing")
    window.docs._find_next()
    assert window.docs._search.property("invalid")

    # a file that is broken
    (folder / f"{rules.RULES['mission']}.pdf").write_bytes(b"%PDF")
    window.docs.open_rules("mission")
    assert tr("docs.wro.broken") in window.docs._message.text()


def write_mat(path):
    picture = QImage(20, 10, QImage.Format.Format_RGB32)
    picture.save(str(path))
    return path


def test_robot_outside_of_the_field(window):
    window._field_button.click()
    window.telemetry.write("x: 9000 y: 0 heading: 0\n", 0)
    assert window.field._info.text() == tr("field.lost", unit="mm")
    window.telemetry.write("x: 100 y: 0 heading: 0\n", 0)
    assert not window.field._info_area.isVisible()


def test_missions_with_mistakes(window):
    field = window.field
    field.set_game(Game.EMPTY)
    path = window._storage.folder / "missions.txt"
    path.write_text("Tower\n")
    # it opens the text, to fix it there
    with steps(window, lambda d: isinstance(d, SheetDialog) and d.close_now()):
        field.enter_score()
    assert path.read_text() == "Tower\n"
    before = field.clock.length
    with steps(window, lambda d: d.close_now()):
        field.draw()
    assert not field._order and field.clock.length == before
    # the dialog says what is wrong, which is enough
    assert not window.toaster.toasts


def test_delete_a_run(window):
    path = window._storage.folder / "runs.csv"
    runs = [Run(f"2026-12-23 10:0{i}", "tennis", "main.py", i, 3, 80, "") for i in range(3)]
    for r in runs:
        add_run(path, r)
    window.field.show_runs()
    dialog = next(d for d in window.findChildren(RunsDialog) if d.isVisible())
    assert not dialog._delete.isEnabled()
    dialog.table.setCurrentItem(dialog.table.topLevelItem(0))
    dialog._delete.click()
    assert load_runs(path) == runs[:2]


def test_first_steps(window):
    welcome = window.editor_panel.welcome
    assert welcome.isVisible()
    welcome.field_wanted.emit()
    # it only opens, and does not close it again
    welcome.field_wanted.emit()
    assert window.field.isVisible()
    window.resize(640, 480)
    window.grab()


def test_saving_while_something_reads_the_file(tmp_path, monkeypatch):
    """Windows says no then, but only for a moment."""
    left = [2]
    commit = files.QSaveFile.commit

    class Busy(files.QSaveFile):
        def commit(self):
            left[0] -= 1
            if left[0] >= 0:
                self.cancelWriting()
            return commit(self)

    monkeypatch.setattr(files, "QSaveFile", Busy)
    monkeypatch.setattr(files, "SAVE_AGAIN", (0.01, 0.01))
    storage = files.FileStorage(tmp_path)
    storage.write("main.py", "x = 1")
    assert (tmp_path / "main.py").read_text() == "x = 1"
    left[0] = 5
    with pytest.raises(OSError):
        storage.write("main.py", "x = 2")
    assert (tmp_path / "main.py").read_text() == "x = 1"
    # trying again is not skipped
    left[0] = 0
    storage.write("main.py", "x = 2")
    assert (tmp_path / "main.py").read_text() == "x = 2"
