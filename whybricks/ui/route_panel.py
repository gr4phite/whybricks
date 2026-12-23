"""The steps of a route as pseudo code, next to the program or in the pop-up where it is planned."""

import re

from PySide6.QtCore import QSettings, QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QStackedLayout,
    QStyledItemDelegate,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from whybricks.files import FileStorage
from whybricks.i18n import tr
from whybricks.route import Move, Route
from whybricks.settings import read_bool
from whybricks.ui.theme import RED, icon, icon_pixmap, theme
from whybricks.ui.widgets import (
    Dialog,
    DropButton,
    IconButton,
    Switch,
    button,
    label,
    new_menu,
)
from whybricks.ui.wro_dialogs import number_field

LIST_HEIGHT = 194
# two steps, which is what most stops take
MIN_LIST_HEIGHT = 58
# in the pop-up
PANEL_WIDTH = 280
NARROW = 900
MIN_PANEL_WIDTH = 226
BAR_HEIGHT = 44
AROUND_DIALOG = 24
# the field draws it itself, because knobs can be a bit outside of the field
DIALOG_MARGIN = 16


class NumberDelegate(QStyledItemDelegate):
    """Edits only the number of a step."""

    edited = Signal(int, float)

    def createEditor(self, parent, option, index) -> QLineEdit:
        return QLineEdit(parent)

    def setEditorData(self, editor, index) -> None:
        if not editor.isModified():
            editor.setText(re.search(r"-?[\d.]+", index.data())[0])
            editor.selectAll()

    def setModelData(self, editor, model, index) -> None:
        try:
            value = float(editor.text().replace(",", ".").rstrip("° cm"))
        except ValueError:
            return
        if editor.isModified() and abs(value) < 10_000:
            self.edited.emit(index.row(), value)


