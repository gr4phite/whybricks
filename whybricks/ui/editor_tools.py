"""Things that appear on top of the code editor."""

import re
from collections import Counter

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QKeyEvent, QPainter, QTextCursor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from whybricks.i18n import tr
from whybricks.python.completion import CompletionEngine
from whybricks.python.imports import add_import
from whybricks.ui.editor import CodeEditor
from whybricks.ui.highlighter import is_code
from whybricks.ui.paint import paints
from whybricks.ui.theme import alpha, paint_icon, theme
from whybricks.ui.widgets import DocsBrowser, IconButton, shadow

# hub templates, offered on the first line and in the new file dialog
TEMPLATES = {
    "technichub": ("TechnicHub", ["Motor"]),
    "cityhub": ("CityHub", ["DCMotor", "Light"]),
    "movehub": ("MoveHub", ["Motor", "ColorDistanceSensor"]),
    "inventorhub": ("InventorHub", ["Motor", "ColorSensor", "UltrasonicSensor"]),
    "primehub": ("PrimeHub", ["Motor", "ColorSensor", "UltrasonicSensor", "ForceSensor"]),
    "essentialhub": ("EssentialHub", ["Motor", "ColorSensor", "ColorLightMatrix"]),
    "ev3": (
        "EV3Brick",
        ["Motor", "ColorSensor", "GyroSensor", "InfraredSensor", "TouchSensor", "UltrasonicSensor"],
    ),
}


# classes that nobody calls
ENUMS = {"Port", "Direction", "Stop", "Button", "Side", "Axis", "Icon"}

SNIPPETS = {
    "loop": "while True:\n    |\n    wait(10)",
    "repeat": "for i in range(|):\n    pass",
    "function": "def |():\n    pass",
    "position": 'print("x:", |, "y:", y, "heading:", hub.imu.heading())',
    "pressed": "while not hub.buttons.pressed():\n    wait(10)|",
}
# for something that is already there: robot.distance().print
POSTFIXES = {
    "print": "print($)|",
    "len": "len($)|",
    "if": "if $:\n    |",
    "ifnot": "if not $:\n    |",
    "while": "while $:\n    |",
    "return": "return $|",
    "for": "for item in $:\n    |",
}


def make_template(hub: str) -> str:
    hub_class, devices = TEMPLATES[hub]
    module = "ev3devices" if hub == "ev3" else "pupdevices"
    return f"""from pybricks.hubs import {hub_class}
from pybricks.{module} import {", ".join(devices)}
from pybricks.parameters import Button, Color, Direction, Port, Side, Stop
from pybricks.robotics import DriveBase
from pybricks.tools import wait, StopWatch

hub = {hub_class}()

"""


# kinds of things in lists, with the numbers that code completion uses
FUNCTION, VARIABLE, CLASS, FILE, CODE = 1, 4, 5, 20, 27
KIND_ICONS = {
    FUNCTION: ("function", "#8764b8"),
    VARIABLE: ("variable", "#c2540a"),
    CLASS: ("cube", "#d67e00"),
    8: ("archive", "#5f6b7c"),
    9: ("build", "#5f6b7c"),
    17: ("key", "#5f6b7c"),
    FILE: ("document", "#5f6b7c"),
    CODE: ("code", "#5f6b7c"),
}


def fuzzy_score(pattern: str, text: str) -> int | None:
    """Lower is better, None means that it does not match."""
    if not pattern:
        return 0
    lower, wanted = text.lower(), pattern.lower()
    if text.startswith(pattern):
        return 0
    if lower.startswith(wanted):
        return 1
    position = -1
    gaps = 0
    for char in wanted:
        found = lower.find(char, position + 1)
        if found < 0:
            return None
        gaps += found - position - 1
        position = found
    return 2 + gaps


def match_score(pattern: str, item: dict) -> float | None:
    """How well a completion fits. Lower is better, None means that it does not."""
    label = item["label"]
    if item.get("best"):
        # Port.A for "Port", "A" or "po"
        name, _, value = label.partition(".")
        scores = [fuzzy_score(pattern, t) for t in (label, value) if t]
        scores = [s for s in scores if s is not None and s < 3]
        return min(scores) - 2 if scores else None
    score = fuzzy_score(pattern, label)
    if score is None:
        return None
    if score > 1:
        # sw for StopWatch, and da for drive_angle
        humps = "".join(re.findall(r"[A-Z]|(?:^|_)[a-z]", label)).replace("_", "").lower()
        if humps.startswith(pattern.lower()):
            score = 1.5
        else:
            score += 2
    if item.get("module"):
        score += 0.6
    if item["kind"] == 27:
        score += 1
    return score


