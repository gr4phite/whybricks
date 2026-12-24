"""The parts of the main window around the editor."""

import math
import re
from html import escape
from pathlib import Path

from PySide6.QtCore import QEvent, QMimeData, QModelIndex, QRectF, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QActionGroup,
    QColor,
    QDrag,
    QImage,
    QPainter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QVBoxLayout,
    QWidget,
)

from whybricks import rules
from whybricks.constants import LEGO, RESOURCES, URL_COMMUNITY, URL_LEARN, URL_WRO_QUESTIONS, VENDOR
from whybricks.files import FileStorage
from whybricks.hub.runner import AsyncRunner, UiCaller
from whybricks.hub.session import HubSession, Link
from whybricks.i18n import tr
from whybricks.python.completion import CompletionEngine, CompletionStatus
from whybricks.settings import read_bool
from whybricks.ui.paint import paints
from whybricks.ui.theme import GREEN, ON_ORANGE, RED, icon, icon_pixmap, paint_icon, theme
from whybricks.ui.widgets import (
    Divider,
    DocsBrowser,
    DropButton,
    IconButton,
    MenuButton,
    Popover,
    Spinner,
    Switch,
    button,
    clear_layout,
    label,
    new_menu,
    open_url,
    scrollable,
)


class FileItem(QWidget):
    """A row in the file list. Its buttons appear when it is hovered or focused."""

    def __init__(self, explorer: "Explorer", name: str):
        super().__init__()
        self._explorer = explorer
        self.name = name
        self.setFixedHeight(30)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(name)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addStretch()
        self._buttons = [
            IconButton("edit", tr("explorer.treeItem.renameTooltip", fileName=name), self._rename),
            IconButton("duplicate", tr("explorer.treeItem.duplicateTooltip", fileName=name), self._duplicate),
            IconButton("import", tr("explorer.treeItem.exportTooltip", fileName=name), self._export),
            IconButton("trash", tr("explorer.treeItem.deleteTooltip", fileName=name), self._delete),
        ]
        for b in self._buttons:
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(b)
        self._update_buttons()

    def _rename(self) -> None:
        self._explorer.rename_wanted.emit(self.name)

    def _duplicate(self) -> None:
        self._explorer.duplicate_wanted.emit(self.name)

    def _export(self) -> None:
        self._explorer.export_wanted.emit(self.name)

    def _delete(self) -> None:
        self._explorer.delete_wanted.emit(self.name)

    def contextMenuEvent(self, event) -> None:
        self.setFocus()
        is_main = self.name == self._explorer.main
        menu = new_menu(self)

        def add(key: str, icon_name: str, action, shortcut: str = "") -> None:
            text = tr(f"explorer.menu.{key}")
            item = menu.addAction(icon(icon_name), f"{text}\t{shortcut}" if shortcut else text)
            item.triggered.connect(lambda: action())

        add("run", "play", lambda: self._explorer.run_wanted.emit(self.name))
        add(
            "main",
            "tick" if is_main else "flag",
            lambda: self._explorer.main_wanted.emit("" if is_main else self.name),
        )
        menu.addSeparator()
        add("rename", "edit", self._rename, "F2")
        add("duplicate", "duplicate", self._duplicate, "Ctrl+D")
        add("export", "import", self._export, "Ctrl+E")
        add("delete", "trash", self._delete, "Del")
        menu.exec(event.globalPos())

    def _update_buttons(self) -> None:
        for b in self._buttons:
            b.setVisible(self.underMouse() or self.hasFocus())
        self.update()

    def event(self, event: QEvent) -> bool:
        if event.type() in (
            QEvent.Type.HoverEnter,
            QEvent.Type.HoverLeave,
            QEvent.Type.FocusIn,
            QEvent.Type.FocusOut,
        ):
            QTimer.singleShot(0, self._update_buttons)
        return super().event(event)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = theme.colors
        if self.underMouse() or self.hasFocus():
            painter.fillRect(self.rect(), QColor(c.hover))
        active = self.name == self._explorer.active
        is_main = self.name == self._explorer.main
        color = c.active if active else c.accent if is_main else c.icon
        paint_icon(painter, "flag" if is_main else "document", QRectF(5, 7, 16, 16), color)
        painter.setPen(QColor(c.active if active else c.text))
        has_buttons = self._buttons[0].isVisible()
        change = "" if has_buttons else self._explorer.changes.get(self.name, "")
        width = self.width() - 29 - (120 if has_buttons else 22 if change else 0)
        text = self.fontMetrics().elidedText(self.name, Qt.TextElideMode.ElideMiddle, width - 4)
        painter.drawText(QRectF(29, 0, width, 30), Qt.AlignmentFlag.AlignVCenter, text)
        if change:
            painter.setPen(QColor(c.accent))
            painter.drawText(QRectF(self.width() - 22, 0, 16, 30), Qt.AlignmentFlag.AlignCenter, change)
        if self.hasFocus():
            painter.setPen(QColor(c.active))
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def mousePressEvent(self, event) -> None:
        self._press = event.position()
        self.setFocus()

    def mouseMoveEvent(self, event) -> None:
        # dragging a file out of the window exports it
        if (
            event.buttons() & Qt.MouseButton.LeftButton
            and (event.position() - self._press).manhattanLength() > 12
        ):
            data = QMimeData()
            data.setUrls([QUrl.fromLocalFile(str(self._explorer.storage.path(self.name)))])
            drag = QDrag(self)
            drag.setMimeData(data)
            drag.exec(Qt.DropAction.CopyAction)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self._explorer.open_wanted.emit(self.name)

    def keyPressEvent(self, event) -> None:
        key, ctrl = event.key(), event.modifiers() == Qt.KeyboardModifier.ControlModifier
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._explorer.open_wanted.emit(self.name)
        elif key == Qt.Key.Key_F2:
            self._rename()
        elif key == Qt.Key.Key_D and ctrl:
            self._duplicate()
        elif key == Qt.Key.Key_E and ctrl:
            self._export()
        elif key == Qt.Key.Key_Delete:
            self._delete()
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Home, Qt.Key.Key_End):
            self._explorer.move_focus(self, key)
        elif event.text().isprintable() and event.text() and not ctrl:
            self._explorer.find(event.text())
        else:
            event.ignore()


