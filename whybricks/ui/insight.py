"""Shows what the analysis found in the editor: mistakes, names of parameters and documentation."""

import ast
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QTextCursor
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from whybricks.i18n import tr
from whybricks.python.completion import CompletionEngine, CompletionStatus
from whybricks.python.imports import add_import, remove_import
from whybricks.python.modules import CODE_ERRORS
from whybricks.ui.editor import CodeEditor
from whybricks.ui.editor_tools import CLASS, FUNCTION, VARIABLE, place_popup, tidy_docs
from whybricks.ui.highlighter import is_code
from whybricks.ui.paint import paints
from whybricks.ui.theme import RED, YELLOW, theme
from whybricks.ui.widgets import DocsBrowser, new_menu

# nobody wants to hear about a mistake in the middle of a word
GRACE = 1000
HINT_DELAY = 350
HOVER_DELAY = 450

PROBLEM_COLORS = {"error": RED, "warning": YELLOW, "unused": "#8a94a3"}


class Problem:
    def __init__(self, cursor: QTextCursor, values: dict):
        self.cursor = cursor
        self.kind: str = values["kind"]
        self.text: str = values["text"]
        self.fixes: list[dict] = values["fixes"]

    def contains(self, position: int) -> bool:
        return self.cursor.selectionStart() <= position <= self.cursor.selectionEnd()


def fix_title(fix: dict) -> str:
    if "unimport" in fix:
        return tr("fix.unimport", name=fix["unimport"])
    if "replace" in fix:
        return tr("fix.replace", name=fix["replace"])
    module, name = fix["import"]
    return tr("fix.import", name=name, module=module)


