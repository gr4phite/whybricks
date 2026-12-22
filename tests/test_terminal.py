import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from whybricks.ui.terminal import Screen, Terminal


def show(screen):
    return [line.text.rstrip() for line in screen.lines]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("a\r\nb", ["a", "b"]),
        ("abc\rX", ["Xbc"]),
        ("abc\b\b\x1b[K", ["a"]),
        ("abc\x1b[2DX", ["aXc"]),
        ("a\tb", ["a       b"]),
        ("\x1b[31mred\x1b[0m", ["red"]),
        ("one\r\ntwo\x1b[A\rX", ["Xne", "two"]),
        ("abc\x1b[1G\x1b[P", ["bc"]),
        ("\x1b]0;title\x07x", ["x"]),
        ("a\x1b[2J\x1b[Hb", ["b"]),
    ],
)
def test_control_sequences(text, expected):
    screen = Screen(20, 5)
    screen.write(text)
    assert show(screen) == expected
    # the same, but received one character at a time
    screen = Screen(20, 5)
    for char in text:
        screen.write(char)
    assert show(screen) == expected


def test_line_editing_of_the_repl():
    """What MicroPython sends when x is inserted in the middle of a line."""
    screen = Screen(40, 5)
    screen.write(">>> print(1)")
    screen.write("\x1b[2D")
    screen.write("x1)\x1b[2D")
    assert show(screen) == [">>> print(x1)"]
    assert screen.column == 11


def test_long_lines_follow_the_width():
    screen = Screen(10, 5)
    screen.write("0123456789abcdef\r\nend")
    assert show(screen) == ["0123456789", "abcdef", "end"]
    screen.resize(20, 5)
    assert show(screen) == ["0123456789abcdef", "end"]
    screen.resize(4, 5)
    assert show(screen) == ["0123", "4567", "89ab", "cdef", "end"]
    assert (screen.row, screen.column) == (4, 3)


def test_scrollback_is_limited():
    screen = Screen(20, 5)
    screen.write("line\r\n" * 5000)
    assert len(screen.lines) <= 1005


def test_colors_and_wide_characters():
    screen = Screen(20, 5)
    screen.write("\x1b[1;38;5;196;48;2;1;2;3mA\x1b[0m日本B")
    char, style = screen.lines[0].cells[0]
    assert (char, style[:3]) == ("A", ("#ff0000", "#010203", True))
    assert screen.column == 6


@pytest.fixture
def terminal(app):
    result = Terminal()
    result.resize(600, 300)
    result.show()
    yield result
    result.close()


def test_keyboard(terminal):
    typed = []
    terminal.typed.connect(typed.append)
    QTest.keyClicks(terminal, "aB")
    QTest.keyClick(terminal, Qt.Key.Key_Return)
    QTest.keyClick(terminal, Qt.Key.Key_Up)
    QTest.keyClick(terminal, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(terminal, Qt.Key.Key_Backspace)
    QTest.keyClick(terminal, Qt.Key.Key_Tab)
    QApplication.clipboard().setText("x\ny")
    QTest.keyClick(terminal, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert typed == ["a", "B", "\r", "\x1b[A", "\x03", "\x7f", "\t", "x\ry"]


def test_copy(terminal):
    terminal.write("hello  \r\nworld")
    terminal.flush()
    terminal.select_all()
    terminal.copy()
    assert QApplication.clipboard().text() == "hello\nworld"
    terminal.clear()
    assert terminal.text.strip() == "world"
