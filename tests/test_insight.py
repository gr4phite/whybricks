"""Mistakes, names of parameters, completion and finding things, with the real analysis."""

# ruff: noqa: F811

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest

from tests.conftest import wait_until
from tests.test_app import in_dialog, window  # noqa: F401
from whybricks.python.completion import CompletionStatus
from whybricks.python.imports import add_import, remove_import
from whybricks.ui import insight
from whybricks.ui.dialogs import TextDialog
from whybricks.ui.editor_tools import match_score, matched_letters
from whybricks.ui.insight import fix_title, outline

START = "from pybricks.robotics import DriveBase\nrobot = DriveBase(1, 2, 56, 114)\n"


@pytest.fixture
def panel(window, monkeypatch):
    monkeypatch.setattr(insight, "GRACE", 150)
    window._storage.write("arm.py", "ARM_SPEED = 700\ndef lift(height, speed):\n    pass\n")
    window._storage.write("main.py", START)
    window.editor_panel.open("main.py")
    wait_until(lambda: window.engine.status == CompletionStatus.READY, 30)
    return window.editor_panel


def set_text(panel, text):
    """Like typing it. The cursor is at the |."""
    before, _, after = text.partition("|")
    panel.editor.replace_all(before + after)
    cursor = panel.editor.textCursor()
    cursor.setPosition(len(before))
    panel.editor.setTextCursor(cursor)


def hints(panel):
    return [text for _, text, _ in panel.editor._hints]


def apply_edit(text, edit):
    start, end, new = edit
    return text[:start] + new + text[end:]


@pytest.mark.parametrize(
    "before, after",
    [
        ("", "from m import x\n"),
        ("a = 1\n", "from m import x\n\na = 1\n"),
        ('"""Doc"""\n\na = 1\n', '"""Doc"""\nfrom m import x\n\na = 1\n'),
        ("from m import y\n", "from m import y, x\n"),
        ("from m import y  # why\n", "from m import y, x  # why\n"),
        ("from m import (y)\n", "from m import (y, x)\n"),
        ("from m import (\n    y,\n)\n", "from m import (\n    y,\n    x,\n)\n"),
        ("from m import (\n    y\n)\n", "from m import (\n    y,\n    x,\n)\n"),
        (
            "import n\nfrom k import (\n    j\n)\nf(",
            "import n\nfrom k import (\n    j\n)\nfrom m import x\nf(",
        ),
    ],
)
def test_add_import(before, after):
    assert apply_edit(before, add_import(before, "m", "x")) == after
    assert add_import(after, "m", "x") is None


@pytest.mark.parametrize(
    "before, after",
    [
        ("from m import x\na\n", "a\n"),
        ("from m import x, y\n", "from m import y\n"),
        ("from m import y, x\n", "from m import y\n"),
        ("from m import y, z as x, w\n", "from m import y, w\n"),
        ("import x\n", ""),
    ],
)
def test_remove_import(before, after):
    assert apply_edit(before, remove_import(before, "x")) == after


def test_scores():
    def score(pattern, label, **values):
        return match_score(pattern, {"label": label, "kind": 1, **values})

    assert score("sw", "StopWatch") < score("sw", "answer")
    assert score("da", "drive_angle") < 2
    assert score("st", "straight") < score("st", "StopWatch", module="pybricks.tools")
    assert score("a", "Port.A", best=True) < score("a", "abs")
    assert score("xyz", "Port.A", best=True) is None
    assert matched_letters("sw", "StopWatch") == {0, 4}


def test_outline():
    text = "A = 1\nclass Arm:\n    def lift(self):\n        pass\n\nasync def main():\n    pass\n"
    assert [(n, line) for n, line, _ in outline(text)] == [
        ("A", 1),
        ("Arm", 2),
        ("Arm.lift()", 3),
        ("main()", 6),
    ]
    assert outline("a b") == []


def test_parameter_names(panel):
    # also right after the file was opened
    wait_until(lambda: hints(panel) == ["left_motor:", "right_motor:", "wheel_diameter:", "axle_track:"])
    set_text(panel, START + "robot.arc(100, 90)\nrobot.straight(speed)\nwait(10)|")
    wait_until(lambda: hints(panel)[-2:] == ["radius:", "angle:"])
    # they make space, but are not in the text
    cursor = panel.editor._hints[0][0]
    with_space = panel.editor.cursorRect(cursor).left()
    panel.window().grab()
    text = panel.text

    # something unfinished does not make everything jump
    set_text(panel, text + "\nprint(|")
    QTest.qWait(600)
    assert len(hints(panel)) == 6
    panel.window().settings_panel.hints.click()
    wait_until(lambda: not hints(panel))
    cursor = QTextCursor(panel.editor.document().findBlockByNumber(1))
    cursor.setPosition(cursor.position() + START.split("\n")[1].index("1,"))
    assert panel.editor.cursorRect(cursor).left() < with_space