class Explorer(QWidget):
    open_wanted = Signal(str)
    rename_wanted = Signal(str)
    duplicate_wanted = Signal(str)
    export_wanted = Signal(str)
    delete_wanted = Signal(str)
    run_wanted = Signal(str)
    # empty to have no main program
    main_wanted = Signal(str)
    archive_wanted = Signal()
    import_wanted = Signal(list)
    create_wanted = Signal()
    projects_wanted = Signal()

    def __init__(self, storage: FileStorage):
        super().__init__()
        self.storage = storage
        self.active: str | None = None
        self.main: str | None = None
        self.changes: dict[str, str] = {}
        self._items: list[FileItem] = []
        self._typed = ""
        self._typing = QTimer(self, singleShot=True, interval=700)
        self._typing.timeout.connect(self._forget_typed)
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 10, 0)
        layout.setSpacing(5)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.project_button = DropButton("folder-close", tr("projects.menu"), self.projects_wanted.emit)
        row.addWidget(self.project_button, 1)
        self.archive_button = IconButton(
            "archive", tr("explorer.header.toolbar.exportAll"), self.archive_wanted.emit
        )
        self.import_button = IconButton(
            "export", tr("explorer.header.toolbar.import"), lambda: self.import_wanted.emit([])
        )
        self.add_button = IconButton("plus", tr("explorer.header.toolbar.addNew"), self.create_wanted.emit)
        for b in (self.archive_button, self.import_button, self.add_button):
            row.addWidget(b)
        layout.addLayout(row)
        layout.addWidget(Divider())

        content = QWidget()
        self._list = QVBoxLayout(content)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(0)
        area = scrollable(content)
        area.setAccessibleName(tr("explorer.tree.label"))
        layout.addWidget(area, 1)

        storage.list_changed.connect(self.refresh)
        theme.changed.connect(self.update)
        self.refresh()

    def refresh(self) -> None:
        self.project_button.setText(self.storage.folder.name)
        focused = next((i.name for i in self._items if i.hasFocus()), None)
        clear_layout(self._list)
        self._items = [FileItem(self, name) for name in self.storage.names()]
        for item in self._items:
            self._list.addWidget(item)
            if item.name == focused:
                item.setFocus()
        self._list.addStretch()

    def add_footer(self, widget: QWidget) -> None:
        self.layout().addWidget(widget)

    def set_changes(self, changes: dict[str, str]) -> None:
        self.changes = changes
        for item in self._items:
            item.update()

    def set_active(self, name: str | None) -> None:
        self.active = name
        for item in self._items:
            item.update()

    def set_main(self, name: str | None) -> None:
        self.main = name
        for item in self._items:
            item.setToolTip(tr("explorer.treeItem.mainTooltip") if item.name == name else "")
            item.update()

    def move_focus(self, item: FileItem, key: Qt.Key) -> None:
        index = self._items.index(item)
        last = len(self._items) - 1
        targets = {
            Qt.Key.Key_Up: max(0, index - 1),
            Qt.Key.Key_Down: min(last, index + 1),
            Qt.Key.Key_Home: 0,
            Qt.Key.Key_End: last,
        }
        self._items[targets[key]].setFocus()

    def find(self, text: str) -> None:
        self._typed += text.lower()
        self._typing.start()
        for item in self._items:
            if item.name.lower().startswith(self._typed):
                item.setFocus()
                break

    def _forget_typed(self) -> None:
        self._typed = ""

    def _dropped_files(self, event) -> list[str]:
        files = [u.toLocalFile() for u in event.mimeData().urls()]
        inside = f"{self.storage.folder}/"
        return [f for f in files if f.lower().endswith((".py", ".zip")) and not f.startswith(inside)]

    def dragEnterEvent(self, event) -> None:
        if self._dropped_files(event):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        files = self._dropped_files(event)
        event.acceptProposedAction()
        # let the other app finish the drag before showing dialogs
        QTimer.singleShot(0, lambda: self.import_wanted.emit(files))


