"""The editor with its tabs, and everything about open files."""

import json
import logging
import re
from collections.abc import Callable
from keyword import iskeyword
from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QTextCursor
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QScrollArea,
    QSizePolicy,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from whybricks.files import FileStorage
from whybricks.i18n import tr
from whybricks.python.completion import CompletionEngine
from whybricks.python.docs import find_docs
from whybricks.settings import read_json
from whybricks.ui.dialogs import TextDialog
from whybricks.ui.editor import CodeEditor, commands, make_document
from whybricks.ui.editor_tools import CODE, FILE, CompletionPopup, FindBar, QuickInput, SignaturePopup
from whybricks.ui.insight import Insight, outline
from whybricks.ui.paint import paints
from whybricks.ui.panels import Welcome
from whybricks.ui.theme import theme
from whybricks.ui.widgets import IconButton, clear_layout, plain

logger = logging.getLogger(__name__)

SAVE_DELAY = 1000


class Tab(QAbstractButton):
    close_wanted = Signal(str)

    def __init__(self, name: str, active: bool):
        super().__init__()
        self.name = name
        self.active = active
        self.setAccessibleName(name)
        self.setToolTip(plain(name))
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close = IconButton(
            "cross", tr("editor.closeFile.tooltip", fileName=name), self._did_click_close
        )
        self._close.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._close.setFixedSize(24, 24)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 5, 0)
        row.addStretch()
        row.addWidget(self._close)

    def _did_click_close(self) -> None:
        self.close_wanted.emit(self.name)

    def sizeHint(self) -> QSize:
        return QSize(min(150, self.fontMetrics().horizontalAdvance(self.name) + 44), 30)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            self.close_wanted.emit(self.name)
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Delete:
            self.close_wanted.emit(self.name)
            return
        super().keyPressEvent(event)

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            self.update()
        return super().event(event)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        c = theme.colors
        painter.setPen(QColor(c.accent if self.active or self.underMouse() or self.hasFocus() else c.text))
        width = self.width() - 40
        text = self.fontMetrics().elidedText(self.name, Qt.TextElideMode.ElideRight, width + 2)
        painter.drawText(QRectF(10, 0, width + 4, 30), Qt.AlignmentFlag.AlignVCenter, text)
        painter.fillRect(self.width() - 1, 0, 1, 30, QColor(c.divider))
        if self.active:
            painter.fillRect(0, 27, self.width() - 1, 3, QColor(c.accent))