class StepList(QTreeWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setRootIsDecorated(False)
        self.setHeaderHidden(True)
        self.setAccessibleName(tr("route.title"))
        # a stop can take several steps
        self.setSelectionMode(QTreeWidget.SelectionMode.ContiguousSelection)
        triggers = QTreeWidget.EditTrigger
        self.setEditTriggers(triggers.DoubleClicked | triggers.EditKeyPressed)
        self.setToolTip(tr("route.editHelp"))

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            event.ignore()
        else:
            super().keyPressEvent(event)


class RoutePanel(QWidget):
    """What to do in a route. The field shows the same route."""

    put_wanted = Signal(str, object)
    copy_wanted = Signal(object)
    # to look what is in the program now
    routes_wanted = Signal()
    robots_wanted = Signal()
    large_wanted = Signal()
    close_wanted = Signal()
    resized = Signal()

    def __init__(self, field_map, storage: FileStorage, settings: QSettings):
        super().__init__()
        self._map = field_map
        self._settings = settings
        self._storage = storage
        self._is_filling = False
        self._is_large = False
        self._shown: object = None
        field_map.is_compass = read_bool(settings, "wro/compassTurns", False)
        # to go on where it was closed
        self.last = Route()
        self._routes: dict[str, Route] = {}

        self.robot_button = DropButton("build", tr("field.robotMenu"), self.robots_wanted.emit)
        self._open = DropButton("folder-open", tr("creation.open"), self._show_menu)
        self._open.setText(tr("creation.open"))
        # the name gets smaller first
        self._open.setFixedWidth(self._open.fontMetrics().horizontalAdvance(self._open.text()) + 54)
        self.name = QLineEdit("A")
        self.name.setAccessibleName(tr("route.name"))
        self.name.setToolTip(tr("route.name"))
        self.name.textChanged.connect(self._update)
        self.name.returnPressed.connect(self._put)
        self._undo = IconButton("undo", tr("route.undo"), field_map.undo)
        self._clear = IconButton("trash", tr("route.clear"), lambda: field_map.set_route(Route()))
        self._enlarge = IconButton("enlarge", tr("route.start"), self.large_wanted.emit)
        self._close = IconButton("cross", tr("route.stop"), self.close_wanted.emit)
        self._list = StepList()
        self._list.itemSelectionChanged.connect(self._choose)
        self._delegate = NumberDelegate(self._list)
        # the list can only be filled again after the editor in it is gone
        self._delegate.edited.connect(self._edit, Qt.ConnectionType.QueuedConnection)
        self._list.setItemDelegate(self._delegate)
        self._help = label(tr("route.help"), "muted")
        self._warning = label("", "warning")
        # what to do at the selected stop
        self._stop = QWidget()
        self._title = label("", "title", wrap=False)
        self._remove = IconButton("trash", tr("route.removeStop"), field_map.remove_selected)
        self._backwards = Switch(tr("route.backwards"))
        self._backwards.toggled.connect(lambda on: self._change(backwards=on))
        self._compass = Switch(tr("route.compass"))
        self._compass.setToolTip(tr("route.compassHelp"))
        self._compass.toggled.connect(self._change_compass)
        self._turn = Switch(tr("route.turn"))
        self._turn.toggled.connect(lambda on: self._change(turn=self._heading.value() if on else None))
        self._heading = number_field(tr("route.turn"), 0, -180, 180, "°")
        self._heading.setFixedWidth(60)
        self._heading.valueChanged.connect(lambda value: self._turn.isChecked() and self._change(turn=value))
        self._put_button = button(tr("route.addComments"), self._put)
        self._copy_button = button(tr("route.copy"), self._copy, "primary")

        self._top = QHBoxLayout()
        self._top.setSpacing(4)
        self._top.addWidget(self._open)
        self._top.addWidget(self.name, 1)
        self._top.addSpacing(4)
        for widget in (self._undo, self._clear, self._enlarge, self._close):
            self._top.addWidget(widget)
        # below the field in the pop-up. Either the help or what to do at the selected stop.
        self.stop_bar = QWidget()
        self._pages = QStackedLayout(self.stop_bar)
        self._pages.setContentsMargins(0, 0, 0, 0)
        self._pages.addWidget(self._help)
        self._pages.addWidget(self._stop)
        kind, turn = QHBoxLayout(), QHBoxLayout()
        for widget in (self._title, self._backwards, self._compass):
            kind.addWidget(widget)
        kind.addStretch()
        for widget in (self._turn, self._heading):
            turn.addWidget(widget)
        turn.addStretch()
        turn.addWidget(self._remove)
        self._stop_rows = QBoxLayout(QBoxLayout.Direction.LeftToRight, self._stop)
        self._stop_rows.setContentsMargins(0, 0, 0, 0)
        self._stop_rows.addLayout(kind)
        self._stop_rows.addLayout(turn, 1)
        for row in (kind, turn, self._stop_rows):
            row.setSpacing(16)
        self.set_narrow(False)
        self._end = QHBoxLayout()
        self._end.setSpacing(8)
        self._end.addWidget(self._put_button, 1)
        self._end.addWidget(self._copy_button, 1)
        self._rows = QVBoxLayout(self)
        self._rows.addWidget(self.robot_button)
        self._rows.addLayout(self._top)
        self._rows.addWidget(self._list, 1)
        self._rows.addWidget(self._warning)
        self._rows.addLayout(self._end)
        self.set_large(False)
        field_map.route_changed.connect(self._update)
        field_map.start_changed.connect(self._update)

    def set_large(self, on: bool) -> None:
        """In the pop-up, there is space for everything. Next to the program, the steps are enough."""
        self._is_large = on
        self._rows.setContentsMargins(*((0, 0, 0, 0) if on else (6, 4, 6, 0)))
        self._rows.setSpacing(12 if on else 8)
        for widget in (self.robot_button, self._undo, self._clear):
            widget.setVisible(on)
        for widget in (self._enlarge, self._close):
            widget.setVisible(not on)
        if not on:
            self.stop_bar.setParent(self)
            self.stop_bar.hide()
        self.setMinimumWidth(MIN_PANEL_WIDTH if on else 0)
        self.setMaximumWidth(PANEL_WIDTH if on else 16777215)
        self._list.setMinimumHeight(MIN_LIST_HEIGHT)
        self._update()

    def set_narrow(self, on: bool) -> None:
        """Takes two lines for the selected stop."""
        directions = QBoxLayout.Direction
        self._stop_rows.setDirection(directions.TopToBottom if on else directions.LeftToRight)
        self._stop_rows.setSpacing(4 if on else 16)
        self.stop_bar.setFixedHeight(BAR_HEIGHT * 2 if on else BAR_HEIGHT)

    @property
    def key(self) -> str:
        return f"wro/{self._map.name_of('route')}-{self._storage.key}"

    def load(self) -> None:
        """Goes on with the route for this field and robot, also from last time."""
        self.last = Route.load(self._settings.value(self.key, "")) or Route()
        self._map.forget_changes()
        if self._map.route is not None:
            self._map.set_route(self.last, remember=False)

    # what the program has

    def set_routes(self, routes: dict[str, Route]) -> None:
        self._routes = routes

    def make_menu(self) -> QMenu:
        menu = new_menu(self)
        for name, route in self._routes.items():
            menu.addAction(name).triggered.connect(lambda _, n=name, r=route: self.open_route(n, r))
        if not self._routes:
            menu.addAction(tr("route.none")).setEnabled(False)
        return menu

    def _show_menu(self) -> None:
        self.routes_wanted.emit()
        self.make_menu().exec(self._open.mapToGlobal(self._open.rect().bottomLeft()))

    def open_route(self, name: str, route: Route) -> None:
        self.name.setText(name)
        self._map.set_route(route)

    # changes

    def keyPressEvent(self, event) -> None:
        # the same keys as on the field
        if not self._map.press_route_key(event):
            super().keyPressEvent(event)

    def _choose(self) -> None:
        if not self._is_filling and (items := self._list.selectedItems()):
            self._map.set_route(self._map.route, items[0].data(0, Qt.ItemDataRole.UserRole))

    def _change(self, **values: object) -> None:
        if not self._is_filling and self._map.selected_stop:
            self._map.set_route(self._map.route.change(self._map.selected, **values), self._map.selected)

    def _change_compass(self, on: bool) -> None:
        if not self._is_filling:
            self._map.set_stop_compass(self._map.selected, on)

    def _edit(self, row: int, value: float) -> None:
        moves = self._map.moves
        if row < len(moves):
            move = moves[row]
            value *= self._map.unit.size if move.is_drive else 1
            self._map.set_route(self._map.route.with_move(move, value, self._map.frame), move.index)

    def set_compass(self, on: bool) -> None:
        """Changes if turns say where to turn to, instead of how far."""
        self._settings.setValue("wro/compassTurns", on)
        field = self._map
        field.is_compass = on
        route = self.last.with_compass(on, field.frame, field.start_heading)
        if field.route is not None:
            field.set_route(route, field.selected)
        else:
            self.last = route
            self._settings.setValue(self.key, route.save())

    # showing it

    def _update(self) -> None:
        route = self._map.route
        if route is None:
            return
        if route != self.last:
            self.last = route
            self._settings.setValue(self.key, route.save())
        self._is_filling = True
        self._fill_list()
        for i in range(self._list.topLevelItemCount()):
            item = self._list.topLevelItem(i)
            item.setSelected(item.data(0, Qt.ItemDataRole.UserRole) == self._map.selected)
        if items := self._list.selectedItems():
            self._list.scrollToItem(items[-1])
            self._list.scrollToItem(items[0])
        has_stops = bool(route.stops)
        self._warning.setVisible(self._is_large and bool(self._warning.text()))
        self._show_stop()
        self._undo.setEnabled(self._map.can_undo)
        self._clear.setEnabled(has_stops)
        self._copy_button.setEnabled(has_stops)
        self._put_button.setEnabled(has_stops and bool(self.name.text().strip()))
        self._is_filling = False
        self.updateGeometry()
        self.resized.emit()

    def _show_stop(self) -> None:
        stop = self._map.selected_stop
        self._pages.setCurrentWidget(self._help if stop is None else self._stop)
        if stop is None:
            return
        self._title.setText(tr("route.stopNumber", number=self._map.selected + 1))
        self._turn.setText(tr("route.turnTo" if stop.turn_compass else "route.turn"))
        self._turn.updateGeometry()
        self._backwards.setChecked(stop.backwards)
        self._compass.setChecked(stop.compass and (stop.turn is None or stop.turn_compass))
        self._turn.setChecked(stop.turn is not None)
        self._heading.setEnabled(stop.turn is not None)
        self._heading.setValue(stop.turn or 0)
        for switch in (self._backwards, self._compass, self._turn):
            switch.update()

    def _fill_list(self) -> None:
        """Only if it changed. Otherwise a click would never become a double click."""
        moves, hits = self._map.plan
        lines = [(move.index, move.write(self._map.unit), i in hits) for i, move in enumerate(moves)]
        if lines == self._shown:
            return
        self._shown = lines
        self._list.clear()
        for index, text, is_hit in lines:
            item = QTreeWidgetItem(self._list, [text])
            item.setData(0, Qt.ItemDataRole.UserRole, index)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            if is_hit:
                picture = icon("warning-sign", RED)
                picture.addPixmap(icon_pixmap("warning-sign", theme.colors.on_active), QIcon.Mode.Selected)
                item.setIcon(0, picture)
        self._warning.setText(self._describe_hit(moves[min(hits)]) if hits else "")

    def _describe_hit(self, move: Move) -> str:
        number = move.index + 1
        if move.is_drive:
            return tr("route.hit.drive", number=number)
        place = number if move.is_last else number - 1
        return tr("route.hit.turn", number=place) if place else tr("route.hit.start")

    def sizeHint(self) -> QSize:
        """Next to the program, it only takes what the steps need."""
        size = super().sizeHint()
        count = self._list.topLevelItemCount()
        rows = count * self._list.sizeHintForRow(0) + 4 if count else 0
        wanted = MIN_LIST_HEIGHT if self._is_large else min(LIST_HEIGHT, max(MIN_LIST_HEIGHT, rows))
        size.setWidth(PANEL_WIDTH)
        size.setHeight(size.height() - self._list.sizeHint().height() + wanted)
        return size

    @property
    def _lines(self) -> list[str]:
        return [move.write(self._map.unit) for move in self._map.moves]

    def _put(self) -> None:
        if self._put_button.isEnabled():
            self.put_wanted.emit(self.name.text().strip(), self._lines)

    def _copy(self) -> None:
        self.copy_wanted.emit(self._lines)


class RouteDialog(Dialog):
    """Almost as large as the window. It borrows the field, so everything is where it was."""

    def __init__(self, window: QWidget, field_map: QWidget, readout: QWidget, panel: RoutePanel):
        super().__init__(window, tr("route.title"), "route")
        self._map = field_map
        left = QVBoxLayout()
        left.setSpacing(0)
        left.addWidget(field_map, 1)
        left.addWidget(readout)
        left.addWidget(panel.stop_bar)
        panel.stop_bar.setContentsMargins(DIALOG_MARGIN, 0, DIALOG_MARGIN, 0)
        panel.stop_bar.show()
        right = QVBoxLayout()
        right.setContentsMargins(0, DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN - 8)
        right.addWidget(panel)
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addLayout(left, 1)
        row.addLayout(right)
        self._panel, self._readout = panel, readout
        self.body.addLayout(row)
        self.body.setContentsMargins(0, 0, 0, 8)
        self._footer.setContentsMargins(0, 0, 0, 0)

    def focus_first(self) -> None:
        self._map.setFocus()

    def _place(self) -> None:
        """As wide as possible, and as high as the field is then."""
        around = min(AROUND_DIALOG, self.width() // 40)
        width = self.width() - 2 * around
        self._panel.set_narrow(width < NARROW)
        below = self._readout.height() + self._panel.stop_bar.height()
        field = self._map.heightForWidth(width - PANEL_WIDTH - DIALOG_MARGIN)
        height = max(field + below + 8, self._scrolled.sizeHint().height()) + self._header.height()
        height = min(height, self.height() - 2 * around)
        self.card.setGeometry(around, (self.height() - height) // 2, width, height)