class Settings(QWidget):
    install_wanted = Signal()
    restore_wanted = Signal()
    about_wanted = Signal()
    desktop_wanted = Signal()
    picture_wanted = Signal()
    tune_wanted = Signal()
    guide_wanted = Signal()
    programs_wanted = Signal()
    # if mistakes and names of parameters are shown
    editor_changed = Signal(bool, bool)

    def __init__(self, can_install_app: bool, settings: QSettings):
        super().__init__()
        self._settings = settings
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 20, 10, 20)
        layout.setSpacing(0)

        def group(title: str) -> None:
            if layout.count():
                layout.addSpacing(16)
            layout.addWidget(label(title, "heading"))
            layout.addSpacing(4)

        group(tr("settings.firmware.title"))
        self.install_button = MenuButton(
            "download", tr("settings.firmware.flashPybricksButton.label"), self.install_wanted.emit
        )
        self.restore_button = MenuButton(
            "download", tr("settings.firmware.flashLegoButton.label", lego=LEGO), self.restore_wanted.emit
        )
        layout.addWidget(self.install_button)
        layout.addWidget(self.restore_button)

        group(tr("settings.tools.title"))
        layout.addWidget(MenuButton("build", tr("programs.menu"), self.programs_wanted.emit))
        layout.addWidget(MenuButton("picture", tr("editor.picture"), self.picture_wanted.emit))
        layout.addWidget(MenuButton("music", tr("editor.tune"), self.tune_wanted.emit))

        group(tr("settings.editor.title"))
        self.check = Switch(tr("settings.editor.check"))
        self.hints = Switch(tr("settings.editor.hints"))
        for name, switch in (("check", self.check), ("hints", self.hints)):
            switch.setChecked(read_bool(settings, f"editor/{name}", True))
            switch.toggled.connect(self._change_editor)
            layout.addSpacing(4)
            layout.addWidget(switch)

        group(tr("settings.languageAndAppearance.title"))
        self._dark = MenuButton("moon", "", lambda: theme.set_dark(not theme.dark))
        layout.addWidget(self._dark)
        help_text = tr("settings.appearance.zoom.help")
        for name, key in (("in", "+"), ("out", "−")):
            help_text = help_text.replace(f"{{{name}}}", key)
        layout.addSpacing(4)
        layout.addWidget(label(help_text, "help"))

        group(tr("settings.help.title"))
        layout.addWidget(MenuButton("manual", tr("docs.guide"), self.guide_wanted.emit))
        for icon_name, key, url in (
            ("lightbulb", "learn", URL_LEARN),
            ("chat", "discuss", URL_COMMUNITY),
        ):
            text = tr(f"settings.help.{key}.label")
            layout.addWidget(MenuButton(icon_name, text, lambda url=url: open_url(url), external=True))

        group(tr("settings.app.title"))
        self._desktop = MenuButton("add", tr("settings.app.install.label"), self.desktop_wanted.emit)
        self._desktop.setVisible(can_install_app)
        layout.addWidget(self._desktop)
        layout.addWidget(MenuButton("info-sign", tr("settings.app.about.label"), self.about_wanted.emit))
        layout.addSpacing(4)
        layout.addWidget(label(tr("settings.app.offlineUseHelp"), "help"))
        layout.addStretch()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scrollable(content))
        theme.changed.connect(self._update)
        self._update()

    def _change_editor(self) -> None:
        self._settings.setValue("editor/check", self.check.isChecked())
        self._settings.setValue("editor/hints", self.hints.isChecked())
        self.editor_changed.emit(self.check.isChecked(), self.hints.isChecked())

    def hide_desktop_button(self) -> None:
        self._desktop.hide()

    def _update(self) -> None:
        if theme.dark:
            self._dark.set("flash", tr("settings.appearance.useLightMode.label"))
        else:
            self._dark.set("moon", tr("settings.appearance.useDarkMode.label"))
        for b in self.findChildren(MenuButton):
            b.update()


