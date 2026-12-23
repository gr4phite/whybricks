"""The code editor.

Keyboard shortcuts are the same as in the web app, which uses Monaco.
"""

import re
import time
from bisect import bisect_left
from collections.abc import Callable
from keyword import iskeyword

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPalette,
    QPen,
    QTextBlock,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QApplication,
    QPlainTextDocumentLayout,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)

from whybricks.i18n import tr
from whybricks.ui.highlighter import PythonHighlighter, code_colors, is_code
from whybricks.ui.paint import paints
from whybricks.ui.theme import RED, YELLOW, icon, paint_icon, theme
from whybricks.ui.widgets import new_menu

INDENT = "    "
# seconds between two presses of the shift key
DOUBLE_PRESS = 0.35
PAIRS = {"(": ")", "[": "]", "{": "}", '"': '"', "'": "'"}
CLOSERS = set(PAIRS.values())
OPENS_BLOCK = re.compile(
    r"\s*(?:def|class|for|if|elif|else|while|try|with|finally|except|async|match|case)\b.*:\s*(#.*)?$"
)

Ctrl = Qt.KeyboardModifier.ControlModifier
Shift = Qt.KeyboardModifier.ShiftModifier
Alt = Qt.KeyboardModifier.AltModifier
NoMod = Qt.KeyboardModifier.NoModifier
Move = QTextCursor.MoveOperation
Keep = QTextCursor.MoveMode.KeepAnchor
Drop = QTextCursor.MoveMode.MoveAnchor


def make_document(text: str, parent) -> QTextDocument:
    document = QTextDocument(parent)
    document.setDocumentLayout(QPlainTextDocumentLayout(document))
    document.setPlainText(text)
    document.highlighter = PythonHighlighter(document)
    return document


def indentation(text: str) -> int:
    return len(text) - len(text.lstrip(" \t"))