class Stripe(QWidget):
    """Marks next to the scroll bar, where the problems are."""

    def __init__(self, editor: CodeEditor):
        super().__init__(editor.verticalScrollBar())
        self._editor = editor
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        editor.verticalScrollBar().installEventFilter(self)

    def eventFilter(self, watched, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return False

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        count = max(1, self._editor.blockCount())
        # the most important ones on top
        for problem in sorted(self._editor.problems, key=lambda p: p.kind == "error"):
            y = round(problem.cursor.block().blockNumber() / count * (self.height() - 3))
            painter.fillRect(self.width() - 5, y, 5, 3, QColor(PROBLEM_COLORS[problem.kind]))


class HoverPopup(QFrame):
    """What is wrong with something, how to fix it and its documentation."""

    WIDTH = 460

    def __init__(self, window: QWidget, on_fix: Callable[[int], None]):
        super().__init__(window)
        self.setObjectName("codePopup")
        self.hide()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        self._problem = QLabel()
        self._problem.setWordWrap(True)
        self._problem.linkActivated.connect(lambda link: on_fix(int(link)))
        self._title = QLabel()
        self._title.setWordWrap(True)
        self._docs = DocsBrowser()
        self._docs.setStyleSheet("QTextBrowser { border: none; background: transparent; }")
        self._docs.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for widget in (self._problem, self._title, self._docs):
            layout.addWidget(widget)

    def fill(self, problem: Problem | None, description: dict | None) -> None:
        self._problem.setVisible(problem is not None)
        if problem:
            links = " &nbsp; ".join(
                f'<a href="{i}" style="color: {theme.colors.accent}">{fix_title(f)}</a>'
                for i, f in enumerate(problem.fixes)
            )
            text = problem.text.replace("&", "&amp;").replace("<", "&lt;")
            self._problem.setText(f"{text}<br>{links}" if links else text)
        self._title.setVisible(description is not None)
        docs = tidy_docs(description["docs"]) if description else ""
        if description:
            self._title.setText(description["title"].replace("&", "&amp;").replace("<", "&lt;"))
            self._title.setStyleSheet(f"font-family: '{theme.code_font.family()}'; font-size: 14px;")
        self._docs.setVisible(bool(docs))
        self._docs.setMarkdown(docs)
        self._docs.document().setTextWidth(self.WIDTH - 28)
        height = 16
        for widget in (self._problem, self._title):
            if not widget.isHidden():
                height += widget.heightForWidth(self.WIDTH - 20) + 6
        if docs:
            height += min(220, int(self._docs.document().size().height()) + 8)
        self.resize(self.WIDTH, height)


class Insight(QObject):
    """Asks for an analysis at the right moment and shows the result."""

    changed = Signal()

    def __init__(self, editor: CodeEditor, engine: CompletionEngine, window: QWidget):
        super().__init__(editor)
        self._editor = editor
        self._engine = engine
        self.checks = True
        self.hints = True
        # the name of the file as a module, which does not have to import from itself
        self.module = ""
        self.is_busy: Callable[[], bool] = lambda: False
        self._stripe = Stripe(editor)
        self._popup = HoverPopup(window, self._fix_from_popup)
        self._popup.installEventFilter(self)
        self._popup_problem: Problem | None = None
        self._hovered: tuple[int, int] | None = None
        self._text = ""

        self._check_timer = QTimer(self, singleShot=True, interval=GRACE)
        self._check_timer.timeout.connect(self.check)
        self._hint_timer = QTimer(self, singleShot=True, interval=HINT_DELAY)
        self._hint_timer.timeout.connect(self._find_hints)
        self._hover_timer = QTimer(self, singleShot=True, interval=HOVER_DELAY)
        self._hover_timer.timeout.connect(self._hover)
        self._hide_timer = QTimer(self, singleShot=True, interval=250)
        self._hide_timer.timeout.connect(self.hide)

        editor.textChanged.connect(self._text_changed)
        editor.document_changed.connect(self.refresh)
        editor.fix_wanted.connect(self.show_fixes)
        editor.docs_popup_wanted.connect(self.describe_at_cursor)
        editor.escape_pressed.connect(self.hide)
        editor.cursorPositionChanged.connect(self.hide)
        editor.verticalScrollBar().valueChanged.connect(self.hide)
        editor.viewport().installEventFilter(self)
        engine.status_changed.connect(self._engine_changed)

    # when to look

    def _engine_changed(self) -> None:
        if self._engine.status == CompletionStatus.READY:
            self.refresh()

    def set_options(self, checks: bool, hints: bool) -> None:
        self.checks, self.hints = checks, hints
        self.refresh()

    def refresh(self) -> None:
        """Looks at everything again, for example after another file was opened."""
        self.hide()
        self._text = self._editor.toPlainText()
        self._show([])
        self._editor.set_hints([])
        if self._editor.has_document:
            self._check_timer.start(150)
            self._hint_timer.start()

    def _text_changed(self) -> None:
        # also emitted if only colors changed
        text = self._editor.toPlainText()
        if text == self._text:
            return
        self._text = text
        self.hide()
        block = self._editor.textCursor().block()
        # these are probably being fixed right now
        left = [p for p in self._editor.problems if p.cursor.block() != block and p.cursor.hasSelection()]
        if len(left) != len(self._editor.problems):
            self._show(left)
        self._check_timer.start(GRACE)
        self._hint_timer.start()

    # mistakes

    def check(self) -> None:
        if not self.checks or not self._editor.has_document:
            self._show([])
            return
        if self.is_busy():
            self._check_timer.start(GRACE)
            return
        document, text = self._editor.document(), self._editor.toPlainText()

        def done(result: object) -> None:
            if self._editor.document() is not document or self._editor.toPlainText() != text:
                return
            problems = []
            for values in result or []:
                block = document.findBlockByNumber(values["line"] - 1)
                cursor = QTextCursor(block)
                length = block.length() - 1
                cursor.setPosition(block.position() + min(values["start"], length))
                cursor.setPosition(
                    block.position() + min(values["end"], length), QTextCursor.MoveMode.KeepAnchor
                )
                problems.append(Problem(cursor, values))
            self._show(problems)

        self._engine.request("check", text, 1, 1, done, module=self.module)

    def _show(self, problems: list[Problem]) -> None:
        self._editor.set_problems(problems)
        self._stripe.update()
        self.changed.emit()

    def next_problem(self) -> bool:
        """Goes to the next one, and starts over at the end."""
        problems = sorted(self._editor.problems, key=lambda p: p.cursor.selectionStart())
        if not problems:
            return False
        position = self._editor.textCursor().position()
        after = [p for p in problems if p.cursor.selectionStart() > position]
        problem = (after or problems)[0]
        cursor = QTextCursor(problem.cursor)
        cursor.setPosition(problem.cursor.selectionStart())
        self._editor.goto_position(cursor)
        self._show_popup(problem, None, cursor)
        return True

    def _problem_at(self, position: int) -> Problem | None:
        found = [p for p in self._editor.problems if p.contains(position)]
        return min(found, key=lambda p: p.kind != "error", default=None)

    def fixes_at_cursor(self) -> tuple[Problem | None, list[dict]]:
        cursor = self._editor.textCursor()
        problem = self._problem_at(cursor.position())
        if not problem:
            line = [p for p in self._editor.problems if p.cursor.block() == cursor.block()]
            problem = next((p for p in line if p.fixes), None)
        return problem, problem.fixes if problem else []

    def show_fixes(self) -> None:
        self.hide()
        problem, fixes = self.fixes_at_cursor()
        menu = new_menu(self._editor)
        for fix in fixes:
            menu.addAction(fix_title(fix)).triggered.connect(lambda _, fix=fix: self.apply(problem, fix))
        if not fixes:
            menu.addAction(tr("fix.none")).setEnabled(False)
        elif menu.actions():
            menu.setActiveAction(menu.actions()[0])
        rect = self._editor.cursorRect()
        menu.popup(self._editor.viewport().mapToGlobal(rect.bottomLeft()))

    def _fix_from_popup(self, index: int) -> None:
        problem = self._popup_problem
        self.hide()
        if problem:
            self.apply(problem, problem.fixes[index])

    def apply(self, problem: Problem, fix: dict) -> None:
        cursor = QTextCursor(problem.cursor)
        cursor.beginEditBlock()
        if "replace" in fix:
            cursor.insertText(fix["replace"])
        text = self._editor.toPlainText()
        if "unimport" in fix:
            self._change(cursor, remove_import(text, fix["unimport"]))
        elif "import" in fix:
            self._change(cursor, add_import(text, *fix["import"]))
        cursor.endEditBlock()
        self._editor.setFocus()
        self._check_timer.start(100)

    def _change(self, cursor: QTextCursor, edit: tuple[int, int, str] | None) -> None:
        if edit:
            start, end, text = edit
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(text)

    # names of parameters

    def _find_hints(self) -> None:
        if not self.hints or not self._editor.has_document:
            self._editor.set_hints([])
            return
        document, text = self._editor.document(), self._editor.toPlainText()

        def done(result: object) -> None:
            if self._editor.document() is not document or self._editor.toPlainText() != text:
                return
            # there are none while something is not finished, so keep what is there
            if result and result["hints"] is not None:
                self._editor.set_hints(result["hints"])
                if result["more"]:
                    self._hint_timer.start(10)

        self._engine.request("hints", text, 1, 1, done)

    # documentation

    def eventFilter(self, watched, event: QEvent) -> bool:
        kind = event.type()
        if watched is self._popup:
            if kind == QEvent.Type.Enter:
                self._hide_timer.stop()
            elif kind == QEvent.Type.Leave:
                self._hide_timer.start()
        elif kind == QEvent.Type.MouseMove and not event.buttons():
            self._mouse = event.position().toPoint()
            word = self._word_at(self._mouse)
            if word != self._hovered:
                self._hovered = word
                self._hover_timer.start() if word else self._hover_timer.stop()
                if self._popup.isVisible():
                    self._hide_timer.start()
        elif kind in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress):
            self._hover_timer.stop()
            self._hovered = None
            if self._popup.isVisible():
                self._hide_timer.start()
        return False

    def _word_at(self, point: QPoint) -> tuple[int, int] | None:
        cursor = self._editor.word_at(point)
        if not cursor:
            # mistakes are not always about a name
            cursor = self._editor.cursorForPosition(point)
            distance = abs(self._editor.cursorRect(cursor).center().x() - point.x())
            problem = self._problem_at(cursor.position()) if distance < 12 else None
            cursor = problem.cursor if problem else None
        return (cursor.selectionStart(), cursor.selectionEnd()) if cursor else None

    def _hover(self) -> None:
        if self._hovered and not self.is_busy() and self._editor.window().isActiveWindow():
            cursor = QTextCursor(self._editor.document())
            cursor.setPosition(self._hovered[0])
            self._describe(cursor, by_hand=False)

    def describe_at_cursor(self) -> None:
        cursor = self._editor.textCursor()
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        start = cursor.selectionStart()
        cursor.setPosition(start)
        self._describe(cursor, by_hand=True)

    def _describe(self, cursor: QTextCursor, by_hand: bool) -> None:
        problem = self._problem_at(cursor.position())
        document, hovered = self._editor.document(), self._hovered
        if not is_code(document, cursor.position()):
            if problem:
                self._show_popup(problem, None, cursor)
            return

        def done(result: object) -> None:
            if self._editor.document() is not document or not by_hand and self._hovered != hovered:
                return
            if result or problem:
                self._show_popup(problem, result, cursor)

        self._engine.request(
            "describe", document.toPlainText(), cursor.blockNumber() + 1, cursor.positionInBlock() + 1, done
        )

    def _show_popup(self, problem: Problem | None, description: dict | None, cursor: QTextCursor) -> None:
        self._hide_timer.stop()
        self._popup_problem = problem
        self._popup.fill(problem, description)
        place_popup(self._popup, self._editor, cursor, below=False)
        self._popup.show()
        self._popup.raise_()

    def hide(self) -> None:
        self._hover_timer.stop()
        self._hide_timer.stop()
        self._engine.cancel("describe")
        self._popup.hide()


# what is in a file


def outline(text: str) -> list[tuple[str, int, int]]:
    """Functions, classes and constants: the name with where it is in, the line and the kind."""
    try:
        tree = ast.parse(text)
    except CODE_ERRORS:
        return []
    result = []

    def add(nodes: list[ast.stmt], prefix: str) -> None:
        for node in nodes:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                result.append((f"{prefix}{node.name}()", node.lineno, FUNCTION))
            elif isinstance(node, ast.ClassDef):
                result.append((f"{prefix}{node.name}", node.lineno, CLASS))
                add(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, ast.Assign) and not prefix:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        result.append((target.id, node.lineno, VARIABLE))

    add(tree.body, "")
    return result