def matched_letters(pattern: str, label: str) -> set[int]:
    """Which letters to show in bold."""
    lower, wanted = label.lower(), pattern.lower()
    start = lower.find(wanted)
    if start >= 0:
        return set(range(start, start + len(wanted)))
    result, position = set(), -1
    for char in wanted:
        position = lower.find(char, position + 1)
        if position < 0:
            return set()
        result.add(position)
    return result


class _CompletionDelegate(QStyledItemDelegate):
    pattern = ""

    def sizeHint(self, option, index) -> QSize:
        return QSize(100, 24 + 2 * theme.zoom)

    @paints
    def paint(self, painter: QPainter, option, index) -> None:
        item = index.data(Qt.ItemDataRole.UserRole)
        c = theme.colors
        selected = index.row() == self.parent().currentRow()
        if selected:
            painter.fillRect(option.rect, QColor(c.active))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        name, color = KIND_ICONS.get(item["kind"], ("variable", "#5f6b7c"))
        top = option.rect.center().y() - 7
        paint_icon(
            painter, name, QRectF(option.rect.left() + 4, top, 14, 14), c.on_active if selected else color
        )
        area = option.rect.adjusted(23, 0, -6, 0)
        vertical = Qt.AlignmentFlag.AlignVCenter
        if where := item.get("module") or item.get("detail"):
            painter.setFont(self.parent().font())
            painter.setPen(QColor(c.on_active if selected else c.muted))
            used = QFontMetricsF(theme.code_font).horizontalAdvance(item["label"]) + 16
            where = painter.fontMetrics().elidedText(
                where, Qt.TextElideMode.ElideRight, int(area.width() - used)
            )
            painter.drawText(area, vertical | Qt.AlignmentFlag.AlignRight, where)
        font = theme.code_font
        x = area.left()
        matched = matched_letters(self.pattern, item["label"])
        for i, char in enumerate(item["label"]):
            font.setBold(i in matched)
            painter.setFont(font)
            painter.setPen(QColor(c.on_active if selected else c.accent if i in matched else c.text))
            painter.drawText(QRectF(x, area.top(), 100, area.height()), vertical, char)
            x += painter.fontMetrics().horizontalAdvance(char)