class Gutter(QWidget):
    def __init__(self, editor: "CodeEditor"):
        super().__init__(editor)
        self._editor = editor
        self.hovered = False
        self.setMouseTracking(True)

    def sizeHint(self) -> QSize:
        return QSize(self._editor.gutter_width(), 0)

    def enterEvent(self, event) -> None:
        self.hovered = True
        self.update()

    def leaveEvent(self, event) -> None:
        self.hovered = False
        self.update()

    @paints
    def paintEvent(self, event) -> None:
        self._editor.paint_gutter(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        block = self._editor.block_at(int(event.position().y()))
        if not block:
            return
        if event.position().x() > self.width() - 22 and self._editor.is_foldable(block):
            self._editor.toggle_fold(block)
        else:
            cursor = QTextCursor(block)
            cursor.movePosition(Move.NextBlock, Keep) or cursor.movePosition(Move.EndOfBlock, Keep)
            self._editor.setTextCursor(cursor)
            self._editor.setFocus()


class CodeEditor(QPlainTextEdit):
    completion_wanted = Signal(bool)
    signature_wanted = Signal()
    palette_wanted = Signal()
    picture_wanted = Signal()
    tune_wanted = Signal()
    check_wanted = Signal()
    find_wanted = Signal(bool)
    goto_wanted = Signal()
    definition_wanted = Signal()
    escape_pressed = Signal()
    document_changed = Signal()
    fix_wanted = Signal()
    docs_popup_wanted = Signal()
    rename_wanted = Signal()
    usages_wanted = Signal()
    outline_wanted = Signal()
    recent_wanted = Signal()
    # everything can be found with this
    search_wanted = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setAccessibleName(tr("editor.tablist.label"))
        self.setFrameStyle(0)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setPlaceholderText(tr("editor.placeholder"))
        self.setMouseTracking(True)
        # Qt deletes the initial document as soon as it is replaced
        self._empty_document = QTextDocument(self)
        self._empty_document.setDocumentLayout(QPlainTextDocumentLayout(self._empty_document))
        self.setDocument(self._empty_document)
        self._gutter = Gutter(self)
        # additional cursors, the main one is textCursor()
        self._cursors: list[QTextCursor] = []
        self._find_matches: list[QTextCursor] = []
        # what is wrong in the program, from the analysis
        self.problems: list = []
        # names of parameters, painted in front of their values
        self._hints: list[tuple[QTextCursor, str, float]] = []
        self._last_shift = 0.0
        self._is_only_shift = False
        # what would open with a click, while Ctrl is down
        self._link: QTextCursor | None = None
        # handles keys before the editor, for example the completion list
        self.key_filter: Callable[[QKeyEvent], bool] = lambda event: False

        self.blockCountChanged.connect(self._update_margins)
        self.updateRequest.connect(self._scroll_gutter)
        self.cursorPositionChanged.connect(self._cursor_moved)
        self.selectionChanged.connect(self._highlight)
        theme.changed.connect(self.update_theme)
        self.update_theme()

    # documents

    @property
    def has_document(self) -> bool:
        return self.document() is not self._empty_document

    def open_document(self, document: QTextDocument | None) -> None:
        # the gaps for them are in the old document
        self.set_hints([])
        self.problems = []
        self._cursors.clear()
        self._find_matches.clear()
        self._link = None
        # Qt never finishes if the cursor is far below what is visible
        self.verticalScrollBar().setValue(0)
        self.setDocument(document or self._empty_document)
        self._apply_font()
        self._update_margins()
        self._highlight()
        self.document_changed.emit()

    def update_theme(self) -> None:
        colors = code_colors()
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor(colors["background"]))
        palette.setColor(QPalette.ColorRole.Text, QColor(colors["text"]))
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(theme.colors.muted))
        palette.setColor(QPalette.ColorRole.Highlight, QColor(colors["selection"]))
        # keep syntax colors in the selection
        palette.setBrush(QPalette.ColorRole.HighlightedText, Qt.BrushStyle.NoBrush)
        self.setPalette(palette)
        self._apply_font()
        self._update_margins()
        self._highlight()

    def _apply_font(self) -> None:
        font = theme.code_font
        self.setStyleSheet(
            f"QPlainTextEdit {{ font-family: '{font.family()}'; font-size: {font.pixelSize()}px;"
            f" background: {code_colors()['background']}; color: {code_colors()['text']}; border: none; }}"
        )
        self.setFont(font)
        self.document().setDefaultFont(font)
        self.document().setDocumentMargin(0)
        metrics = QFontMetricsF(font)
        self.setTabStopDistance(metrics.horizontalAdvance(" ") * 4)
        self.setCursorWidth(2)

    # cursors

    def all_cursors(self) -> list[QTextCursor]:
        return sorted([self.textCursor(), *self._cursors], key=lambda c: c.position())

    def edit(self, function: Callable[[QTextCursor], None]) -> None:
        """Applies an edit to every cursor as a single undo step."""
        main = self.textCursor()
        main.beginEditBlock()
        try:
            # start at the end so that edits don't get in each other's way
            for cursor in sorted([main, *self._cursors], key=lambda c: -c.position()):
                function(cursor)
        finally:
            main.endEditBlock()
        self.setTextCursor(main)
        self._merge_cursors()
        self.ensureCursorVisible()

    def _merge_cursors(self) -> None:
        seen = {(self.textCursor().position(), self.textCursor().anchor())}
        unique = []
        for cursor in self._cursors:
            key = (cursor.position(), cursor.anchor())
            if key not in seen:
                seen.add(key)
                unique.append(cursor)
        self._cursors = unique
        self._highlight()

    def clear_cursors(self) -> None:
        if self._cursors:
            self._cursors.clear()
            self._highlight()

    def _add_cursor_vertically(self, move: Move) -> None:
        cursors = self.all_cursors()
        cursor = QTextCursor(cursors[0] if move == Move.Up else cursors[-1])
        cursor.clearSelection()
        if cursor.movePosition(move):
            self._cursors.append(cursor)
            self._merge_cursors()

    def _select_next_occurrence(self, everything: bool = False) -> None:
        main = self.textCursor()
        if not main.hasSelection():
            main.select(QTextCursor.SelectionType.WordUnderCursor)
            self.setTextCursor(main)
            if not everything:
                return
        text = main.selectedText()
        if not text:
            return
        flags = QTextDocument.FindFlag.FindCaseSensitively
        while True:
            last = self._cursors[-1] if self._cursors else main
            found = self.document().find(text, last, flags)
            if found.isNull():
                found = self.document().find(text, 0, flags)
            taken = {c.selectionStart() for c in [main, *self._cursors]}
            if found.isNull() or found.selectionStart() in taken:
                break
            self._cursors.append(found)
            if not everything:
                break
        self._merge_cursors()

    # keyboard

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # not if it was used to type something in capitals
        self._is_only_shift = event.key() == Qt.Key.Key_Shift
        if not self._is_only_shift:
            self._last_shift = 0.0
        if self.isReadOnly() or self.document() is self._empty_document:
            return
        if self.key_filter(event):
            return
        if self._run_shortcut(event):
            event.accept()
            return

        key, mods = event.key(), event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if self._cursors and self._move_all(key, mods):
            return
        text = event.text()
        if text and text.isprintable() and not (mods & Ctrl and not mods & Alt):
            self._type(text)
            return
        super().keyPressEvent(event)

    def _run_shortcut(self, event: QKeyEvent) -> bool:
        key, mods = event.key(), event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        Key = Qt.Key

        actions: dict[tuple, Callable[[], object]] = {
            (Key.Key_Return, NoMod): self._newline,
            (Key.Key_Enter, NoMod): self._newline,
            (Key.Key_Return, Shift): self._newline,
            (Key.Key_Return, Ctrl): lambda: self._insert_line(below=True),
            (Key.Key_Return, Ctrl | Shift): lambda: self._insert_line(below=False),
            (Key.Key_Tab, NoMod): self._tab,
            (Key.Key_Backtab, Shift): lambda: self._indent_lines(-1),
            (Key.Key_BracketRight, Ctrl): lambda: self._indent_lines(1),
            (Key.Key_BracketLeft, Ctrl): lambda: self._indent_lines(-1),
            (Key.Key_BraceLeft, Ctrl | Shift): lambda: self._fold_here(True),
            (Key.Key_BraceRight, Ctrl | Shift): lambda: self._fold_here(False),
            (Key.Key_Backspace, NoMod): self._backspace,
            (Key.Key_Backspace, Shift): self._backspace,
            (Key.Key_Backspace, Ctrl): lambda: self._delete(Move.PreviousWord),
            (Key.Key_Delete, NoMod): lambda: self._delete(Move.NextCharacter),
            (Key.Key_Delete, Ctrl): lambda: self._delete(Move.NextWord),
            (Key.Key_Slash, Ctrl): self.toggle_comment,
            (Key.Key_Up, Alt): lambda: self._move_lines(-1),
            (Key.Key_Down, Alt): lambda: self._move_lines(1),
            (Key.Key_Up, Alt | Shift): lambda: self._copy_lines(-1),
            (Key.Key_Down, Alt | Shift): lambda: self._copy_lines(1),
            (Key.Key_Up, Ctrl | Alt): lambda: self._add_cursor_vertically(Move.Up),
            (Key.Key_Down, Ctrl | Alt): lambda: self._add_cursor_vertically(Move.Down),
            (Key.Key_Up, Ctrl | Shift): lambda: self._add_cursor_vertically(Move.Up),
            (Key.Key_Down, Ctrl | Shift): lambda: self._add_cursor_vertically(Move.Down),
            (Key.Key_K, Ctrl | Shift): self._delete_lines,
            (Key.Key_L, Ctrl): self._select_line,
            (Key.Key_L, Ctrl | Shift): lambda: self._select_next_occurrence(True),
            (Key.Key_D, Ctrl): self._select_next_occurrence,
            (Key.Key_Home, NoMod): lambda: self._home(Drop),
            (Key.Key_Home, Shift): lambda: self._home(Keep),
            (Key.Key_C, Ctrl): self.copy,
            (Key.Key_X, Ctrl): self.cut,
            (Key.Key_V, Ctrl): self.paste,
            (Key.Key_Z, Ctrl): self.undo,
            (Key.Key_Z, Ctrl | Shift): self.redo,
            (Key.Key_Y, Ctrl): self.redo,
            (Key.Key_S, Ctrl): lambda: None,  # files are saved automatically
            (Key.Key_F, Ctrl): lambda: self.find_wanted.emit(False),
            (Key.Key_H, Ctrl): lambda: self.find_wanted.emit(True),
            (Key.Key_G, Ctrl): self.goto_wanted.emit,
            (Key.Key_F1, NoMod): self.palette_wanted.emit,
            (Key.Key_F2, NoMod): self.check_wanted.emit,
            (Key.Key_F12, NoMod): self.definition_wanted.emit,
            (Key.Key_Space, Ctrl): lambda: self.completion_wanted.emit(True),
            (Key.Key_Space, Ctrl | Shift): self.signature_wanted.emit,
            (Key.Key_Escape, NoMod): self._escape,
        }
        actions |= {
            (Key.Key_Return, Alt): self.fix_wanted.emit,
            (Key.Key_Q, Ctrl): self.docs_popup_wanted.emit,
            (Key.Key_F6, Shift): self.rename_wanted.emit,
            (Key.Key_F7, Alt): self.usages_wanted.emit,
            (Key.Key_F12, Ctrl): self.outline_wanted.emit,
            (Key.Key_E, Ctrl): self.recent_wanted.emit,
            (Key.Key_P, Ctrl): self.search_wanted.emit,
        }
        action = actions.get((key, mods))
        if action:
            action()
        return action is not None

    def _escape(self) -> None:
        if self._cursors:
            self.clear_cursors()
        elif self.textCursor().hasSelection():
            cursor = self.textCursor()
            cursor.clearSelection()
            self.setTextCursor(cursor)
        self.escape_pressed.emit()

    def _move_all(self, key: int, mods: Qt.KeyboardModifier) -> bool:
        Key = Qt.Key
        word = bool(mods & Ctrl)
        moves = {
            Key.Key_Left: Move.PreviousWord if word else Move.Left,
            Key.Key_Right: Move.NextWord if word else Move.Right,
            Key.Key_Up: Move.Up,
            Key.Key_Down: Move.Down,
            Key.Key_End: Move.End if word else Move.EndOfBlock,
        }
        if key not in moves:
            return False
        mode = Keep if mods & Shift else Drop
        main = self.textCursor()
        for cursor in [main, *self._cursors]:
            cursor.movePosition(moves[key], mode)
        self.setTextCursor(main)
        self._merge_cursors()
        return True

    def _type(self, text: str) -> None:
        def insert(cursor: QTextCursor) -> None:
            after = self._char(cursor.selectionEnd())
            before = self._char(cursor.selectionStart() - 1)
            if cursor.hasSelection() and text in PAIRS:
                selected = cursor.selectedText()
                start = cursor.selectionStart()
                cursor.insertText(text + selected + PAIRS[text])
                cursor.setPosition(start + 1)
                cursor.setPosition(start + 1 + len(selected), Keep)
            elif (
                not cursor.hasSelection()
                and text in CLOSERS
                and after == text
                and self._is_auto_closed(cursor)
            ):
                cursor.movePosition(Move.Right)
            elif (
                text in PAIRS
                and not cursor.hasSelection()
                and (not after.strip() or after in ")]}:,")
                and not (text in "\"'" and (before.isalnum() or before in ("_", text)))
                and is_code(self.document(), cursor.position())
            ):
                cursor.insertText(text + PAIRS[text])
                cursor.movePosition(Move.Left)
            else:
                cursor.insertText(text)

        self.edit(insert)
        if text == ".":
            self.completion_wanted.emit(False)
        elif text in ("(", ","):
            self.signature_wanted.emit()
        elif text.isalnum() or text == "_":
            self.completion_wanted.emit(False)

    def _is_auto_closed(self, cursor: QTextCursor) -> bool:
        """Typing over a bracket only makes sense if there is one too many."""
        closer = self._char(cursor.position())
        text = cursor.block().text()
        if closer in "\"'":
            return True
        opener = {v: k for k, v in PAIRS.items()}[closer]
        column = cursor.positionInBlock()
        return text[:column].count(opener) > text[:column].count(closer)

    def _char(self, position: int) -> str:
        if not 0 <= position < self.document().characterCount() - 1:
            return ""
        char = self.document().characterAt(position)
        return "\n" if char == " " else char

    def _newline(self) -> None:
        def insert(cursor: QTextCursor) -> None:
            cursor.removeSelectedText()
            line = cursor.block().text()
            before, after = line[: cursor.positionInBlock()], line[cursor.positionInBlock() :]
            indent = before[: indentation(before)]
            deeper = indent + INDENT
            if before.rstrip()[-1:] in tuple("([{"):
                cursor.insertText("\n" + deeper)
                if after.lstrip()[:1] in tuple(")]}"):
                    position = cursor.position()
                    cursor.insertText("\n" + indent)
                    cursor.setPosition(position)
            elif OPENS_BLOCK.match(before):
                cursor.insertText("\n" + deeper)
            else:
                cursor.insertText("\n" + indent)

        self.edit(insert)

    def _insert_line(self, below: bool) -> None:
        def insert(cursor: QTextCursor) -> None:
            text = cursor.block().text()
            indent = text[: indentation(text)]
            if below:
                if OPENS_BLOCK.match(text):
                    indent += INDENT
                cursor.movePosition(Move.EndOfBlock)
                cursor.insertText("\n" + indent)
            else:
                cursor.movePosition(Move.StartOfBlock)
                cursor.insertText(indent + "\n")
                cursor.movePosition(Move.Left)

        self.edit(insert)

    def _tab(self) -> None:
        if self.textCursor().hasSelection() and len(self._selected_blocks(self.textCursor())) > 1:
            self._indent_lines(1)
            return

        def insert(cursor: QTextCursor) -> None:
            cursor.removeSelectedText()
            cursor.insertText(" " * (4 - cursor.positionInBlock() % 4))

        self.edit(insert)

    def _backspace(self) -> None:
        def delete(cursor: QTextCursor) -> None:
            if cursor.hasSelection():
                cursor.removeSelectedText()
                return
            before = cursor.block().text()[: cursor.positionInBlock()]
            left, right = self._char(cursor.position() - 1), self._char(cursor.position())
            if before and not before.strip(" "):
                # go back to the previous indentation level
                for _ in range((len(before) - 1) % 4 + 1):
                    cursor.deletePreviousChar()
            elif left in PAIRS and PAIRS[left] == right:
                cursor.deleteChar()
                cursor.deletePreviousChar()
            else:
                cursor.deletePreviousChar()

        self.edit(delete)
        self.completion_wanted.emit(False)

    def _delete(self, move: Move) -> None:
        def delete(cursor: QTextCursor) -> None:
            if not cursor.hasSelection():
                cursor.movePosition(move, Keep)
            cursor.removeSelectedText()

        self.edit(delete)

    def _home(self, mode: QTextCursor.MoveMode) -> None:
        main = self.textCursor()
        for cursor in [main, *self._cursors]:
            first = indentation(cursor.block().text())
            column = 0 if cursor.positionInBlock() == first else first
            cursor.setPosition(cursor.block().position() + column, mode)
        self.setTextCursor(main)
        self._merge_cursors()

    # lines

    def _selected_blocks(self, cursor: QTextCursor) -> list[QTextBlock]:
        block = self.document().findBlock(cursor.selectionStart())
        end = cursor.selectionEnd()
        blocks = [block]
        # a selection that ends at the start of a line does not include it
        while (block := block.next()).isValid() and block.position() < end:
            blocks.append(block)
        return blocks

    def _edit_lines(self, function: Callable[[list[QTextBlock]], None]) -> None:
        blocks = {b.blockNumber(): b for c in self.all_cursors() for b in self._selected_blocks(c)}
        cursor = self.textCursor()
        cursor.beginEditBlock()
        function([blocks[n] for n in sorted(blocks)])
        cursor.endEditBlock()
        self._merge_cursors()

    def _indent_lines(self, direction: int) -> None:
        def change(blocks: list[QTextBlock]) -> None:
            for block in blocks:
                cursor = QTextCursor(block)
                if direction > 0:
                    if block.text().strip():
                        cursor.insertText(INDENT)
                else:
                    width = min(4, indentation(block.text()))
                    cursor.movePosition(Move.Right, Keep, 1 if block.text()[:1] == "\t" else width)
                    cursor.removeSelectedText()

        self._edit_lines(change)

    def toggle_comment(self) -> None:
        def change(blocks: list[QTextBlock]) -> None:
            lines = [b for b in blocks if b.text().strip()] or blocks
            column = min(indentation(b.text()) for b in lines)
            remove = all(b.text().lstrip().startswith("#") for b in lines)
            for block in lines:
                cursor = QTextCursor(block)
                if remove:
                    start = indentation(block.text())
                    cursor.movePosition(Move.Right, Drop, start)
                    cursor.movePosition(Move.Right, Keep, 2 if block.text()[start : start + 2] == "# " else 1)
                    cursor.removeSelectedText()
                else:
                    cursor.movePosition(Move.Right, Drop, column)
                    cursor.insertText("# ")

        self._edit_lines(change)

    def _replace_lines(self, first: QTextBlock, last: QTextBlock, lines: list[str]) -> None:
        cursor = QTextCursor(first)
        cursor.setPosition(last.position() + last.length() - 1, Keep)
        cursor.insertText("\n".join(lines))

    def _move_lines(self, direction: int) -> None:
        self.clear_cursors()
        cursor = self.textCursor()
        blocks = self._selected_blocks(cursor)
        neighbor = blocks[0].previous() if direction < 0 else blocks[-1].next()
        if not neighbor.isValid():
            return
        anchor, position = cursor.anchor(), cursor.position()
        shift = (neighbor.length()) * direction
        lines = [b.text() for b in blocks]
        cursor.beginEditBlock()
        if direction < 0:
            self._replace_lines(neighbor, blocks[-1], [*lines, neighbor.text()])
        else:
            self._replace_lines(blocks[0], neighbor, [neighbor.text(), *lines])
        cursor.endEditBlock()
        cursor.setPosition(anchor + shift)
        cursor.setPosition(position + shift, Keep)
        self.setTextCursor(cursor)

    def _copy_lines(self, direction: int) -> None:
        self.clear_cursors()
        cursor = self.textCursor()
        blocks = self._selected_blocks(cursor)
        anchor, position = cursor.anchor(), cursor.position()
        lines = [b.text() for b in blocks]
        self._replace_lines(blocks[0], blocks[-1], lines + lines)
        shift = sum(len(line) + 1 for line in lines) if direction > 0 else 0
        cursor.setPosition(anchor + shift)
        cursor.setPosition(position + shift, Keep)
        self.setTextCursor(cursor)

    def _delete_lines(self) -> None:
        def change(blocks: list[QTextBlock]) -> None:
            for number in reversed([b.blockNumber() for b in blocks]):
                cursor = QTextCursor(self.document().findBlockByNumber(number))
                cursor.movePosition(Move.EndOfBlock, Keep)
                if not cursor.movePosition(Move.NextCharacter, Keep):
                    cursor.removeSelectedText()
                    cursor.deletePreviousChar()
                cursor.removeSelectedText()

        self._edit_lines(change)

    def _select_line(self) -> None:
        cursor = self.textCursor()
        end = cursor.selectionEnd()
        cursor.setPosition(self.document().findBlock(cursor.selectionStart()).position())
        block = self.document().findBlock(end)
        limit = self.document().characterCount() - 1
        cursor.setPosition(min(limit, block.position() + block.length()), Keep)
        self.setTextCursor(cursor)

    # clipboard

    def copy(self) -> None:
        cursors = [c for c in self.all_cursors() if c.hasSelection()]
        if cursors:
            text = "\n".join(c.selection().toPlainText() for c in cursors)
        else:
            text = self.textCursor().block().text() + "\n"
        QApplication.clipboard().setText(text)

    def cut(self) -> None:
        self.copy()
        if any(c.hasSelection() for c in self.all_cursors()):
            self.edit(lambda c: c.removeSelectedText())
        else:
            self._delete_lines()

    def paste(self) -> None:
        text = QApplication.clipboard().text().replace("\r\n", "\n").replace("\r", "\n")
        if not text:
            return
        cursors = self.all_cursors()
        lines = text.split("\n")
        if len(cursors) > 1 and len(lines) == len(cursors):
            parts = {c.position(): line for c, line in zip(cursors, lines)}
            self.edit(lambda c: c.insertText(parts[c.position()]))
        else:
            self.edit(lambda c: c.insertText(text))

    def insertFromMimeData(self, source) -> None:
        if source.hasText():
            self.edit(lambda c: c.insertText(source.text().replace("\r\n", "\n")))

    def replace_all(self, text: str) -> None:
        """Replaces everything, but in a way that can be undone."""
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(text)
        cursor.endEditBlock()

    def goto_line(self, line: int, select: bool = True, column: int = 0) -> None:
        block = self.document().findBlockByNumber(max(0, line - 1))
        if not block.isValid():
            block = self.document().lastBlock()
        self._unfold_to(block)
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + min(column, block.length() - 1))
        if select:
            cursor.movePosition(Move.EndOfBlock, Keep)
        self.setTextCursor(cursor)
        self.centerCursor()
        self.setFocus()

    def goto_position(self, cursor: QTextCursor) -> None:
        self._unfold_to(cursor.block())
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        self.setFocus()

    # mouse

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            # don't paste, same as in the web app
            return
        if event.button() == Qt.MouseButton.LeftButton and event.modifiers() == Alt:
            self._cursors.append(self.textCursor())
            self.setTextCursor(self.cursorForPosition(event.position().toPoint()))
            self._merge_cursors()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.clear_cursors()
            if block := self._folded_marker_at(event.position().toPoint()):
                self.toggle_fold(block)
                return
            if event.modifiers() == Ctrl and (link := self.word_at(event.position().toPoint())):
                self._set_link(None)
                cursor = self.textCursor()
                cursor.setPosition(link.selectionStart())
                self.setTextCursor(cursor)
                self.definition_wanted.emit()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        super().mouseMoveEvent(event)
        wanted = event.modifiers() == Ctrl and not event.buttons()
        self._set_link(self.word_at(event.position().toPoint()) if wanted else None)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        super().keyReleaseEvent(event)
        if event.key() == Qt.Key.Key_Shift and self._is_only_shift:
            now = time.monotonic()
            if now - self._last_shift < DOUBLE_PRESS:
                self._last_shift = 0.0
                self.search_wanted.emit()
            else:
                self._last_shift = now
        if event.key() == Qt.Key.Key_Control:
            self._set_link(None)

    def word_at(self, point: QPoint) -> QTextCursor | None:
        """The name under the mouse, if there is one."""
        cursor = self.cursorForPosition(point)
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        name = cursor.selectedText()
        if (
            not name.isidentifier()
            or iskeyword(name)
            or not is_code(self.document(), cursor.selectionStart())
        ):
            return None
        # it also finds the last word when the mouse is behind it
        end = QTextCursor(cursor)
        end.setPosition(cursor.selectionEnd())
        return cursor if point.x() <= self.cursorRect(end).right() else None

    def _set_link(self, link: QTextCursor | None) -> None:
        if link == self._link:
            return
        self._link = link
        shape = Qt.CursorShape
        self.viewport().setCursor(shape.PointingHandCursor if link else shape.IBeamCursor)
        self._highlight()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.MiddleButton:
            super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Ctrl:
            event.ignore()
            return
        super().wheelEvent(event)

    def contextMenuEvent(self, event) -> None:
        if self.document() is self._empty_document:
            return
        menu = new_menu(self)
        menu.setAccessibleName(tr("editor.contextMenu.label"))
        document = self.document()

        def add(text: str, icon_name: str, shortcut: str, enabled: bool, action: Callable[[], None]) -> None:
            item = menu.addAction(icon(icon_name), f"{text}\t{shortcut}")
            item.setEnabled(enabled)
            item.triggered.connect(lambda: action())

        add(tr("editor.copy"), "duplicate", "Ctrl+C", self.textCursor().hasSelection(), self.copy)
        add(tr("editor.paste"), "clipboard", "Ctrl+V", True, self.paste)
        add(tr("editor.selectAll"), "blank", "Ctrl+A", True, self.selectAll)
        menu.addSeparator()
        add(tr("editor.definition"), "code", "F12", True, self.definition_wanted.emit)
        add(tr("editor.docs"), "help", "Ctrl+Q", True, self.docs_popup_wanted.emit)
        add(tr("editor.usages"), "search", "Alt+F7", True, self.usages_wanted.emit)
        add(tr("editor.rename"), "edit", "Shift+F6", True, self.rename_wanted.emit)
        add(tr("editor.fix"), "lightbulb", "Alt+Enter", bool(self.problems), self.fix_wanted.emit)
        menu.addSeparator()
        add(tr("editor.undo"), "undo", "Ctrl+Z", document.isUndoAvailable(), self.undo)
        add(tr("editor.redo"), "redo", "Ctrl+Shift+Z", document.isRedoAvailable(), self.redo)
        menu.exec(event.globalPos())

    # folding

    def is_foldable(self, block: QTextBlock) -> bool:
        text = block.text()
        if not text.strip():
            return False
        following = block.next()
        while following.isValid() and not following.text().strip():
            following = following.next()
        return following.isValid() and indentation(following.text()) > indentation(text)

    def _fold_range(self, block: QTextBlock) -> list[QTextBlock]:
        level = indentation(block.text())
        blocks, pending = [], []
        current = block.next()
        while current.isValid():
            if not current.text().strip():
                pending.append(current)
            elif indentation(current.text()) > level:
                blocks += [*pending, current]
                pending = []
            else:
                break
            current = current.next()
        return blocks

    def is_folded(self, block: QTextBlock) -> bool:
        following = block.next()
        return following.isValid() and not following.isVisible() and self.is_foldable(block)

    def toggle_fold(self, block: QTextBlock) -> None:
        blocks = self._fold_range(block)
        if not blocks:
            return
        visible = not blocks[0].isVisible()
        for b in blocks:
            b.setVisible(visible)
        if not visible and any(b == self.textCursor().block() for b in blocks):
            cursor = QTextCursor(block)
            cursor.movePosition(Move.EndOfBlock)
            self.setTextCursor(cursor)
        start = block.position()
        self.document().markContentsDirty(start, blocks[-1].position() + blocks[-1].length() - start)
        self.document().documentLayout().documentSizeChanged.emit(
            self.document().documentLayout().documentSize()
        )
        self.viewport().update()
        self._gutter.update()

    def _fold_here(self, fold: bool) -> None:
        block = self.textCursor().block()
        while block.isValid() and not (self.is_foldable(block) and self.is_folded(block) != fold):
            block = block.previous()
        if block.isValid():
            self.toggle_fold(block)

    def _unfold_to(self, block: QTextBlock) -> None:
        while not block.isVisible():
            parent = block.previous()
            while parent.isValid() and not parent.isVisible():
                parent = parent.previous()
            if not parent.isValid() or not self.is_folded(parent):
                block.setVisible(True)
                break
            self.toggle_fold(parent)

    def _folded_marker_at(self, point: QPoint) -> QTextBlock | None:
        block = self.block_at(point.y())
        if block and self.is_folded(block) and self._marker_rect(block).contains(point.toPointF()):
            return block
        return None

    def _marker_rect(self, block: QTextBlock) -> QRectF:
        area = self.blockBoundingGeometry(block).translated(self.contentOffset())
        width = QFontMetricsF(self.font()).horizontalAdvance(block.text())
        return QRectF(area.left() + width + 10, area.top() + 4, 26, area.height() - 8)

    # painting

    def gutter_width(self) -> int:
        digits = max(4, len(str(self.blockCount())) + 1)
        return int(QFontMetricsF(self.font()).horizontalAdvance("9") * digits) + 26

    def _update_margins(self) -> None:
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)
        self._place_gutter()

    def _place_gutter(self) -> None:
        rect = self.contentsRect()
        self._gutter.setGeometry(QRect(rect.left(), rect.top(), self.gutter_width(), rect.height()))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_gutter()

    def _scroll_gutter(self, rect: QRect, dy: int) -> None:
        if dy:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(0, rect.y(), self._gutter.width(), rect.height())

    def visible_blocks(self):
        block = self.firstVisibleBlock()
        bottom = self.viewport().height()
        while block.isValid():
            area = self.blockBoundingGeometry(block).translated(self.contentOffset())
            if area.top() > bottom:
                break
            if block.isVisible():
                yield block, area
            block = block.next()

    def block_at(self, y: int) -> QTextBlock | None:
        return next((b for b, area in self.visible_blocks() if area.top() <= y < area.bottom()), None)

    def paint_gutter(self, event) -> None:
        painter = QPainter(self._gutter)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = code_colors()
        painter.fillRect(event.rect(), QColor(colors["background"]))
        if self.document() is self._empty_document:
            return
        painter.setFont(self.font())
        current = self.textCursor().blockNumber()
        width = self._gutter.width()
        for block, area in self.visible_blocks():
            active = block.blockNumber() == current
            painter.setPen(QColor(colors["gutter_active" if active else "gutter"]))
            rect = QRectF(0, area.top(), width - 26, area.height())
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                str(block.blockNumber() + 1),
            )
            folded = self.is_folded(block)
            if folded or self._gutter.hovered and self.is_foldable(block):
                name = "chevron-right" if folded else "chevron-down"
                box = QRectF(width - 21, area.center().y() - 7, 14, 14)
                paint_icon(painter, name, box, colors["gutter_active" if folded else "gutter"])

    @paints
    def paintEvent(self, event) -> None:
        colors = code_colors()
        metrics = QFontMetricsF(self.font())
        space = metrics.horizontalAdvance(" ")
        left = self.contentOffset().x() + self.document().documentMargin()

        painter = QPainter(self.viewport())
        painter.fillRect(event.rect(), QColor(colors["background"]))
        if self.document() is not self._empty_document:
            # current line
            if self.hasFocus() and not self._cursors:
                area = self.blockBoundingGeometry(self.textCursor().block()).translated(self.contentOffset())
                painter.fillRect(
                    QRectF(0, area.top(), self.viewport().width(), area.height()), QColor(colors["line"])
                )
            x = left + space * 80
            painter.setPen(QColor(colors["ruler"]))
            painter.drawLine(int(x), event.rect().top(), int(x), event.rect().bottom())
            self._paint_guides(painter, left, space, colors)
        painter.end()

        super().paintEvent(event)

        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._hints:
            self._paint_hints(painter, colors)
            painter.setFont(self.font())
        for block, _ in self.visible_blocks():
            if self.is_folded(block):
                rect = self._marker_rect(block)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(colors["word"]))
                painter.drawRoundedRect(rect, 3, 3)
                painter.setPen(QColor(colors["text"]))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "⋯")
        if self._cursors and self.hasFocus():
            for cursor in self._cursors:
                rect = self.cursorRect(cursor)
                painter.fillRect(rect.left(), rect.top(), 2, rect.height(), QColor(colors["text"]))

    def _paint_guides(self, painter: QPainter, left: float, space: float, colors: dict) -> None:
        painter.setPen(QPen(QColor(colors["guide"]), 1))
        level = 0
        for block, area in self.visible_blocks():
            text = block.text()
            if text.strip():
                level = indentation(text)
            else:
                # empty lines continue the block that they are in
                following = block.next()
                while following.isValid() and not following.text().strip():
                    following = following.next()
                level = min(level, indentation(following.text())) if following.isValid() else 0
            for column in range(0, level, 4):
                x = int(left + column * space) + 1
                painter.drawLine(x, int(area.top()), x, int(area.bottom()))

    # names of parameters

    def _hint_font(self) -> QFont:
        font = QFont(theme.code_font)
        font.setPixelSize(max(9, round(font.pixelSize() * 0.78)))
        return font

    def set_hints(self, hints: list[tuple[int, int, str]]) -> None:
        """Takes the line, the column and the name of each one, in any order."""
        metrics = QFontMetricsF(self._hint_font())
        document = self.document()
        new = []
        for line, column, name in sorted(hints):
            block = document.findBlockByNumber(line - 1)
            if not block.isValid() or not 0 < column < block.length():
                continue
            cursor = QTextCursor(block)
            cursor.setPosition(block.position() + column)
            # typing in front of the value belongs to the value
            cursor.setKeepPositionOnInsert(True)
            text = f"{name}:"
            new.append((cursor, text, metrics.horizontalAdvance(text) + 12))
        old = {(c.position(), text) for c, text, _ in self._hints}
        now = {(c.position(), text) for c, text, _ in new}
        self._hints = new
        if old == now or self.document() is self._empty_document:
            return
        highlighter = self.document().highlighter
        highlighter.gaps = [(c, space) for c, _, space in new]
        # only the lines that are different
        for number in {document.findBlock(position).blockNumber() for position, _ in old ^ now}:
            highlighter.rehighlightBlock(document.findBlockByNumber(number))
        self.viewport().update()

    def _paint_hints(self, painter: QPainter, colors: dict) -> None:
        first = self.firstVisibleBlock().position()
        height = self.viewport().height()
        painter.setFont(self._hint_font())
        for cursor, text, space in self._hints[
            bisect_left(self._hints, first, key=lambda h: h[0].position()) :
        ]:
            if not cursor.block().isVisible():
                continue
            rect = QRectF(self.cursorRect(cursor))
            if rect.top() > height:
                break
            box = QRectF(rect.left() - space + 2, rect.top() + 2, space - 4, rect.height() - 4)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors["line"]))
            painter.drawRoundedRect(box, 3, 3)
            painter.setPen(QColor(theme.colors.muted))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    # highlights

    def set_problems(self, problems: list) -> None:
        self.problems = problems
        self._highlight()

    def set_find_matches(self, matches: list[QTextCursor]) -> None:
        self._find_matches = matches
        self._highlight()

    def _cursor_moved(self) -> None:
        self._gutter.update()
        self.viewport().update()
        self._highlight()

    def _highlight(self) -> None:
        colors = code_colors()
        selections = []

        def add(cursor: QTextCursor, color: str) -> None:
            selection = QTextEdit.ExtraSelection()
            selection.cursor = QTextCursor(cursor)
            selection.format.setBackground(QColor(color))
            selections.append(selection)

        for cursor in self._word_occurrences():
            add(cursor, colors["word"])
        current = self.textCursor()
        for cursor in self._find_matches:
            same = (
                cursor.selectionStart() == current.selectionStart()
                and cursor.selectionEnd() == current.selectionEnd()
            )
            add(cursor, colors["find_current" if same else "find"])
        for cursor in self._cursors:
            if cursor.hasSelection():
                add(cursor, colors["selection"])
        for position in self._matching_brackets():
            cursor = QTextCursor(self.document())
            cursor.setPosition(position)
            cursor.movePosition(Move.NextCharacter, Keep)
            add(cursor, colors["match"])
        for problem in self.problems:
            selection = QTextEdit.ExtraSelection()
            selection.cursor = QTextCursor(problem.cursor)
            if problem.kind == "unused":
                selection.format.setForeground(QColor(theme.colors.muted))
            else:
                selection.format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
                selection.format.setUnderlineColor(QColor(RED if problem.kind == "error" else YELLOW))
            selections.append(selection)
        if self._link:
            selection = QTextEdit.ExtraSelection()
            selection.cursor = QTextCursor(self._link)
            selection.format.setFontUnderline(True)
            selection.format.setForeground(QColor(theme.colors.accent))
            selections.append(selection)
        self.setExtraSelections(selections)

    def _word_occurrences(self) -> list[QTextCursor]:
        if self._find_matches or self._cursors:
            return []
        cursor = QTextCursor(self.textCursor())
        if not cursor.hasSelection():
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        word = cursor.selectedText()
        if not re.fullmatch(r"\w{2,}", word):
            return []
        result = []
        flags = QTextDocument.FindFlag.FindCaseSensitively | QTextDocument.FindFlag.FindWholeWords
        found = self.document().find(word, 0, flags)
        while not found.isNull() and len(result) < 500:
            result.append(found)
            found = self.document().find(word, found, flags)
        return result if len(result) > 1 else []

    def _matching_brackets(self) -> list[int]:
        position = self.textCursor().position()
        for start in (position, position - 1):
            char = self._char(start)
            if char and char in "()[]{}" and is_code(self.document(), start):
                match = self._find_bracket(start, char)
                return [start, match] if match is not None else []
        return []

    def _find_bracket(self, start: int, char: str) -> int | None:
        pairs = {"(": ")", "[": "]", "{": "}"}
        forward = char in pairs
        other = pairs[char] if forward else {v: k for k, v in pairs.items()}[char]
        step = 1 if forward else -1
        depth, position = 0, start
        limit = self.document().characterCount()
        for _ in range(20000):
            if not 0 <= position < limit:
                break
            current = self.document().characterAt(position)
            if current in (char, other) and is_code(self.document(), position):
                depth += 1 if current == char else -1
                if depth == 0:
                    return position
            position += step
        return None


