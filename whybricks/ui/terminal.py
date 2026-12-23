"""The terminal: shows output of the hub and sends what is typed."""

import re
import unicodedata
from collections.abc import Callable

from PySide6.QtCore import QEvent, QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QKeyEvent, QPainter
from PySide6.QtWidgets import QAbstractScrollArea, QApplication

from whybricks.i18n import tr
from whybricks.ui.paint import paints
from whybricks.ui.theme import RED, alpha, icon, theme
from whybricks.ui.widgets import new_menu

MAX_COUNT = 9999
MAX_COMBINED = 8
MAX_OUTPUT = 400_000
SCROLLBACK = 1000

# default colors of xterm.js
PALETTE = (
    "#2e3436", "#cc0000", "#4e9a06", "#c4a000", "#3465a4", "#75507b", "#06989a", "#d3d7cf",
    "#555753", "#ef2929", "#8ae234", "#fce94f", "#729fcf", "#ad7fa8", "#34e2e2", "#eeeeec",
)  # fmt: skip


def color_256(index: int) -> str:
    if index < 16:
        return PALETTE[index]
    if index < 232:
        index -= 16
        levels = (0, 95, 135, 175, 215, 255)
        return f"#{levels[index // 36]:02x}{levels[index // 6 % 6]:02x}{levels[index % 6]:02x}"
    return "#" + f"{8 + (index - 232) * 10:02x}" * 3


# foreground, background, bold, underline, inverse
Style = tuple[str | None, str | None, bool, bool, bool]
PLAIN: Style = (None, None, False, False, False)
BLANK = (" ", PLAIN)

SEQUENCE = re.compile(
    r"\x1b(?:\[([?>=]?)([\d;]*)[ -/]*([@-~])|\]([^\x07\x1b]*)(?:\x07|\x1b\\)|[()][\w]|([^\[\]()]))"
)
# where an error happened, in the output of MicroPython
LOCATION = re.compile(r'File "([^"]+)", line (\d+)')
INCOMPLETE = re.compile(r"\x1b(?:\[[?>=]?[\d;]*[ -/]*|\][^\x07\x1b]*\x1b?|[()])?$")


class Line:
    __slots__ = ("cells", "wrapped")

    def __init__(self, cells: list | None = None, wrapped: bool = False):
        self.cells = cells or []
        # continues on the next line
        self.wrapped = wrapped

    @property
    def text(self) -> str:
        return "".join(c for c, _ in self.cells)