class CompletionPopup(QFrame):
    opened = Signal()

    def __init__(self, editor: CodeEditor, engine: CompletionEngine, window: QWidget):
        super().__init__(window)
        self.setObjectName("codePopup")
        self.hide()
        self._editor = editor
        self._engine = engine
        self._items: list[dict] = []
        self._show_details = False
        self._start = 0

        row = QHBoxLayout(self)
        row.setContentsMargins(1, 1, 1, 1)
        row.setSpacing(0)
        self._list = QListWidget()
        self._list.setStyleSheet("QListWidget { border: none; background: transparent; }")
        self._delegate = _CompletionDelegate(self._list)
        self._list.setItemDelegate(self._delegate)
        # what was chosen before is more likely to be chosen again
        self._chosen: Counter[str] = Counter()
        self.module = ""
        self._list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.currentRowChanged.connect(self._update_details)
        self._list.itemClicked.connect(lambda _: self._accept())
        row.addWidget(self._list)
        self._details = DocsBrowser()
        self._details.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._details.setFixedWidth(400)
        self._details.setStyleSheet("QTextBrowser { border: none; background: transparent; padding: 4px; }")
        row.addWidget(self._details)

        editor.completion_wanted.connect(self.request)
        editor.cursorPositionChanged.connect(self._cursor_moved)
        editor.verticalScrollBar().valueChanged.connect(self.close_popup)

    def _prefix(self) -> str:
        cursor = self._editor.textCursor()
        before = cursor.block().text()[: cursor.positionInBlock()]
        return re.search(r"\w*$", before).group()

    def request(self, explicit: bool) -> None:
        if explicit and self.isVisible():
            self._show_details = not self._show_details
            self._place()
            return
        cursor = self._editor.textCursor()
        prefix = self._prefix()
        before = cursor.block().text()[: cursor.positionInBlock() - len(prefix)]
        if not explicit:
            if not prefix and not before.endswith("."):
                self.close_popup()
                return
            if prefix[:1].isdigit() or not is_code(self._editor.document(), cursor.position()):
                self.close_popup()
                return
            start = cursor.position() - len(prefix)
            if self.isVisible() and start == self._start:
                # the result for the first letter already has everything
                self._filter()
                return

        self._start = cursor.position() - len(prefix)
        position = cursor.position()
        document = self._editor.document()

        def show(result: object) -> None:
            if self._editor.document() is not document or not self._editor.hasFocus():
                return
            # the user may have typed more by now
            now = self._editor.textCursor().position()
            if now < self._start or now < position or now - len(self._prefix()) != self._start:
                return
            self._items = self._templates() + self._snippets() + (result or [])
            self._filter()

        text = document.toPlainText()
        self._engine.request(
            "complete", text, cursor.blockNumber() + 1, cursor.positionInBlock() + 1, show, module=self.module
        )

    def _snippets(self) -> list[dict]:
        """Things to type less. The | is where the cursor goes."""
        cursor = self._editor.textCursor()
        prefix = self._prefix()
        before = cursor.block().text()[: cursor.positionInBlock() - len(prefix)]
        if not prefix:
            return []
        if match := re.search(r"[\w.]+(?:\([^()]*\))?(?=\.$)", before):
            expression = match[0]
            return [
                {"label": name, "insertText": text.replace("$", expression), "kind": 27,
                 "detail": text.replace("$", expression).split("\n")[0].replace("|", ""),
                 "remove": len(expression) + 1}
                for name, text in POSTFIXES.items()
                if name in ("print", "len") or before[: match.start()].strip() == ""
            ]  # fmt: skip
        if before.strip():
            return []
        return [
            {"label": name, "insertText": text, "kind": 27, "detail": tr("editor.snippet")}
            for name, text in SNIPPETS.items()
        ]

    def _templates(self) -> list[dict]:
        cursor = self._editor.textCursor()
        line = cursor.block().text()
        if cursor.blockNumber() or line.strip() != self._prefix():
            return []
        return [
            {"label": name, "insertText": text, "kind": 27, "documentation": {"value": f"```\n{text}\n```"}}
            for name, text in ((hub, make_template(hub)) for hub in TEMPLATES)
        ]

    def _filter(self) -> None:
        prefix = self._prefix()
        scored = []
        for i, item in enumerate(self._items):
            score = match_score(prefix, item)
            if score is not None:
                score -= min(0.5, 0.1 * self._chosen[item["label"]])
            scored.append((score, i, item))
        self._delegate.pattern = prefix
        matches = [
            item for score, _, item in sorted((s for s in scored if s[0] is not None), key=lambda s: s[:2])
        ]
        # there is nothing left to complete, unless it does more than that
        only = matches[0] if len(matches) == 1 else {}
        is_done = only.get("label") == prefix and only["kind"] != CODE and not only.get("module")
        if not matches or is_done:
            self.close_popup()
            return
        self._list.clear()
        for item in matches[:300]:
            entry = QListWidgetItem()
            entry.setData(Qt.ItemDataRole.UserRole, item)
            entry.setData(Qt.ItemDataRole.AccessibleTextRole, item["label"])
            self._list.addItem(entry)
        self._list.setCurrentRow(0)
        self._place()
        self.opened.emit()
        self.show()
        self.raise_()

    def _place(self) -> None:
        self._details.setVisible(self._show_details)
        self._update_details()
        height = min(12, self._list.count()) * (24 + 2 * theme.zoom) + 4
        if self._show_details:
            height = max(height, 200)
        self._list.setFixedWidth(430)
        self.resize(430 + (400 if self._show_details else 0) + 2, height)
        cursor = QTextCursor(self._editor.document())
        cursor.setPosition(self._start)
        place_popup(self, self._editor, cursor, below=True)

    def _update_details(self) -> None:
        item = self._list.currentItem()
        if item and self._show_details:
            text = (item.data(Qt.ItemDataRole.UserRole).get("documentation") or {}).get("value", "")
            self._details.setMarkdown(tidy_docs(text))

    def _cursor_moved(self) -> None:
        if self.isVisible():
            position = self._editor.textCursor().position()
            if position < self._start or position - len(self._prefix()) != self._start:
                self.close_popup()

    def handle_key(self, event: QKeyEvent) -> bool:
        if not self.isVisible() or event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            return False
        row, count = self._list.currentRow(), self._list.count()
        moves = {
            Qt.Key.Key_Up: (row - 1) % count,
            Qt.Key.Key_Down: (row + 1) % count,
            Qt.Key.Key_PageUp: max(0, row - 11),
            Qt.Key.Key_PageDown: min(count - 1, row + 11),
        }
        if event.key() in moves:
            self._list.setCurrentRow(moves[event.key()])
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
            self._accept()
        elif event.key() == Qt.Key.Key_Escape:
            self.close_popup()
        else:
            return False
        return True

    def _accept(self) -> None:
        item = self._list.currentItem().data(Qt.ItemDataRole.UserRole)
        length = len(self._prefix()) + item.get("remove", 0)
        self._chosen[item["label"]] += 1
        self.close_popup()
        cursor = self._editor.textCursor()
        line = cursor.block().text()
        indent = line[: len(line) - len(line.lstrip())]
        text = item["insertText"]
        if item["kind"] == 27:
            text = text.replace("\n", f"\n{indent}")
        is_call = item["kind"] in (1, 5) and self._wants_brackets(line, cursor.positionInBlock())
        if is_call:
            text += "(|)"
        before, _, after = text.partition("|") if is_call or item["kind"] == 27 else (text, "", "")

        def insert(cursor: QTextCursor) -> None:
            cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, length)
            cursor.insertText(before + after)
            cursor.movePosition(QTextCursor.MoveOperation.Left, n=len(after))

        cursor.beginEditBlock()
        self._editor.edit(insert)
        if module := item.get("module"):
            name = item["label"].partition(".")[0]
            if edit := add_import(self._editor.toPlainText(), module, name):
                start, end, new = edit
                place = QTextCursor(self._editor.document())
                place.setPosition(start)
                place.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
                place.insertText(new)
        cursor.endEditBlock()
        self._editor.ensureCursorVisible()
        if is_call:
            self._editor.signature_wanted.emit()

    def _wants_brackets(self, line: str, column: int) -> bool:
        """Not for imports and decorators, or if there are some already."""
        if re.match(r"\s*(from|import|@|class\b|except\b)", line) or line[column : column + 1] == "(":
            return False
        # classes with fixed values, such as Port
        name = re.search(r"\w*$", line[:column])[0]
        current = self._list.currentItem()
        label = current.data(Qt.ItemDataRole.UserRole)["label"] if current else name
        return label not in ENUMS

    def close_popup(self) -> None:
        self._engine.cancel("complete")
        self.hide()