def test_mistakes(panel, window):
    set_text(panel, START + "robto.turn(90)\nwait(10)\n|")
    # not at once, to not get in the way
    assert not panel.editor.problems
    wait_until(lambda: len(panel.editor.problems) == 2)
    assert not window.status_bar._problems.isHidden()
    first, second = panel.editor.problems
    assert first.cursor.selectedText() == "robto" and fix_title(first.fixes[0]) == "Change to robot"
    panel.insight.apply(first, first.fixes[0])
    assert "robot.turn(90)" in panel.text
    wait_until(lambda: len(panel.editor.problems) == 1)
    QTest.keyClick(panel.editor, Qt.Key.Key_F2)
    assert panel.insight._popup.isVisible() and panel.editor.textCursor().blockNumber() == 3
    panel.insight._fix_from_popup(0)
    assert "from pybricks.tools import wait\n" in panel.text
    wait_until(lambda: not panel.editor.problems and window.status_bar._problems.isHidden())
    # it is one step to undo
    panel.editor.undo()
    assert "import wait" not in panel.text

    set_text(panel, "a = (|")
    wait_until(lambda: panel.editor.problems)
    window.settings_panel.check.click()
    assert not panel.editor.problems
    set_text(panel, "a = ((|")
    QTest.qWait(400)
    assert not panel.editor.problems


def test_modules_that_hubs_do_not_have(panel):
    set_text(panel, "import time\nimport arm\nimport umath\ntime.sleep(1)\narm.lift()\numath.pi\n|")
    wait_until(lambda: panel.editor.problems)
    assert [p.text.split(".")[0] for p in panel.editor.problems] == ["Hubs have no module time"]
    # this works on a computer, but not on hubs
    folder = panel._storage.folder / "lib"
    folder.mkdir()
    (folder / "claw.py").write_text("x = 1\n")
    set_text(panel, "import lib.claw\nprint(lib.claw.x)\n|")
    wait_until(lambda: panel.editor.problems and "from a folder" in panel.editor.problems[0].text)
    set_text(panel, "from lib.claw import x\nprint(x)\n|")
    QTest.qWait(500)
    assert not panel.editor.problems


@pytest.mark.parametrize(
    "before, typed, chosen, after",
    [
        ("", "sw", "StopWatch", "from pybricks.tools import StopWatch\n\nStopWatch(|)"),
        ("Motor(|)", "", "Port.A", "from pybricks.parameters import Port\nMotor(Port.A|)"),
        ("", "lift", "lift", "from arm import lift\n\nlift(|)"),
        ("from pybricks.tools import ", "mult", "multitask", "from pybricks.tools import multitask|"),
        ("", "loo", "loop", "while True:\n    |\n    wait(10)"),
        ("abs(x).", "print", "print", "print(abs(x))|"),
    ],
)
def test_completion(panel, before, typed, chosen, after):
    if "Motor" in before:
        before = "from pybricks.pupdevices import Motor\n" + before
        after = "from pybricks.pupdevices import Motor\n" + after
    set_text(panel, before if "|" in before else before + "|")
    popup = panel._completion
    if typed:
        QTest.keyClicks(panel.editor, typed)
    else:
        panel.editor.completion_wanted.emit(True)
    wait_until(popup.isVisible)
    first = popup._list.item(0).data(Qt.ItemDataRole.UserRole)
    assert first["label"] == chosen
    QTest.keyClick(panel.editor, Qt.Key.Key_Return)
    text, position = panel.text, panel.editor.textCursor().position()
    assert text[:position] + "|" + text[position:] == after
    panel.editor.undo()


def test_rename_in_all_files(panel, window):
    set_text(panel, "from arm import lift, ARM_SPEED\nli|ft(1, 2)\nlift(3, 4)\nprint(ARM_SPEED)\n")
    panel.save()

    def give_name(dialog: TextDialog):
        assert "4 places in 2 files" in dialog._help_text
        dialog.input.setText("ARM_SPEED")
        assert not dialog._accept.isEnabled()
        dialog.input.setText("raise_arm")
        dialog._accept.click()

    in_dialog(window, TextDialog, give_name)
    QTest.keyClick(panel.editor, Qt.Key.Key_F6, Qt.KeyboardModifier.ShiftModifier)
    wait_until(lambda: panel.text.count("raise_arm(") == 2)
    assert "def raise_arm(height" in window._storage.read("arm.py")

    # not possible for things of Pybricks
    set_text(panel, "from pybricks.tools import wait\nwa|it(1)\n")
    panel.rename()
    wait_until(lambda: window.toaster.get("definition"))


def test_find_things(panel, window):
    set_text(panel, "from arm import lift\nli|ft(1, 2)\n")
    panel.find_usages()
    box = panel.quick_input
    wait_until(box.isVisible)
    assert box._list.count() == 3
    QTest.keyClick(box._input, Qt.Key.Key_Return)
    assert panel.active == "arm.py" and panel.editor.textCursor().blockNumber() == 1

    # shift twice
    for _ in range(2):
        QTest.keyClick(panel.editor, Qt.Key.Key_Shift)
    assert box.isVisible()
    QTest.keyClicks(box._input, "main")
    QTest.keyClick(box._input, Qt.Key.Key_Return)
    assert panel.active == "main.py"
    # but not while typing in capitals
    QTest.keyPress(panel.editor, Qt.Key.Key_Shift)
    QTest.keyClick(panel.editor, Qt.Key.Key_A, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyRelease(panel.editor, Qt.Key.Key_Shift)
    QTest.keyClick(panel.editor, Qt.Key.Key_Shift)
    assert not box.isVisible()
    QTest.keyClick(panel.editor, Qt.Key.Key_E, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(box._input, Qt.Key.Key_Return)
    assert panel.active == "arm.py"