class Screen:
    """The part of a VT100 that MicroPython and its REPL make use of."""

    def __init__(self, columns: int = 80, rows: int = 24):
        self.columns, self.rows = columns, rows
        self.lines = [Line()]
        self.row = self.column = 0
        self.style = PLAIN
        self.bells = 0
        self._saved = (0, 0)
        self._pending = ""

    @property
    def top(self) -> int:
        return max(0, len(self.lines) - self.rows)

    def write(self, text: str) -> None:
        text = self._pending + text
        self._pending = ""
        if match := INCOMPLETE.search(text):
            if len(match.group()) < 100:
                self._pending = match.group()
                text = text[: match.start()]
        position = 0
        while position < len(text):
            char = text[position]
            if char == "\x1b":
                match = SEQUENCE.match(text, position)
                if match:
                    self._escape(match)
                    position = match.end()
                    continue
            elif char == "\r":
                self.column = 0
            elif char in "\n\x0b\x0c":
                self._line_feed()
            elif char == "\b":
                self.column = max(0, min(self.column, self.columns - 1) - 1)
            elif char == "\t":
                self.column = min(self.columns - 1, (self.column // 8 + 1) * 8)
            elif char == "\x07":
                self.bells += 1
            elif char >= " " and char != "\x7f":
                self._put(char)
            position += 1

    def _put(self, char: str) -> None:
        if unicodedata.combining(char) and self.column:
            cells = self.lines[self.row].cells
            if self.column <= len(cells):
                previous, style = cells[self.column - 1]
                if len(previous) < MAX_COMBINED:
                    cells[self.column - 1] = (previous + char, style)
                return
        width = 2 if unicodedata.east_asian_width(char) in "WF" else 1
        if self.column + width > self.columns:
            self.lines[self.row].wrapped = True
            self.column = 0
            self._line_feed()
        self._set(self.column, (char, self.style))
        if width == 2:
            self._set(self.column + 1, ("", self.style))
        self.column += width

    def _set(self, column: int, cell: tuple) -> None:
        cells = self.lines[self.row].cells
        while len(cells) <= column:
            cells.append(BLANK)
        cells[column] = cell

    def _line_feed(self) -> None:
        self.row += 1
        if self.row == len(self.lines):
            self.lines.append(Line())
            if len(self.lines) > SCROLLBACK + self.rows:
                del self.lines[0]
                self.row -= 1

    def _escape(self, match: re.Match) -> None:
        private, parameters, command, _, single = match.groups()
        if single:
            if single == "7":
                self._saved = (self.row - self.top, self.column)
            elif single == "8":
                self._move(self.top + self._saved[0], self._saved[1])
            elif single == "c":
                self.clear(keep_line=False)
            return
        if not command or private:
            return
        # programs can ask for any number, but nothing needs more than this
        values = [min(int(p[:9]), MAX_COUNT) if p else 0 for p in parameters.split(";")[:32]]
        n = max(1, values[0])
        column = min(self.column, self.columns - 1)
        cells = self.lines[self.row].cells
        match command:
            case "A":
                self._move(max(self.top, self.row - n), column)
            case "B":
                self._move(min(self.top + self.rows - 1, self.row + n), column)
            case "C":
                self.column = min(self.columns - 1, column + n)
            case "D":
                self.column = max(0, column - n)
            case "G":
                self.column = min(self.columns - 1, n - 1)
            case "H" | "f":
                target = max(1, values[1]) - 1 if len(values) > 1 else 0
                self._move(self.top + min(self.rows, n) - 1, min(self.columns - 1, target))
            case "J":
                self._erase_display(values[0])
            case "K":
                if values[0] == 0:
                    del cells[column:]
                    self.lines[self.row].wrapped = False
                elif values[0] == 1:
                    for i in range(min(column + 1, len(cells))):
                        cells[i] = BLANK
                else:
                    cells.clear()
            case "P":
                del cells[column : column + n]
            case "@":
                if column < len(cells):
                    cells[column:column] = [BLANK] * n
                    del cells[self.columns :]
            case "X":
                for i in range(column, min(column + n, len(cells))):
                    cells[i] = BLANK
            case "s":
                self._saved = (self.row - self.top, self.column)
            case "u":
                self._move(self.top + self._saved[0], self._saved[1])
            case "m":
                self._set_style(values)

    def _move(self, row: int, column: int) -> None:
        while row >= len(self.lines):
            self.lines.append(Line())
        self.row, self.column = row, column

    def _erase_display(self, mode: int) -> None:
        if mode == 0:
            del self.lines[self.row].cells[self.column :]
            for line in self.lines[self.row + 1 :]:
                line.cells.clear()
        elif mode == 1:
            for line in self.lines[self.top : self.row]:
                line.cells.clear()
        elif mode == 2:
            for line in self.lines[self.top :]:
                line.cells.clear()
        elif mode == 3:
            removed = self.top
            del self.lines[:removed]
            self.row -= removed

    def _set_style(self, values: list[int]) -> None:
        fg, bg, bold, underline, inverse = self.style
        values = list(values)
        while values:
            value = values.pop(0)
            if value == 0:
                fg, bg, bold, underline, inverse = PLAIN
            elif value in (1, 22):
                bold = value == 1
            elif value in (4, 24):
                underline = value == 4
            elif value in (7, 27):
                inverse = value == 7
            elif 30 <= value <= 37:
                fg = PALETTE[value - 30]
            elif 90 <= value <= 97:
                fg = PALETTE[value - 82]
            elif 40 <= value <= 47:
                bg = PALETTE[value - 40]
            elif 100 <= value <= 107:
                bg = PALETTE[value - 92]
            elif value == 39:
                fg = None
            elif value == 49:
                bg = None
            elif value in (38, 48) and values:
                color = None
                kind = values.pop(0)
                if kind == 5 and values:
                    color = color_256(min(255, values.pop(0)))
                elif kind == 2 and len(values) >= 3:
                    color = "#" + "".join(f"{min(255, values.pop(0)):02x}" for _ in range(3))
                fg, bg = (color, bg) if value == 38 else (fg, color)
        self.style = (fg, bg, bold, underline, inverse)

    def clear(self, keep_line: bool = True) -> None:
        """Removes everything except for the prompt."""
        self.lines = [self.lines[self.row] if keep_line else Line()]
        self.row = 0
        if not keep_line:
            self.column = 0

    def resize(self, columns: int, rows: int) -> None:
        self.rows = rows
        if columns == self.columns:
            return
        # join lines that were too long and split them again
        result: list[Line] = []
        cursor = (0, 0)
        joined: list = []
        cursor_offset: int | None = None
        for i, line in enumerate(self.lines):
            if i == self.row:
                cursor_offset = len(joined) + self.column
            joined += line.cells
            if line.wrapped and i + 1 < len(self.lines):
                continue
            start = len(result)
            for offset in range(0, max(1, len(joined)), columns):
                part = joined[offset : offset + columns]
                result.append(Line(part, offset + columns < len(joined)))
            if cursor_offset is not None:
                row = min(cursor_offset // columns, len(result) - start - 1)
                cursor = (start + row, cursor_offset - row * columns)
                cursor_offset = None
            joined = []
        self.columns = columns
        self.lines = result
        self.row, self.column = cursor[0], min(cursor[1], columns)


KEYS = {
    Qt.Key.Key_Up: "\x1b[A",
    Qt.Key.Key_Down: "\x1b[B",
    Qt.Key.Key_Right: "\x1b[C",
    Qt.Key.Key_Left: "\x1b[D",
    Qt.Key.Key_Home: "\x1b[H",
    Qt.Key.Key_End: "\x1b[F",
    Qt.Key.Key_Delete: "\x1b[3~",
    Qt.Key.Key_Insert: "\x1b[2~",
    Qt.Key.Key_PageUp: "\x1b[5~",
    Qt.Key.Key_PageDown: "\x1b[6~",
    Qt.Key.Key_Return: "\r",
    Qt.Key.Key_Enter: "\r",
    Qt.Key.Key_Backspace: "\x7f",
    Qt.Key.Key_Tab: "\t",
    Qt.Key.Key_Backtab: "\x1b[Z",
    Qt.Key.Key_Escape: "\x1b",
}


class Terminal(QAbstractScrollArea):
    typed = Signal(str)
    # file name and line of an error that was clicked
    line_wanted = Signal(str, int)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("terminal")
        self.setAccessibleName(tr("app.landmark.terminal"))
        self.setFrameStyle(0)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setViewportMargins(0, 0, 0, 0)
        self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        self.viewport().setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled)
        self.screen_buffer = Screen()
        # start and end as (row, column)
        self._selection: tuple[tuple[int, int], tuple[int, int]] | None = None
        self._selecting = False
        self._cursor_on = True
        self._bell = False
        self.is_file: Callable[[str], bool] = lambda name: False

        # output can come in faster than it is useful to paint it
        self._output: list[str] = []
        self._output_size = 0
        self._flush_timer = QTimer(self, singleShot=True, interval=16)
        self._flush_timer.timeout.connect(self.flush)
        self._blink_timer = QTimer(self, interval=500)
        self._blink_timer.timeout.connect(self._blink)
        self._bell_timer = QTimer(self, singleShot=True, interval=150)
        self._bell_timer.timeout.connect(self._end_bell)

        theme.changed.connect(self._update_theme)
        self._update_theme()

    def _update_theme(self) -> None:
        self._font = theme.code_font
        self._bold = QFont(self._font)
        self._bold.setBold(True)
        metrics = QFontMetricsF(self._font)
        self._cell_width = metrics.horizontalAdvance("M")
        self._cell_height = metrics.height()
        self._ascent = metrics.ascent()
        self._fit()
        self.viewport().update()

    # output

    def write(self, text: str) -> None:
        self._output.append(text)
        self._output_size += len(text)
        if self._output_size > MAX_OUTPUT:
            # it comes in faster than anybody can read
            self._output = ["".join(self._output)[-MAX_OUTPUT // 2 :]]
            self._output_size = len(self._output[0])
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def flush(self) -> None:
        text = "".join(self._output)
        self._output.clear()
        self._output_size = 0
        if not text:
            return
        bar = self.verticalScrollBar()
        at_end = bar.value() == bar.maximum()
        buffer = self.screen_buffer
        buffer.write(text)
        if self._selection and not self._selecting:
            self._selection = None
        self._update_scroll_bar()
        if at_end:
            bar.setValue(bar.maximum())
        if buffer.bells:
            buffer.bells = 0
            self.ring()
        self._cursor_on = True
        self.viewport().update()

    def ring(self) -> None:
        """Shows that input was ignored."""
        self._bell = True
        self._bell_timer.start()
        QApplication.beep()
        self.viewport().update()

    def _end_bell(self) -> None:
        self._bell = False
        self.viewport().update()

    def clear(self) -> None:
        self.flush()
        self.screen_buffer.clear()
        self._selection = None
        self._update_scroll_bar()
        self.viewport().update()

    @property
    def text(self) -> str:
        self.flush()
        return self._get_text((0, 0), (len(self.screen_buffer.lines), 0))

    # layout

    def _fit(self) -> None:
        width = self.viewport().width() - 8
        columns = max(2, int(width / self._cell_width))
        rows = max(1, int((self.viewport().height() - 8) / self._cell_height))
        self.screen_buffer.resize(columns, rows)
        self._update_scroll_bar()
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def resizeEvent(self, event) -> None:
        self._fit()

    def _update_scroll_bar(self) -> None:
        bar = self.verticalScrollBar()
        at_end = bar.value() == bar.maximum()
        bar.setPageStep(self.screen_buffer.rows)
        bar.setRange(0, self.screen_buffer.top)
        if at_end:
            bar.setValue(bar.maximum())

    # painting

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self.viewport())
        c = theme.colors
        painter.fillRect(self.viewport().rect(), QColor(c.terminal))
        painter.translate(8, 8)
        buffer = self.screen_buffer
        first = self.verticalScrollBar().value()
        width, height = self._cell_width, self._cell_height
        selection = self._ordered_selection()

        for y in range(buffer.rows + 1):
            row = first + y
            if row >= len(buffer.lines):
                break
            cells = buffer.lines[row].cells
            if links := self._links(row):
                cells = list(cells)
                for start, end, _ in links:
                    for column in range(start, end):
                        char, (_, bg, bold, _, inverse) = cells[column]
                        cells[column] = (char, (c.accent, bg, bold, True, inverse))
            top = y * height
            if selection and selection[0][0] <= row <= selection[1][0]:
                start = selection[0][1] if row == selection[0][0] else 0
                end = selection[1][1] if row == selection[1][0] else max(len(cells), 1)
                area = QRectF(start * width, top, (end - start) * width, height)
                painter.fillRect(area, QColor(c.terminal_selection))
            x = 0
            while x < len(cells):
                # paint cells with the same style at once
                style = cells[x][1]
                end = x + 1
                while end < len(cells) and cells[end][1] == style:
                    end += 1
                text = "".join(char for char, _ in cells[x:end])
                self._paint_text(painter, x * width, top, (end - x) * width, text, style)
                x = end

        cursor_row = buffer.row - first
        if 0 <= cursor_row <= buffer.rows and (self._cursor_on or not self.hasFocus()):
            column = min(buffer.column, buffer.columns - 1)
            area = QRectF(column * width, (cursor_row + 1) * height - 2, width, 2)
            painter.fillRect(area, QColor(c.terminal_text))

        if self._bell:
            painter.resetTransform()
            painter.fillRect(self.viewport().rect(), alpha(RED, 0.5))

    def _paint_text(
        self, painter: QPainter, x: float, y: float, width: float, text: str, style: Style
    ) -> None:
        fg, bg, bold, underline, inverse = style
        c = theme.colors
        foreground, background = fg or c.terminal_text, bg
        if inverse:
            foreground, background = bg or c.terminal, fg or c.terminal_text
        if background:
            painter.fillRect(QRectF(x, y, width, self._cell_height), QColor(background))
        painter.setPen(QColor(foreground))
        painter.setFont(self._bold if bold else self._font)
        painter.drawText(
            QRectF(x, y, width + 100, self._cell_height).topLeft() + QPoint(0, round(self._ascent)), text
        )
        if underline:
            painter.drawLine(
                int(x), int(y + self._cell_height - 1), int(x + width), int(y + self._cell_height - 1)
            )

    def _blink(self) -> None:
        self._cursor_on = not self._cursor_on
        self.viewport().update()

    def focusInEvent(self, event) -> None:
        self._cursor_on = True
        self._blink_timer.start()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        self._blink_timer.stop()
        self.viewport().update()
        super().focusOutEvent(event)

    # input

    def event(self, event: QEvent) -> bool:
        # get keys that would otherwise move the focus or be shortcuts
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(event)
            return True
        if event.type() == QEvent.Type.ShortcutOverride and event.key() not in (Qt.Key.Key_F5, Qt.Key.Key_F6):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        ctrl = Qt.KeyboardModifier.ControlModifier
        shift = Qt.KeyboardModifier.ShiftModifier
        if mods == ctrl | shift and key == Qt.Key.Key_C:
            self.copy()
        elif mods in (ctrl, ctrl | shift) and key == Qt.Key.Key_V:
            self.paste()
        elif mods == ctrl and key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus, Qt.Key.Key_0):
            event.ignore()
        elif mods == ctrl and Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            self._send(chr(key - Qt.Key.Key_A + 1))
        elif key in KEYS:
            self._send(KEYS[key])
        elif event.text() and not mods & ctrl:
            self._send(event.text())
        else:
            event.ignore()

    def inputMethodEvent(self, event) -> None:
        if event.commitString():
            self._send(event.commitString())

    def _send(self, text: str) -> None:
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
        self._selection = None
        self.viewport().update()
        self.typed.emit(text)

    def paste(self) -> None:
        text = QApplication.clipboard().text()
        if text:
            self._send(text.replace("\r\n", "\r").replace("\n", "\r"))

    # selection

    def _cell_at(self, point) -> tuple[int, int]:
        row = self.verticalScrollBar().value() + int((point.y() - 8) // self._cell_height)
        column = round((point.x() - 8) / self._cell_width)
        row = max(0, min(row, len(self.screen_buffer.lines) - 1))
        return row, max(0, min(column, self.screen_buffer.columns))

    def _links(self, row: int) -> list[tuple[int, int, tuple[str, int]]]:
        """Places in the code that are mentioned in a row: first and last column, file and line."""
        lines = self.screen_buffer.lines
        first = last = row
        # long lines are spread over several rows
        while first and lines[first - 1].wrapped:
            first -= 1
        while last < len(lines) - 1 and lines[last].wrapped:
            last += 1
        text, offset = "", 0
        for i in range(first, last + 1):
            if i == row:
                offset = len(text)
            text += "".join(c or " " for c, _ in lines[i].cells)
        width = len(lines[row].cells)
        result = []
        for match in LOCATION.finditer(text):
            start, end = max(0, match.start() - offset), min(width, match.end() - offset)
            if start < end and self.is_file(match[1]):
                result.append((start, end, (match[1], int(match[2]))))
        return result

    def _link_at(self, point) -> tuple[str, int] | None:
        row = self.verticalScrollBar().value() + int((point.y() - 8) // self._cell_height)
        column = int((point.x() - 8) // self._cell_width)
        if 0 <= row < len(self.screen_buffer.lines):
            for start, end, location in self._links(row):
                if start <= column < end:
                    return location
        return None

    def _ordered_selection(self):
        if not self._selection or self._selection[0] == self._selection[1]:
            return None
        return min(self._selection), max(self._selection)

    @property
    def selected_text(self) -> str:
        selection = self._ordered_selection()
        return self._get_text(*selection) if selection else ""

    def _get_text(self, start: tuple[int, int], end: tuple[int, int]) -> str:
        result = ""
        for row in range(start[0], min(end[0] + 1, len(self.screen_buffer.lines))):
            line = self.screen_buffer.lines[row]
            first = start[1] if row == start[0] else 0
            last = end[1] if row == end[0] else len(line.cells)
            text = "".join(c for c, _ in line.cells[first:last])
            if row < end[0]:
                text = text if line.wrapped else text.rstrip() + "\n"
            result += text
        return result

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            cell = self._cell_at(event.position())
            self._selection = (cell, cell)
            self._selecting = True
            self.viewport().update()

    def mouseMoveEvent(self, event) -> None:
        if self._selecting:
            bar = self.verticalScrollBar()
            if event.position().y() < 0:
                bar.setValue(bar.value() - 1)
            elif event.position().y() > self.viewport().height():
                bar.setValue(bar.value() + 1)
            self._selection = (self._selection[0], self._cell_at(event.position()))
            self.viewport().update()
        else:
            shape = Qt.CursorShape
            link = self._link_at(event.position())
            self.viewport().setCursor(shape.PointingHandCursor if link else shape.IBeamCursor)

    def mouseReleaseEvent(self, event) -> None:
        was_selecting, self._selecting = self._selecting, False
        if was_selecting and not self._ordered_selection():
            if location := self._link_at(event.position()):
                self.line_wanted.emit(*location)

    def mouseDoubleClickEvent(self, event) -> None:
        row, column = self._cell_at(event.position())
        text = "".join(c or " " for c, _ in self.screen_buffer.lines[row].cells)
        for match in re.finditer(r"[^\s()\[\]{}'\",;]+", text):
            if match.start() <= column <= match.end():
                self._selection = ((row, match.start()), (row, match.end()))
                self.viewport().update()

    def copy(self) -> None:
        if text := self.selected_text:
            QApplication.clipboard().setText(text)

    def select_all(self) -> None:
        last = len(self.screen_buffer.lines) - 1
        self._selection = ((0, 0), (last, len(self.screen_buffer.lines[last].cells)))
        self.viewport().update()

    def contextMenuEvent(self, event) -> None:
        menu = new_menu(self)

        def add(text: str, icon_name: str, action, shortcut: str = "", enabled: bool = True) -> None:
            item = menu.addAction(icon(icon_name), f"{text}\t{shortcut}" if shortcut else text)
            item.setEnabled(enabled)
            item.triggered.connect(lambda: action())

        add(tr("terminal.copy"), "duplicate", self.copy, "Ctrl+Shift+C", bool(self.selected_text))
        add(tr("terminal.paste"), "clipboard", self.paste, "Ctrl+V")
        add(tr("terminal.selectAll"), "blank", self.select_all)
        menu.addSeparator()
        add(tr("terminal.clear"), "trash", self.clear)
        menu.exec(event.globalPos())
        self.setFocus()