class SignaturePopup(QFrame):
    def __init__(self, editor: CodeEditor, engine: CompletionEngine, window: QWidget):
        super().__init__(window)
        self.setObjectName("codePopup")
        self.hide()
        self._editor = editor
        self._engine = engine
        self._row = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        self._signature = QLabel()
        self._signature.setWordWrap(True)
        layout.addWidget(self._signature)
        self._docs = DocsBrowser()
        self._docs.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._docs.setStyleSheet("QTextBrowser { border: none; background: transparent; }")
        layout.addWidget(self._docs)

        editor.signature_wanted.connect(self.request)
        editor.cursorPositionChanged.connect(self._cursor_moved)
        editor.escape_pressed.connect(self.close_popup)
        editor.verticalScrollBar().valueChanged.connect(self.close_popup)

    def request(self) -> None:
        cursor = self._editor.textCursor()
        if not is_code(self._editor.document(), cursor.position()):
            return
        document = self._editor.document()
        self._engine.request(
            "signature",
            document.toPlainText(),
            cursor.blockNumber() + 1,
            cursor.positionInBlock() + 1,
            lambda result: self._show(result) if self._editor.document() is document else None,
        )

    def _show(self, result: object) -> None:
        signatures = (result or {}).get("signatures")
        if not signatures or not self._editor.hasFocus():
            self.hide()
            return
        self._row = self._editor.textCursor().blockNumber()
        signature = signatures[0]
        active = signature.get("activeParameter", 0)
        text = signature["label"].replace("&", "&amp;").replace("<", "&lt;")
        parameters = signature["parameters"]
        docs = signature.get("documentation", {}).get("value", "")
        if active is not None and active < len(parameters):
            name = parameters[active]["label"].replace("&", "&amp;").replace("<", "&lt;")
            text = text.replace(name, f'<b style="color: {theme.colors.accent}">{name}</b>', 1)
            description = parameters[active].get("documentation", {}).get("value", "")
            if description:
                docs = f"**{parameters[active]['label'].split(':')[0]}**: {description}\n\n{docs}"
        self._signature.setText(text)
        self._signature.setFont(theme.code_font)
        self._signature.setStyleSheet(f"font-family: '{theme.code_font.family()}'; font-size: 15px;")
        self._docs.setMarkdown(tidy_docs(docs))
        self._docs.setVisible(bool(docs))
        self.resize(480, self._signature.heightForWidth(462) + (146 if docs else 0) + 16)
        place_popup(self, self._editor, self._editor.textCursor(), below=False)
        self.show()
        self.raise_()

    def _cursor_moved(self) -> None:
        if self.isVisible():
            if self._editor.textCursor().blockNumber() != self._row:
                self.close_popup()
            else:
                # another parameter, or no longer in the brackets
                self.request()

    def close_popup(self) -> None:
        self._engine.cancel("signature")
        self.hide()


