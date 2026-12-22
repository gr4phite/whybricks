import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from whybricks.ui.editor import CodeEditor, make_document
from whybricks.ui.editor_tools import FindBar, fuzzy_score
from whybricks.ui.highlighter import is_code
from whybricks.ui.theme import paint_icon

Key = Qt.Key
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
ALT = Qt.KeyboardModifier.AltModifier


@pytest.fixture
def editor(app):
    result = CodeEditor()
    result.resize(800, 600)
    result.show()
    yield result
    result.close()


def load(editor, text):
    """Opens a text in which | marks the cursor."""
    position = text.index("|") if "|" in text else 0
    editor.open_document(make_document(text.replace("|", "", 1), editor))
    cursor = editor.textCursor()
    cursor.setPosition(position)
    editor.setTextCursor(cursor)


def state(editor):
    text = editor.toPlainText()
    position = editor.textCursor().position()
    return text[:position] + "|" + text[position:]


@pytest.mark.parametrize(
    "before, typed, after",
    [
        ("|", "print(", "print(|)"),
        ("|", "print()", "print()|"),
        ("|", "x = 'a'", "x = 'a'|"),
        ("|", "it's", "it's|"),
        ("# |", "don't (", "# don't (|"),
        ("(|)", ")", "()|"),
        ("|x", "(", "(|x"),
        ("f(|", ")", "f()|"),
    ],
)
def test_typing(editor, before, typed, after):
    load(editor, before)
    QTest.keyClicks(editor, typed)
    assert state(editor) == after


@pytest.mark.parametrize(
    "before, key, mods, after",
    [
        ("while True:|", Key.Key_Return, None, "while True:\n    |"),
        ("    x = 1|", Key.Key_Return, None, "    x = 1\n    |"),
        ("f(|)", Key.Key_Return, None, "f(\n    |\n)"),
        ("x|", Key.Key_Tab, None, "x   |"),
        ("        |x", Key.Key_Backspace, None, "    |x"),
        ("(|)", Key.Key_Backspace, None, "|"),
        ("    |x = 1", Key.Key_Home, None, "|    x = 1"),
        ("    x = 1|", Key.Key_Home, None, "    |x = 1"),
        ("a\nb|\nc", Key.Key_Up, ALT, "b|\na\nc"),
        ("a\nb|\nc", Key.Key_Down, ALT, "a\nc\nb|"),
        ("a\nb|", Key.Key_Up, ALT, "b|\na"),
        ("a|\nb", Key.Key_Down, ALT | SHIFT, "a\na|\nb"),
        ("a\nb|\nc", Key.Key_K, CTRL | SHIFT, "a\n|c"),
        ("a\nb|", Key.Key_K, CTRL | SHIFT, "a|"),
        ("  x|", Key.Key_Slash, CTRL, "  # x|"),
        ("  # x|", Key.Key_Slash, CTRL, "  x|"),
        ("if x:|\n    y", Key.Key_Return, CTRL, "if x:\n    |\n    y"),
        ("x|", Key.Key_BracketRight, CTRL, "    x|"),
        ("    x|", Key.Key_BracketLeft, CTRL, "x|"),
    ],
)
def test_keys(editor, before, key, mods, after):
    load(editor, before)
    QTest.keyClick(editor, key, mods or Qt.KeyboardModifier.NoModifier)
    assert state(editor) == after
    editor.undo()
    assert editor.toPlainText() == before.replace("|", "", 1)


def test_multiple_cursors(editor):
    load(editor, "|speed = 1\nrun(speed)\nspeed_2 = speed")
    QTest.keyClick(editor, Key.Key_D, CTRL)
    QTest.keyClick(editor, Key.Key_D, CTRL)
    QTest.keyClicks(editor, "v")
    assert editor.toPlainText() == "v = 1\nrun(v)\nspeed_2 = speed"
    QTest.keyClick(editor, Key.Key_Left)
    QTest.keyClicks(editor, "(")
    assert editor.toPlainText() == "(v = 1\nrun((v)\nspeed_2 = speed"
    editor.undo()
    editor.undo()
    assert editor.toPlainText().startswith("speed = 1\nrun(speed)")
    QTest.keyClick(editor, Key.Key_Escape)

    load(editor, "|a\nb\nc")
    QTest.keyClick(editor, Key.Key_Down, CTRL | ALT)
    QTest.keyClick(editor, Key.Key_Down, CTRL | ALT)
    QTest.keyClicks(editor, "- ")
    assert editor.toPlainText() == "- a\n- b\n- c"
    QTest.keyClick(editor, Key.Key_Backspace)
    QTest.keyClick(editor, Key.Key_Backspace)
    assert editor.toPlainText() == "a\nb\nc"