class Battery(QWidget):
    clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.low = False
        self.setFixedSize(42, 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tr("status-bar.battery.title"))
        self.setAccessibleName(tr("status-bar.battery.title"))

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(ON_ORANGE))
        painter.drawRoundedRect(3, 7, 30, 16, 3, 3)
        painter.drawRoundedRect(33, 11, 3, 8, 1, 1)
        painter.setBrush(QColor(RED if self.low else GREEN))
        painter.drawRoundedRect(5, 9, 8 if self.low else 26, 12, 2, 2)

    def mousePressEvent(self, event) -> None:
        self.clicked.emit()


class StatusBar(QWidget):
    problems_wanted = Signal()

    def __init__(self, session: HubSession, engine: CompletionEngine):
        super().__init__()
        self._session = session
        self._engine = engine
        self.setObjectName("statusbar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(30)
        row = QHBoxLayout(self)
        row.setContentsMargins(5, 0, 5, 0)
        row.setSpacing(4)

        self._completion = QLabel()
        self._completion.setAccessibleName(tr("status-bar.completionEngineStatus.label"))
        self._completion.setCursor(Qt.CursorShape.PointingHandCursor)
        self._completion.mousePressEvent = lambda _: self._show_completion()
        self._spinner = Spinner(16, ON_ORANGE)
        self._spinner.mousePressEvent = lambda _: self._show_completion()
        row.addWidget(self._completion)
        row.addWidget(self._spinner)
        self._problems = button("", self.problems_wanted.emit, "minimal")
        self._problems.setToolTip(tr("status-bar.problemsTooltip"))
        self._problems.hide()
        row.addWidget(self._problems)
        row.addStretch()
        self._hub = button("", self._show_hub, "minimal")
        self._hub.setToolTip(tr("status-bar.hubInfo.title"))
        self._battery = Battery()
        self._battery.clicked.connect(self._show_battery)
        row.addWidget(self._hub)
        row.addWidget(self._battery)

        session.changed.connect(self._update)
        engine.status_changed.connect(self._update)
        self._update()

    def _update(self) -> None:
        connected = self._session.link in (Link.CONNECTED, Link.DISCONNECTING)
        self._hub.setVisible(connected)
        self._battery.setVisible(connected)
        self._hub.setText(self._session.info.name)
        self._battery.low = self._session.low_battery
        self._battery.update()
        loading = self._engine.status == CompletionStatus.LOADING
        self._spinner.setVisible(loading)
        self._completion.setVisible(not loading)
        name = {CompletionStatus.READY: "tick-circle", CompletionStatus.FAILED: "error"}.get(
            self._engine.status, "disable"
        )
        self._completion.setPixmap(icon_pixmap(name, ON_ORANGE))

    def set_problems(self, count: int) -> None:
        self._problems.setText(tr("status-bar.problems", count=count))
        self._problems.setVisible(bool(count))

    def _show_completion(self) -> None:
        name = self._engine.status.name.lower()
        anchor = self._spinner if self._spinner.isVisible() else self._completion
        Popover(anchor, tr(f"status-bar.completionEngineStatus.message.{name}")).popup()

    def _show_hub(self) -> None:
        info = self._session.info
        rows = "".join(
            f"<tr><td><b>{tr(f'status-bar.hubInfo.{key}')}</b>&nbsp;&nbsp;</td><td>{value}</td></tr>"
            for key, value in (
                ("connectedTo", escape(info.name)),
                ("hubType", info.hub_type),
                ("firmware", escape(f"v{info.firmware}")),
            )
        )
        Popover(self._hub, f"<table>{rows}</table>", rich=True).popup()

    def _show_battery(self) -> None:
        state = "low" if self._session.low_battery else "ok"
        Popover(self._battery, tr(f"status-bar.battery.{state}")).popup()


class Welcome(QWidget):
    """What is shown when no file is open. Scroll to spin the logo."""

    create_wanted = Signal()
    field_wanted = Signal()
    rules_wanted = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._text = QWidget()
        column = QVBoxLayout(self._text)
        column.setSpacing(4)
        center = Qt.AlignmentFlag.AlignHCenter
        title = label(tr("app.tagline"), "title")
        title.setAlignment(center)
        column.addWidget(title)
        column.addSpacing(6)
        for icon_name, key, wanted in (
            ("plus", "welcome.new", self.create_wanted),
            ("field", "app.field.show", self.field_wanted),
            ("manual", "welcome.rules", self.rules_wanted),
        ):
            column.addWidget(MenuButton(icon_name, tr(key), wanted.emit), 0, center)
        layout = QVBoxLayout(self)
        layout.addStretch()
        layout.addWidget(self._text)
        # below, there can be buttons that float
        layout.addSpacing(56)
        self._angle = 0.0
        self._speed = 0.0
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._step)
        theme.changed.connect(self.update)

    def _step(self) -> None:
        self._angle += self._speed * 0.016
        self.update()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        self._speed = 0

    def mousePressEvent(self, event) -> None:
        self._speed = 0
        self._timer.stop()

    def wheelEvent(self, event) -> None:
        self._speed += math.degrees(0.1) * (1 if event.angleDelta().y() > 0 else -1)
        self._timer.start() if abs(self._speed) > 0.01 else self._timer.stop()

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(theme.colors.main))
        space = self._text.y()
        size = max(0, min(self.width(), space, 480)) // 32 * 16
        painter.translate(self.width() / 2, space / 2 + 10)
        painter.rotate(self._angle)
        paint_icon(painter, "logo", QRectF(-size / 2, -size / 2, size, size), theme.colors.logo)