def commands(editor: CodeEditor) -> list[tuple[str, str, Callable[[], None]]]:
    """Everything that is in the command palette: name, shortcut and action."""
    return [
        (tr("editor.check"), "F2", editor.check_wanted.emit),
        (tr("editor.undo"), "Ctrl+Z", editor.undo),
        (tr("editor.redo"), "Ctrl+Shift+Z", editor.redo),
        (tr("editor.selectAll"), "Ctrl+A", editor.selectAll),
        ("Add cursor above", "Ctrl+Alt+Up", lambda: editor._add_cursor_vertically(Move.Up)),
        ("Add cursor below", "Ctrl+Alt+Down", lambda: editor._add_cursor_vertically(Move.Down)),
        ("Add selection to next find match", "Ctrl+D", editor._select_next_occurrence),
        ("Change all occurrences", "Ctrl+Shift+L", lambda: editor._select_next_occurrence(True)),
        ("Copy line down", "Shift+Alt+Down", lambda: editor._copy_lines(1)),
        ("Copy line up", "Shift+Alt+Up", lambda: editor._copy_lines(-1)),
        ("Delete line", "Ctrl+Shift+K", editor._delete_lines),
        (tr("editor.picture"), "", editor.picture_wanted.emit),
        (tr("editor.docs"), "Ctrl+Q", editor.docs_popup_wanted.emit),
        (tr("editor.fix"), "Alt+Enter", editor.fix_wanted.emit),
        (tr("editor.outline"), "Ctrl+F12", editor.outline_wanted.emit),
        (tr("editor.recent"), "Ctrl+E", editor.recent_wanted.emit),
        (tr("editor.rename"), "Shift+F6", editor.rename_wanted.emit),
        (tr("editor.usages"), "Alt+F7", editor.usages_wanted.emit),
        ("Expand line selection", "Ctrl+L", editor._select_line),
        ("Find", "Ctrl+F", lambda: editor.find_wanted.emit(False)),
        ("Fold", "Ctrl+Shift+[", lambda: editor._fold_here(True)),
        (tr("editor.definition"), "F12", editor.definition_wanted.emit),
        ("Go to line", "Ctrl+G", editor.goto_wanted.emit),
        ("Indent line", "Ctrl+]", lambda: editor._indent_lines(1)),
        (tr("editor.tune"), "", editor.tune_wanted.emit),
        ("Move line down", "Alt+Down", lambda: editor._move_lines(1)),
        ("Move line up", "Alt+Up", lambda: editor._move_lines(-1)),
        ("Outdent line", "Ctrl+[", lambda: editor._indent_lines(-1)),
        ("Replace", "Ctrl+H", lambda: editor.find_wanted.emit(True)),
        ("Toggle line comment", "Ctrl+/", editor.toggle_comment),
        ("Trigger parameter hints", "Ctrl+Shift+Space", editor.signature_wanted.emit),
        ("Trigger suggest", "Ctrl+Space", lambda: editor.completion_wanted.emit(True)),
        ("Unfold", "Ctrl+Shift+]", lambda: editor._fold_here(False)),
    ]