def test_comment_several_lines(editor):
    load(editor, "|if x:\n    y\n\nz")
    editor.selectAll()
    QTest.keyClick(editor, Key.Key_Slash, CTRL)
    assert editor.toPlainText() == "# if x:\n#     y\n\n# z"
    QTest.keyClick(editor, Key.Key_Slash, CTRL)
    assert editor.toPlainText() == "if x:\n    y\n\nz"


def test_surround_selection(editor):
    load(editor, "|abc")
    editor.selectAll()
    QTest.keyClicks(editor, "[")
    assert editor.toPlainText() == "[abc]"
    assert editor.textCursor().selectedText() == "abc"


def test_copy_and_cut_line_without_selection(editor):
    load(editor, "a\nb|\nc")
    editor.cut()
    assert QApplication.clipboard().text() == "b\n"
    assert editor.toPlainText() == "a\nc"


def test_folding(editor):
    load(editor, "|def f():\n    if x:\n        y\n\n    z\n\nend")
    block = editor.document().firstBlock()
    assert editor.is_foldable(block)
    editor.toggle_fold(block)
    visible = [b.text() for b, _ in editor.visible_blocks()]
    assert visible == ["def f():", "", "end"]
    editor.goto_line(3)
    assert editor.document().findBlockByNumber(2).isVisible()
    assert editor.textCursor().selectedText() == "        y"


def test_brackets_in_strings_do_not_match(editor):
    load(editor, "f|(')', x)  # )")
    assert editor._matching_brackets() == [1, 8]


def test_is_code(editor):
    text = 'a = "b" + \'c\' # d\n"""\ne\n""" + f'
    load(editor, text)
    for char, expected in (("a", True), ("b", False), ("c", False), ("d", False), ("e", False), ("f", True)):
        position = text.index(char) + (0 if char != "c" else 0)
        assert is_code(editor.document(), position) == expected, char


def test_find_and_replace(editor):
    load(editor, "|😀 a1 A2 a3")
    bar = FindBar(editor, editor)
    bar.open_bar(True)
    bar._find.setText("a")
    assert len(bar._matches) == 3
    assert editor.textCursor().selectedText() == "a"
    bar._options["case"].setChecked(True)
    assert len(bar._matches) == 2
    bar._options["regex"].setChecked(True)
    bar._find.setText(r"a(\d)")
    bar._replace.setText("$1b")
    bar.replace_all()
    assert editor.toPlainText() == "😀 1b A2 3b"
    bar._find.setText("(")
    assert not bar._matches


def test_fuzzy_score():
    names = ["StopIteration", "print", "Port"]
    assert (
        min((n for n in names if fuzzy_score("pri", n) is not None), key=lambda n: fuzzy_score("pri", n))
        == "print"
    )
    assert fuzzy_score("xyz", "print") is None


def test_highlighting_survives_odd_input(editor):
    for text in (
        "'",
        '"""',
        "f'{",
        "f'{x",
        "'\\",
        "f'{{}}'",
        "'''\n'",
        "0x",
        "1.",
        "@",
        "ž = 1",
        "f'{a['b']}'",
        '"\\"',
    ):
        load(editor, "|" + text)
        cursor = QTextCursor(editor.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        is_code(editor.document(), cursor.position())


@pytest.mark.parametrize("ratio, pixel", [(1, 1), (1.25, 1), (1.5, 2), (2, 2)])
def test_icons_are_sharp(app, ratio, pixel):
    """Also in a widget that is not in the corner of the window."""

    class Icon(QWidget):
        def paintEvent(self, event):
            paint_icon(QPainter(self), "stop", QRectF(4, 4, 16, 16), "#ff0000")

    window = QWidget()
    window.setStyleSheet("background: white")
    child = Icon(window)
    child.setGeometry(33, 17, 24, 24)
    image = QImage(round(80 * ratio), round(80 * ratio), QImage.Format.Format_RGB32)
    image.setDevicePixelRatio(ratio)
    image.fill(QColor("white"))
    window.resize(80, 80)
    window.render(image)
    red = [
        (x, y)
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y) == QColor("red")
    ]
    # the icon is a square of 12 pixels, without any blended edges
    assert len(red) == (12 * pixel) ** 2
    assert {image.pixelColor(x, y).name() for x in range(80) for y in range(80)} == {"#ffffff", "#ff0000"}
    center = sum(x for x, _ in red) / len(red) / ratio, sum(y for _, y in red) / len(red) / ratio
    assert abs(center[0] - 45) < 1.1 and abs(center[1] - 29) < 1.1