GUIDE = RESOURCES / "guide.md"


class GuideView(DocsBrowser):
    """How to use the app. The same file is on GitHub, and links to a section work in both."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("guide")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(16)
        self.setMarkdown(GUIDE.read_text("utf-8"))
        self._style()
        theme.changed.connect(self._style)

    def _style(self) -> None:
        """Markdown says what things are, but not how much space they need."""
        block = self.document().begin()
        while block.isValid():
            old, cursor = block.blockFormat(), QTextCursor(block)
            is_code = old.hasProperty(QTextFormat.Property.BlockCodeFence)
            form = QTextBlockFormat()
            if level := old.headingLevel():
                size = QTextCharFormat()
                size.setProperty(QTextFormat.Property.FontPixelSize, 22 if level == 1 else 17)
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                cursor.mergeCharFormat(size)
                form.setTopMargin(0 if level == 1 else 24)
                form.setBottomMargin(8)
            elif is_code:
                form.setBackground(QColor(theme.colors.hover))
                # narrow panels would cut it off
                form.setNonBreakableLines(False)
                is_last = not block.next().blockFormat().hasProperty(QTextFormat.Property.BlockCodeFence)
                form.setBottomMargin(10 if is_last else 0)
            elif not cursor.currentTable():
                form.setTopMargin(0)
                form.setBottomMargin(4 if block.textList() else 8)
            cursor.mergeBlockFormat(form)
            block = block.next()

    def open_link(self, url: QUrl) -> None:
        if url.toString().startswith("#"):
            self.show_section(url.fragment())
        else:
            super().open_link(url)

    def show_section(self, name: str) -> None:
        """The name is made of the heading, in the way that GitHub does it."""
        block = self.document().begin()
        while block.isValid():
            words = re.sub(r"[^\w\s-]", "", block.text().lower()).replace(" ", "-")
            if block.blockFormat().headingLevel() and words == name:
                top = self.document().documentLayout().blockBoundingRect(block).top()
                self.verticalScrollBar().setValue(round(top) - 8)
                return
            block = block.next()


class Docs(QFrame):
    """The guide, the documentation and the WRO rules. Each is loaded when it is shown for the first time."""

    # the rules that are here are still good
    update_failed = Signal()

    def __init__(self, runner: AsyncRunner) -> None:
        super().__init__()
        self._runner = runner
        self._ui = UiCaller(self)
        self.setObjectName("docs")
        self._view = None
        self._rules = None
        self._guide: GuideView | None = None
        self._is_guide_wanted = False
        self._page_wanted = "index.html"
        # which rules to show, or nothing for the documentation
        self._rules_wanted = ""
        self._shown_rules: Path | None = None
        self._busy = False
        self._choice = DropButton("manual", tr("docs.choose"), self._show_menu)
        self._search = QLineEdit()
        self._search.setPlaceholderText(tr("docs.search"))
        self._search.setAccessibleName(tr("docs.search"))
        self._search.setClearButtonEnabled(True)
        self._search.setFixedWidth(150)
        self._search.returnPressed.connect(self._find_next)
        self._message = label("", "muted", rich=True)
        self._message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._message.setMargin(20)
        self._message.linkActivated.connect(lambda _: self._download())
        row = QHBoxLayout()
        row.setContentsMargins(4, 4, 4, 4)
        row.addWidget(self._choice, 1)
        row.addWidget(self._search)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._layout.addLayout(row)
        self._layout.addWidget(self._message, 1)
        self._update()

    def showEvent(self, event) -> None:
        self._show_wanted()

    def _show_wanted(self) -> None:
        if not self.isVisible():
            return
        if self._rules_wanted:
            self._load_rules()
            return
        if self._is_guide_wanted:
            self._load_guide()
        elif self._view is None:
            self._load()
        self._update()

    def _update(self, message: str = "") -> None:
        name = self._rules_wanted
        is_guide = self._is_guide_wanted
        self._choice.setText(
            tr(f"docs.wro.{name}" if name else "docs.guide" if is_guide else "docs.pybricks")
        )
        self._message.setText(message)
        self._message.setVisible(bool(message))
        self._search.setVisible((bool(name) or is_guide) and not message)
        if self._view:
            self._view.setVisible(not name and not is_guide and not message)
        if self._guide:
            self._guide.setVisible(is_guide and not message)
        if self._rules:
            self._rules.setVisible(bool(name) and not message)

    # choice

    def _show_menu(self) -> None:
        self.make_menu().exec(self._choice.mapToGlobal(self._choice.rect().bottomLeft()))

    def make_menu(self) -> QMenu:
        menu = new_menu(self)
        group = QActionGroup(menu)

        def add(name: str, text: str) -> None:
            action = menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(name == self._rules_wanted and not self._is_guide_wanted)
            group.addAction(action)
            action.triggered.connect(lambda: self.open_rules(name))

        guide = menu.addAction(tr("docs.guide"))
        guide.setCheckable(True)
        guide.setChecked(self._is_guide_wanted)
        group.addAction(guide)
        guide.triggered.connect(lambda: self.open_guide())
        add("", tr("docs.pybricks"))
        season = rules.season()
        menu.addSeparator()
        title = tr("docs.wro.titleSeason", season=season) if season else tr("docs.wro.title")
        menu.addAction(title).setEnabled(False)
        for name, file_name in rules.RULES.items():
            # extra tasks come out later
            if not name.endswith("-extra") or rules.find(file_name):
                add(name, tr(f"docs.wro.{name}"))
        menu.addSeparator()
        questions = menu.addAction(icon("share"), tr("docs.wro.questions"))
        questions.triggered.connect(lambda: open_url(URL_WRO_QUESTIONS))
        update = menu.addAction(icon("cloud-download"), tr("docs.wro.update"))
        update.setEnabled(not self._busy)
        update.triggered.connect(self._update_rules)
        return menu

    def open_rules(self, name: str) -> None:
        self._rules_wanted = name
        self._is_guide_wanted = False
        self._update()
        self._show_wanted()

    # guide

    def open_guide(self, section: str = "") -> None:
        self._rules_wanted = ""
        self._is_guide_wanted = True
        self._load_guide()
        self._update()
        if section:
            # it knows its size only after it was shown
            QTimer.singleShot(0, self._guide, lambda: self._guide.show_section(section))

    def _load_guide(self) -> None:
        if self._guide is None:
            self._guide = GuideView()
            self._guide.setAccessibleName(tr("docs.guide"))
            self._layout.addWidget(self._guide, 1)

    def _find_in_guide(self) -> None:
        text = self._search.text()
        if self._guide.find(text):
            return
        # from the top again
        self._guide.moveCursor(QTextCursor.MoveOperation.Start)
        self._mark_search(bool(text) and not self._guide.find(text))

    # rules

    def _update_rules(self) -> None:
        self._rules_wanted = self._rules_wanted or "mission"
        self._download()

    def _load_rules(self) -> None:
        path = rules.find(rules.RULES[self._rules_wanted])
        if not path:
            if rules.has_rules():
                self._update(tr("docs.wro.missing", season=rules.season()))
            else:
                self._download()
            return
        if self._rules is None:
            from PySide6.QtPdf import QPdfDocument, QPdfSearchModel
            from PySide6.QtPdfWidgets import QPdfView

            self._document = QPdfDocument(self)
            self._rules = QPdfView()
            self._rules.setDocument(self._document)
            self._rules.setPageMode(QPdfView.PageMode.MultiPage)
            self._rules.setZoomMode(QPdfView.ZoomMode.FitToWidth)
            self._rules.setFrameShape(QFrame.Shape.NoFrame)
            self._results = QPdfSearchModel(self)
            self._results.setDocument(self._document)
            self._rules.setSearchModel(self._results)
            self._search.textChanged.connect(self._start_search)
            self._layout.addWidget(self._rules, 1)
        if self._shown_rules != path:
            self._shown_rules = path
            if self._document.load(str(path)) != type(self._document).Error.None_:
                self._shown_rules = None
                self._update(f'{tr("docs.wro.broken")}<br><a href="retry">{tr("tryAgain")}</a>')
                return
            self._start_search(self._search.text())
        self._update()

    def _download(self) -> None:
        if not self._busy:
            self._busy = True
            future = self._runner.in_thread(rules.download_rules)
            future.add_done_callback(lambda f: self._ui(lambda: self._did_download(f.exception())))
        self._update(tr("docs.wro.downloading"))

    def _did_download(self, error: Exception | None) -> None:
        self._busy = False
        if not error:
            # the same file can have something new in it
            self._shown_rules = None
        if not self._rules_wanted:
            return
        has_old = bool(rules.find(rules.RULES[self._rules_wanted]))
        if error and has_old:
            self._show_wanted()
            self.update_failed.emit()
        elif error:
            self._update(f'{tr("docs.wro.failed")}<br><a href="retry">{tr("tryAgain")}</a>')
        else:
            self._show_wanted()

    def _mark_search(self, is_missing: bool) -> None:
        self._search.setProperty("invalid", is_missing)
        self._search.setToolTip(tr("editor.noResults") if is_missing else "")
        self._search.style().polish(self._search)

    def _start_search(self, text: str) -> None:
        self._mark_search(False)
        self._results.setSearchString(text if len(text) > 1 else "")
        self._result = -1

    def _find_next(self) -> None:
        if self._is_guide_wanted:
            self._mark_search(False)
            self._find_in_guide()
            return
        count = self._results.rowCount(QModelIndex())
        self._mark_search(not count and bool(self._search.text()))
        if count:
            self._result = (self._result + 1) % count
            self._rules.setCurrentSearchResultIndex(self._result)
            result = self._results.resultAtIndex(self._result)
            self._rules.pageNavigator().jump(result)

    # documentation

    def _load(self) -> None:
        # this takes a while and most of the memory of the app
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView

        class Page(QWebEnginePage):
            def acceptNavigationRequest(self, url: QUrl, kind, is_main_frame: bool) -> bool:
                if url.scheme() in ("http", "https"):
                    # a page can't open websites by itself
                    if kind == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                        open_url(url.toString())
                    return False
                # only the documentation, and no other files
                return Path(url.toLocalFile()).resolve().is_relative_to((VENDOR / "docs").resolve())

            def createWindow(self, kind):
                page = Page(self)
                page.urlChanged.connect(lambda url: (open_url(url.toString()), page.deleteLater()))
                return page

        self._view = QWebEngineView()
        self._page = Page(self._view)
        self._page.setBackgroundColor(QColor(theme.colors.background))
        self._view.setPage(self._page)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self._view.loadFinished.connect(self._apply_theme)
        theme.changed.connect(self._apply_theme)
        self._layout.addWidget(self._view, 1)
        self.open(self._page_wanted)

    def open(self, page: str) -> None:
        """Shows a page, which can be something like tools/index.html#name."""
        self._page_wanted = page
        if self._rules_wanted or self._is_guide_wanted:
            self.open_rules("")
        if self._view:
            path, _, anchor = page.partition("#")
            url = QUrl.fromLocalFile(str(VENDOR / "docs" / path))
            url.setFragment(anchor)
            self._view.load(url)

    def _apply_theme(self) -> None:
        dark = "true" if theme.dark else "false"
        self._page.setBackgroundColor(QColor(theme.colors.background))
        self._page.runJavaScript(f"document.documentElement.classList.toggle('bp3-dark', {dark})")
        self._view.setZoomFactor(1 + 0.1 * theme.zoom)