def tidy_docs(text: str) -> str:
    """Makes docstrings nicer to read as Markdown."""
    text = re.sub(r"^(\w[\w ]*)\n-{3,}$", r"**\1**\n", text, flags=re.MULTILINE)
    return re.sub(r":\w+:`(?:([^`<]+?)\s*<[^`>]*>|\.?([^`]+))`", lambda m: f"`{m[1] or m[2]}`", text)


def place_popup(popup: QWidget, editor: CodeEditor, cursor: QTextCursor, below: bool) -> None:
    """Puts a popup next to the text, wherever there is enough space."""
    window = popup.parentWidget()
    rect = editor.cursorRect(cursor)
    top = editor.viewport().mapTo(window, rect.topLeft())
    bottom = top.y() + rect.height()
    fits_below = bottom + popup.height() <= window.height()
    fits_above = popup.height() <= top.y()
    if below:
        below = fits_below or not fits_above
    else:
        below = not fits_above and fits_below
    x = max(0, min(top.x(), window.width() - popup.width() - 4))
    popup.move(QPoint(x, bottom if below else max(0, top.y() - popup.height())))


class FindBar(QFrame):
    """Find and replace."""

    def __init__(self, editor: CodeEditor, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("codePopup")
        self._editor = editor
        self._matches: list[QTextCursor] = []
        shadow(self, 12, 2)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 4, 4)
        layout.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(2)
        self._find = QLineEdit()
        self._find.setPlaceholderText(tr("editor.find"))
        self._find.setAccessibleName(tr("editor.find"))
        self._find.setFixedWidth(230)
        row.addWidget(self._find)
        self._options = {}
        for key, text, tooltip in (
            ("case", "Aa", "Match case"),
            ("word", "ab", "Match whole word"),
            ("regex", ".*", "Use regular expression"),
        ):
            option = _Option(text, tooltip)
            option.toggled.connect(self._search)
            self._options[key] = option
            row.addWidget(option)
        self._count = QLabel()
        self._count.setFixedWidth(84)
        row.addWidget(self._count)
        row.addWidget(IconButton("arrow-up", "Previous match (Shift+F3)", lambda: self.step(-1)))
        row.addWidget(IconButton("arrow-down", "Next match (F3)", lambda: self.step(1)))
        row.addWidget(IconButton("cross", tr("close"), self.close_bar))
        layout.addLayout(row)

        self._replace_row = QWidget()
        row = QHBoxLayout(self._replace_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self._replace = QLineEdit()
        self._replace.setPlaceholderText(tr("editor.replace"))
        self._replace.setAccessibleName(tr("editor.replace"))
        self._replace.setFixedWidth(230)
        row.addWidget(self._replace)
        row.addWidget(IconButton("exchange", "Replace", self.replace_one))
        row.addWidget(IconButton("swap-vertical", "Replace all", self.replace_all))
        row.addStretch()
        layout.addWidget(self._replace_row)

        self._find.textChanged.connect(self._search)
        self._find.installEventFilter(self)
        self._replace.installEventFilter(self)
        editor.textChanged.connect(self._text_changed)
        self.hide()

    def open_bar(self, replace: bool) -> None:
        self._replace_row.setVisible(replace)
        cursor = self._editor.textCursor()
        text = cursor.selectedText()
        if text and " " not in text:
            self._find.setText(text)
        self.show()
        self.adjustSize()
        self.place()
        self.raise_()
        self._find.setFocus()
        self._find.selectAll()
        self._search()

    def place(self) -> None:
        self.move(self.parentWidget().width() - self.width() - 30, 0)

    def close_bar(self) -> None:
        self.hide()
        self._matches = []
        self._editor.set_find_matches([])
        self._editor.setFocus()

    def eventFilter(self, watched, event: QEvent) -> bool:
        if event.type() == QEvent.Type.KeyPress:
            shift = event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            if event.key() == Qt.Key.Key_Escape:
                self.close_bar()
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_F3):
                if watched is self._replace and event.key() != Qt.Key.Key_F3:
                    self.replace_one()
                else:
                    self.step(-1 if shift else 1)
                return True
        return False

    def _pattern(self) -> re.Pattern | None:
        text = self._find.text()
        if not text:
            return None
        if not self._options["regex"].isChecked():
            text = re.escape(text)
        if self._options["word"].isChecked():
            text = rf"\b(?:{text})\b"
        flags = re.MULTILINE | (0 if self._options["case"].isChecked() else re.IGNORECASE)
        try:
            return re.compile(text, flags)
        except re.error:
            return None

    def _text_changed(self) -> None:
        if self.isVisible():
            self._search(move=False)

    def _search(self, *_: object, move: bool = True) -> None:
        pattern = self._pattern()
        document = self._editor.document()
        self._matches = []
        if pattern:
            text = document.toPlainText()
            # Qt counts in UTF-16, which matters for emojis
            wide = [0]
            for char in text:
                wide.append(wide[-1] + (2 if ord(char) > 0xFFFF else 1))
            for match in pattern.finditer(text):
                if match.end() > match.start():
                    cursor = QTextCursor(document)
                    cursor.setPosition(wide[match.start()])
                    cursor.setPosition(wide[match.end()], QTextCursor.MoveMode.KeepAnchor)
                    self._matches.append(cursor)
                if len(self._matches) >= 5000:
                    break
        if move and self._matches:
            start = self._editor.textCursor().selectionStart()
            self._select(next((i for i, m in enumerate(self._matches) if m.selectionStart() >= start), 0))
        self._editor.set_find_matches(self._matches)
        self._update_count()

    def _current(self) -> int | None:
        cursor = self._editor.textCursor()
        key = (cursor.selectionStart(), cursor.selectionEnd())
        return next(
            (i for i, m in enumerate(self._matches) if (m.selectionStart(), m.selectionEnd()) == key), None
        )

    def _select(self, index: int) -> None:
        self._editor._unfold_to(self._matches[index].block())
        self._editor.setTextCursor(self._matches[index])
        self._editor.ensureCursorVisible()

    def _update_count(self) -> None:
        if not self._matches:
            self._count.setText(tr("editor.noResults") if self._find.text() else "")
            return
        current = self._current()
        self._count.setText(f"{'?' if current is None else current + 1} of {len(self._matches)}")

    def step(self, direction: int) -> None:
        if not self._matches:
            return
        current = self._current()
        if current is None:
            position = self._editor.textCursor().position()
            following = [i for i, m in enumerate(self._matches) if m.selectionStart() >= position]
            index = following[0] if following and direction > 0 else (following[0] - 1 if following else -1)
            if direction > 0 and not following:
                index = 0
        else:
            index = current + direction
        self._select(index % len(self._matches))
        self._update_count()

    def _replacement(self, cursor: QTextCursor) -> str:
        if not self._options["regex"].isChecked():
            return self._replace.text()
        # Monaco uses $1 for groups
        template = re.sub(r"\$(\d)", r"\\\1", self._replace.text())
        text = cursor.selectedText().replace(" ", "\n")
        try:
            return self._pattern().sub(template, text, count=1)
        except (re.error, IndexError):
            return self._replace.text()

    def replace_one(self) -> None:
        current = self._current()
        if current is None:
            self.step(1)
            return
        cursor = self._editor.textCursor()
        cursor.insertText(self._replacement(self._matches[current]))
        self._editor.setTextCursor(cursor)
        self._search()

    def replace_all(self) -> None:
        cursor = self._editor.textCursor()
        cursor.beginEditBlock()
        for match in reversed(list(self._matches)):
            match.insertText(self._replacement(match))
        cursor.endEditBlock()
        self._search(move=False)