class TabBar(QWidget):
    open_wanted = Signal(str)
    close_wanted = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("tabbar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAccessibleName(tr("editor.tablist.label"))
        content = QWidget()
        self._row = QHBoxLayout(content)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(0)
        self._area = QScrollArea()
        self._area.setWidgetResizable(True)
        self._area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._area.setWidget(content)
        self._area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.addWidget(self._area)

    def wheelEvent(self, event) -> None:
        bar = self._area.horizontalScrollBar()
        bar.setValue(bar.value() - (event.angleDelta().y() or event.angleDelta().x()) // 2)

    def update_tabs(self, names: list[str], active: str | None) -> None:
        clear_layout(self._row)
        current = None
        for name in names:
            tab = Tab(name, name == active)
            tab.clicked.connect(lambda _, name=name: self.open_wanted.emit(name))
            tab.close_wanted.connect(self.close_wanted)
            self._row.addWidget(tab)
            if name == active:
                current = tab
        self._row.addStretch()
        self.setFixedHeight(36 if names else 6)
        if current:
            QTimer.singleShot(0, lambda: current.isVisible() and self._area.ensureWidgetVisible(current))


class OpenFile:
    def __init__(self, name: str, text: str, parent: QWidget):
        self.name = name
        self.document = make_document(text, parent)
        # Qt also considers a document modified after changing the font
        self.saved_text = self.text
        self.position = self.anchor = self.scroll = 0

    @property
    def text(self) -> str:
        return self.document.toPlainText()

    @property
    def is_modified(self) -> bool:
        return self.text != self.saved_text


class EditorPanel(QWidget):
    active_changed = Signal(object)
    failed = Signal(str, object)
    file_in_use = Signal(str)
    changed_externally = Signal(str)
    # a page of the documentation
    docs_wanted = Signal(str)
    # there is nowhere to go for this name
    no_definition = Signal(str)
    cannot_rename = Signal(str)

    def __init__(self, storage: FileStorage, engine: CompletionEngine, settings: QSettings, window: QWidget):
        super().__init__()
        self._storage = storage
        self._settings = settings
        self._engine = engine
        self._files: dict[str, OpenFile] = {}
        # in the order that they were used last
        self._history: list[str] = []
        self.active: str | None = None
        # not before the list from last time was read
        self._can_remember = False

        self.tabs = TabBar()
        self.tabs.open_wanted.connect(self.open)
        self.tabs.close_wanted.connect(self.close_file)
        self.editor = CodeEditor()
        self._stack = QWidget()
        self._stack_layout = QStackedLayout(self._stack)
        self.welcome = Welcome()
        self._stack_layout.addWidget(self.welcome)
        self._stack_layout.addWidget(self.editor)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.tabs)
        layout.addWidget(self._stack, 1)

        self._completion = CompletionPopup(self.editor, engine, window)
        self._signature = SignaturePopup(self.editor, engine, window)
        self.editor.key_filter = self._completion.handle_key
        self.find_bar = FindBar(self.editor, self._stack)
        self.quick_input = QuickInput(self.editor, self._stack)
        self.editor.find_wanted.connect(self.find_bar.open_bar)
        self.editor.definition_wanted.connect(self.find_definition)
        self.editor.goto_wanted.connect(self.quick_input.open_goto)
        # they would cover each other
        self._completion.opened.connect(self._signature.close_popup)
        self.insight = Insight(self.editor, engine, window)
        self.insight.is_busy = lambda: self._completion.isVisible() or self._signature.isVisible()
        self.editor.rename_wanted.connect(self.rename)
        self.editor.usages_wanted.connect(self.find_usages)
        self.editor.outline_wanted.connect(self.show_outline)
        self.editor.recent_wanted.connect(self.show_recent)
        self.editor.search_wanted.connect(self.search_everywhere)
        self.editor.palette_wanted.connect(lambda: self.quick_input.open_palette(commands(self.editor)))
        self.editor.installEventFilter(self)

        self._save_timer = QTimer(self, singleShot=True, interval=SAVE_DELAY)
        self._save_timer.timeout.connect(self.save)
        self.editor.textChanged.connect(self._text_changed)
        storage.changed_externally.connect(self._changed_externally)
        storage.renamed.connect(self._renamed)
        storage.list_changed.connect(self._close_missing)
        self._update()

    def eventFilter(self, watched, event: QEvent) -> bool:
        if event.type() == QEvent.Type.FocusOut:
            self._completion.close_popup()
            self._signature.close_popup()
        return False

    def resizeEvent(self, event) -> None:
        QTimer.singleShot(0, self.find_bar.place)

    # files

    def is_open(self, name: str) -> bool:
        return name in self._files

    def open(self, name: str) -> bool:
        if name not in self._files:
            if not self._storage.lock(name):
                self.file_in_use.emit(name)
                return False
            try:
                text = self._storage.read(name)
            except (OSError, UnicodeDecodeError) as e:
                self._storage.unlock(name)
                self.failed.emit("notifications.editor.failedToOpenFile", e)
                return False
            self._storage.watch(name)
            file = OpenFile(name, text, self)
            state = self._load_states().get(name, {})
            limit = file.document.characterCount() - 1
            file.position = min(limit, state.get("position", 0))
            file.anchor = min(limit, state.get("anchor", 0))
            file.scroll = state.get("scroll", 0)
            self._files[name] = file
        self._activate(name)
        return True

    def _activate(self, name: str | None) -> None:
        self._remember_state()
        self.active = name
        self._completion.close_popup()
        self._signature.close_popup()
        if name is None:
            self.find_bar.hide()
            self.editor.open_document(None)
        else:
            if name in self._history:
                self._history.remove(name)
            self._history.append(name)
            file = self._files[name]
            # this is not a change of the file
            self.editor.blockSignals(True)
            self.editor.open_document(file.document)
            cursor = QTextCursor(file.document)
            cursor.setPosition(file.anchor)
            cursor.setPosition(file.position, QTextCursor.MoveMode.KeepAnchor)
            self.editor.setTextCursor(cursor)
            self.editor.blockSignals(False)
            self.editor.verticalScrollBar().setValue(file.scroll)
        self._update()
        self.insight.refresh()
        if name:
            # it can only get the focus after it is visible
            self.editor.setFocus()

    @property
    def _open_files_key(self) -> str:
        return f"editor/openFiles-{self._storage.key}"

    @property
    def _states_key(self) -> str:
        return f"editor/states-{self._storage.key}"

    def _update(self) -> None:
        self._stack_layout.setCurrentIndex(0 if self.active is None else 1)
        self.tabs.update_tabs(list(self._files), self.active)
        if self._can_remember:
            self._settings.setValue(self._open_files_key, json.dumps(self._history))
        self._stack.setAccessibleName(self.active or tr("editor.welcome"))
        module = Path(self.active).with_suffix("").as_posix().replace("/", ".") if self.active else ""
        self.insight.module = self._completion.module = module
        self.active_changed.emit(self.active)

    def close_file(self, name: str, save: bool = True) -> None:
        if name not in self._files:
            return
        if save:
            self.save()
            if self._files[name].is_modified:
                # it could not be saved, so don't lose it
                return
        if name == self.active:
            self._remember_state()
        file = self._files.pop(name)
        self._history.remove(name)
        self._storage.unlock(name)
        if name == self.active:
            self.active = None
            self._activate(self._history[-1] if self._history else None)
        else:
            self._update()
        file.document.deleteLater()

    def _renamed(self, old: str, new: str) -> None:
        if old not in self._files:
            return
        self._files = {new if n == old else n: f for n, f in self._files.items()}
        self._files[new].name = new
        self._history = [new if n == old else n for n in self._history]
        if self.active == old:
            self.active = new
        self._update()

    def restore(self) -> None:
        """Opens the files that were open last time."""
        names = [n for n in read_json(self._settings, self._open_files_key, []) if isinstance(n, str)]
        self._can_remember = True
        for name in names:
            if self._storage.exists(name) and self._storage.lock(name):
                self.open(name)

    def _close_missing(self) -> None:
        """Closes files that are gone, for example in another git branch."""
        for name, file in list(self._files.items()):
            if not self._storage.exists(name) and not file.is_modified:
                self.close_file(name, save=False)

    def close_project(self) -> bool:
        """Closes everything, but remembers what was open. Returns False if saving failed."""
        self.save()
        if any(f.is_modified for f in self._files.values()):
            return False
        self._remember_state()
        history = self._settings.value(self._open_files_key, "[]")
        self.active = None
        for name in list(self._files):
            self.close_file(name, save=False)
        self._activate(None)
        self._settings.setValue(self._open_files_key, history)
        return True

    def find_definition(self) -> None:
        """Opens the place where the thing at the cursor is defined, or its documentation."""
        # other files are read from disk
        self.save()
        cursor = self.editor.textCursor()
        document = cursor.document()
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        line, column = cursor.blockNumber() + 1, cursor.selectionStart() - cursor.block().position() + 1
        name = cursor.selectedText()
        if not name:
            return

        def done(result: object) -> None:
            if self.editor.document() is not document:
                return
            if not result or not self._open_definition(result):
                self.no_definition.emit(name)

        self._engine.request("definition", document.toPlainText(), line, column, done)

    def _open_definition(self, result: dict) -> bool:
        path, name = result["path"], self.active
        if path:
            try:
                name = Path(path).resolve().relative_to(self._storage.folder).as_posix()
            except ValueError:
                name = ""
        if self._storage.exists(name):
            if self.open(name):
                self.editor.goto_line(result["line"] or 1, select=False, column=result["column"] or 0)
            return True
        if page := find_docs([n for n in result["names"] if n]):
            self.docs_wanted.emit(page)
            return True
        return False

    # finding things

    def _ask_usages(self, done: Callable[[str, dict], None]) -> None:
        self.save()
        cursor = self.editor.textCursor()
        document = cursor.document()
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        name = cursor.selectedText()
        if not name.isidentifier() or not self.active:
            return
        column = cursor.selectionStart() - cursor.block().position() + 1

        def show(result: object) -> None:
            if self.editor.document() is not document:
                return
            if result and result["places"]:
                done(name, result)
            else:
                self.no_definition.emit(name)

        self._engine.request(
            "usages", document.toPlainText(), cursor.blockNumber() + 1, column, show,
            folder=str(self._storage.folder), path=self.active,
        )  # fmt: skip

    def find_usages(self) -> None:
        def show(name: str, result: dict) -> None:
            texts = {file: text.split("\n") for file, text in self.contents().items()}
            entries = []
            for file, line, column, _ in result["places"]:
                lines = texts.get(file, [])
                code = lines[line - 1].strip() if line <= len(lines) else ""
                go = lambda f=file, n=line, c=column: self.goto(f, n, c)  # noqa: E731
                entries.append((f"{file}:{line}", code, go, CODE))
            self.quick_input.open_palette(entries, tr("editor.usagesOf", name=name, count=len(entries)))

        self._ask_usages(show)

    def goto(self, name: str, line: int, column: int = 0) -> None:
        if self.open(name):
            self.editor.goto_line(line, select=False, column=column)

    def rename(self) -> None:
        def ask(name: str, result: dict) -> None:
            if not result["can_rename"]:
                self.cannot_rename.emit(name)
                return
            places = result["places"]
            contents = self.contents()
            names = set(re.findall(r"\w+", " ".join(contents.get(f, "") for f in {p[0] for p in places})))

            def check(new: str) -> str:
                if not new.isidentifier() or iskeyword(new):
                    return tr("creation.badName")
                # it could already be something else
                return tr("creation.usedName", name=new) if new in names else ""

            files = len({p[0] for p in places})
            help_text = tr("editor.renameHelp", count=len(places), files=files)
            title = tr("editor.renameTitle", name=name)
            dialog = TextDialog(
                self.window(), title, tr("creation.name"), tr("editor.renameAction"), check, help_text
            )
            if new := dialog.exec():
                self._replace_places(places, new)

        self._ask_usages(ask)

    def _replace_places(self, places: list[list], new: str) -> None:
        by_file: dict[str, list[list]] = {}
        for place in places:
            by_file.setdefault(place[0], []).append(place)
        for file, found in by_file.items():
            text = self.contents()[file]
            lines = text.split("\n")
            for _, line, column, length in sorted(found, reverse=True):
                old = lines[line - 1]
                lines[line - 1] = old[:column] + new + old[column + length :]
            if self.is_open(file):
                # one step to undo, without losing the place in the file
                cursor = QTextCursor(self._files[file].document)
                cursor.beginEditBlock()
                for _, line, column, length in sorted(found, reverse=True):
                    block = cursor.document().findBlockByNumber(line - 1)
                    cursor.setPosition(block.position() + column)
                    cursor.setPosition(block.position() + column + length, QTextCursor.MoveMode.KeepAnchor)
                    cursor.insertText(new)
                cursor.endEditBlock()
                self._save_timer.start()
            else:
                self._storage.write(file, "\n".join(lines))

    def show_outline(self) -> None:
        entries = [
            (name, f"{line}", lambda line=line: self.editor.goto_line(line, select=False), kind)
            for name, line, kind in outline(self.text)
        ]
        self.quick_input.open_palette(entries, tr("editor.outlineHelp"))

    def show_recent(self) -> None:
        names = [n for n in reversed(self._history) if n != self.active]
        entries = [(name, "", lambda name=name: self.open(name), FILE) for name in names]
        self.quick_input.open_palette(entries, tr("editor.recentHelp"))

    def search_everywhere(self) -> None:
        """Files, what is in them, and everything that the editor can do."""
        entries = [(name, "", lambda name=name: self.open(name), FILE) for name in self._storage.names()]
        for file, text in self.contents().items():
            for name, line, kind in outline(text):
                entries.append((name, f"{file}:{line}", lambda f=file, n=line: self.goto(f, n), kind))
        self.quick_input.open_palette(entries + commands(self.editor), tr("editor.searchHelp"))

    # contents

    @property
    def text(self) -> str:
        return self.editor.document().toPlainText()

    def contents(self) -> dict[str, str]:
        """All files, including changes that are not saved yet."""
        files = self._storage.read_all()
        files.update({name: f.text for name, f in self._files.items()})
        return files

    def replace_text(self, name: str, text: str) -> None:
        file = self._files[name]
        if name == self.active:
            self.editor.replace_all(text)
        else:
            cursor = QTextCursor(file.document)
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(text)
        self._save_timer.start()

    def _text_changed(self) -> None:
        # don't restart the timer, or nothing is saved while typing
        if self.active and not self._save_timer.isActive() and self._files[self.active].is_modified:
            self._save_timer.start()

    def save(self) -> None:
        self._save_timer.stop()
        for name, file in self._files.items():
            if file.is_modified:
                text = file.text
                try:
                    self._storage.write(name, text)
                    file.saved_text = text
                except OSError as e:
                    self.failed.emit("notifications.editor.failedToSaveFile", e)

    def _changed_externally(self, name: str) -> None:
        file = self._files.get(name)
        if not file:
            return
        if file.is_modified:
            self._save_timer.stop()
            self.changed_externally.emit(name)
        else:
            self.reload(name)

    def reload(self, name: str) -> None:
        if name not in self._files:
            return
        try:
            text = self._storage.read(name)
        except (OSError, UnicodeDecodeError) as e:
            self.failed.emit("notifications.editor.failedToOpenFile", e)
            return
        file = self._files[name]
        document = file.document
        if file.text != text:
            position = self.editor.textCursor().position()
            self.replace_text(name, text)
            if name == self.active:
                cursor = self.editor.textCursor()
                cursor.setPosition(min(position, document.characterCount() - 1))
                self.editor.setTextCursor(cursor)
        file.saved_text = file.text

    # where the cursor was

    def _remember_state(self) -> None:
        if not self.active or self.active not in self._files:
            return
        file = self._files[self.active]
        cursor = self.editor.textCursor()
        file.position, file.anchor = cursor.position(), cursor.anchor()
        file.scroll = self.editor.verticalScrollBar().value()
        states = self._load_states()
        states[file.name] = {"position": file.position, "anchor": file.anchor, "scroll": file.scroll}
        states = {n: s for n, s in states.items() if self._storage.exists(n)}
        self._settings.setValue(self._states_key, json.dumps(states))

    def _load_states(self) -> dict[str, dict[str, int]]:
        states = read_json(self._settings, self._states_key, {})
        keys = ("position", "anchor", "scroll")
        return {
            name: state
            for name, state in states.items()
            if isinstance(state, dict) and all(type(state.get(k)) is int for k in keys)
        }

    def shutdown(self) -> None:
        self._remember_state()
        self.save()
        for name in self._files:
            self._storage.unlock(name)