class CameraView(QWidget):
    """Shows a camera, to keep an eye on the robot."""

    def __init__(self, settings: QSettings):
        super().__init__()
        self.setMinimumSize(120, 90)
        self._settings = settings
        self._camera = None
        self._image = None
        self._select = IconButton("camera", tr("camera.select"), self._choose, "#abb3bf")
        self._select.setParent(self)

    @property
    def picture(self) -> QImage | None:
        """What the camera sees now, if it is on."""
        return QImage(self._image) if self._image is not None and not self._image.isNull() else None

    def resizeEvent(self, event) -> None:
        self._select.move(self.width() - 40, 8)

    def showEvent(self, event) -> None:
        self._start()

    def hideEvent(self, event) -> None:
        self._stop()

    def _start(self) -> None:
        from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaDevices, QVideoSink

        self._stop()
        devices = QMediaDevices.videoInputs()
        if not devices:
            self.update()
            return
        saved = self._settings.value("camera/device", "")
        default = QMediaDevices.defaultVideoInput()
        device = next((d for d in devices if bytes(d.id()).decode(errors="replace") == saved), default)
        self._camera = QCamera(device)
        self._sink = QVideoSink()
        self._sink.videoFrameChanged.connect(self._show_frame)
        self._capture = QMediaCaptureSession()
        self._capture.setCamera(self._camera)
        self._capture.setVideoSink(self._sink)
        self._camera.start()

    def _stop(self) -> None:
        if self._camera:
            self._camera.stop()
            self._capture.setCamera(None)
            self._camera.deleteLater()
        self._camera = self._image = None

    def _show_frame(self, frame) -> None:
        self._image = frame.toImage()
        self.update()

    def _choose(self) -> None:
        from PySide6.QtMultimedia import QMediaDevices

        menu = new_menu(self)
        group = QActionGroup(menu)
        for device in QMediaDevices.videoInputs():
            action = menu.addAction(device.description())
            action.setCheckable(True)
            action.setChecked(bool(self._camera) and self._camera.cameraDevice() == device)
            group.addAction(action)
            key = bytes(device.id()).decode(errors="replace")
            action.triggered.connect(lambda _, key=key: self._use(key))
        menu.exec(self._select.mapToGlobal(self._select.rect().bottomLeft()))

    def _use(self, device: str) -> None:
        self._settings.setValue("camera/device", device)
        self._start()

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("black"))
        if self._image is not None and not self._image.isNull():
            size = self._image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            area = QRectF(
                (self.width() - size.width()) / 2,
                (self.height() - size.height()) / 2,
                size.width(),
                size.height(),
            )
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(area, self._image)
        elif self._camera is None:
            painter.setPen(QColor("#abb3bf"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, tr("camera.none"))