class _Option(IconButton):
    def __init__(self, text: str, tooltip: str):
        super().__init__("", tooltip, lambda: None)
        self._text = text
        self.setCheckable(True)
        self.setFixedSize(26, 26)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = theme.colors
        if self.isChecked() or self.underMouse() or self.hasFocus():
            painter.setPen(QColor(c.active) if self.isChecked() or self.hasFocus() else Qt.PenStyle.NoPen)
            painter.setBrush(alpha(c.active, 0.25 if self.isChecked() else 0.1))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 3, 3)
        painter.setPen(QColor(c.text))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._text)


class QuickInput(QFrame):
    """The box at the top for the command palette and to go to a line."""

    def __init__(self, editor: CodeEditor, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("codePopup")
        self._editor = editor
        self._commands: list[tuple] = []
        shadow(self, 16, 4)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self._input = QLineEdit()
        self._input.textChanged.connect(self._changed)
        self._input.installEventFilter(self)
        layout.addWidget(self._input)
        self._list = QListWidget()
        self._list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._list.itemClicked.connect(lambda _: self._accept())
        self._delegate = _CompletionDelegate(self._list)
        self._list.setItemDelegate(self._delegate)
        layout.addWidget(self._list)
        self.setFixedWidth(500)
        self.hide()

    def open_palette(self, commands: list[tuple], placeholder: str = "") -> None:
        """Shows things to choose from: their name, something about them, what to do and the kind."""
        self._commands = commands
        self._open(placeholder or tr("editor.palette"))

    def open_goto(self) -> None:
        self._commands = []
        self._open(f"Line number, up to {self._editor.blockCount()}")

    def _open(self, placeholder: str) -> None:
        self._input.setPlaceholderText(placeholder)
        self._input.setAccessibleName(placeholder)
        self._input.clear()
        self._list.setVisible(bool(self._commands))
        self._changed("")
        self.adjustSize()
        if self._commands:
            self.resize(500, 330)
        self.move((self.parentWidget().width() - self.width()) // 2, 0)
        self.show()
        self.raise_()
        self._input.setFocus()

    def _changed(self, text: str) -> None:
        if not self._commands:
            if match := re.match(r"\s*(\d+)", text):
                self._editor.goto_line(int(match[1]), select=False)
                self._input.setFocus()
            return
        self._list.clear()
        self._delegate.pattern = text.replace(" ", "")
        scored = ((fuzzy_score(self._delegate.pattern, c[0]), *c) for c in self._commands)
        found = sorted((s for s in scored if s[0] is not None), key=lambda s: s[0])
        for _, name, details, run, *kind in found[:200]:
            item = QListWidgetItem()
            entry = {"label": name, "detail": details, "kind": kind[0] if kind else CODE, "run": run}
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{name} {details}")
            self._list.addItem(item)
        self._list.setCurrentRow(0)

    def _accept(self) -> None:
        item = self._list.currentItem()
        self._close()
        if self._commands and item:
            item.data(Qt.ItemDataRole.UserRole)["run"]()

    def _close(self) -> None:
        self.hide()
        self._editor.setFocus()

    def eventFilter(self, watched, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusOut and self.isVisible():
            self.hide()
        if event.type() != QEvent.Type.KeyPress:
            return False
        row, count = self._list.currentRow(), max(1, self._list.count())
        if event.key() == Qt.Key.Key_Escape:
            self._close()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._accept()
        elif event.key() == Qt.Key.Key_Up:
            self._list.setCurrentRow((row - 1) % count)
        elif event.key() == Qt.Key.Key_Down:
            self._list.setCurrentRow((row + 1) % count)
        else:
            return False
        return True
