"""Plans a route on the field and turns it into pseudo code."""

from PySide6.QtCore import QSettings, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from whybricks.files import FileStorage
from whybricks.i18n import tr
from whybricks.route import Route, describe_route
from whybricks.settings import read_bool
from whybricks.ui.widgets import DropButton, IconButton, Switch, button, label, new_menu, scrollable
from whybricks.ui.wro_dialogs import number_field

LIST_HEIGHT = 168
# two steps, which is what most stops take
MIN_LIST_HEIGHT = 56


class RoutePanel(QWidget):
    """The motions of a route, below the field."""

    put_wanted = Signal(str, object)
    copy_wanted = Signal(object)
    # to look what is in the program now
    routes_wanted = Signal()
    close_wanted = Signal()
    resized = Signal()

    def __init__(self, field_map, storage: FileStorage, settings: QSettings):
        super().__init__()
        self._map = field_map
        self._settings = settings
        self._storage = storage
        self._is_filling = False
        # to go on where it was closed
        self.last = Route(is_compass=read_bool(settings, "wro/compassTurns", False))
        self._routes: dict[str, Route] = {}

        self._open = DropButton("route", tr("creation.open"), self._show_menu)
        self._open.setText(tr("creation.open"))
        # the name gets smaller first
        self._open.setFixedWidth(self._open.fontMetrics().horizontalAdvance(self._open.text()) + 54)
        self._clear = IconButton(
            "trash", tr("route.clear"), lambda: self._show(Route(is_compass=self._is_compass))
        )
        self._close = IconButton("cross", tr("route.stop"), self.close_wanted.emit)
        self._list = QTreeWidget()
        self._list.setRootIsDecorated(False)
        self._list.setHeaderHidden(True)
        self._list.setAccessibleName(tr("route.title"))
        # a stop can take several steps
        self._list.setSelectionMode(QTreeWidget.SelectionMode.ContiguousSelection)
        self._list.itemSelectionChanged.connect(self._choose)
        self._help = label(tr("route.help"), "help")
        # what to do at the selected stop
        self._backwards = Switch(tr("route.backwards"))
        self._backwards.toggled.connect(lambda on: self._change(backwards=on))
        self._turn = Switch(tr("route.turn"))
        self._turn.toggled.connect(lambda on: self._change(turn=self._heading.value() if on else None))
        self._heading = number_field(tr("route.turn"), 0, -180, 180, "°")
        self._heading.setFixedWidth(64)
        self._heading.valueChanged.connect(lambda value: self._turn.isChecked() and self._change(turn=value))
        self.name = QLineEdit("route")
        self.name.setAccessibleName(tr("creation.name"))
        self.name.textChanged.connect(self._update)
        self.name.returnPressed.connect(self._put)
        self._put_button = button(tr("route.addComments"), self._put)
        self._copy_button = button(tr("route.copy"), self._copy, "primary")

        top = QHBoxLayout()
        top.setSpacing(0)
        top.addWidget(self._open)
        top.addWidget(self.name, 1)
        top.addWidget(self._clear)
        top.addWidget(self._close)
        turn = QHBoxLayout()
        turn.addWidget(self._turn)
        turn.addWidget(self._heading)
        turn.addStretch()
        end = QHBoxLayout()
        end.addWidget(self._put_button)
        end.addWidget(self._copy_button, 1)
        # small windows don't have enough space for everything, but the buttons are always there
        self._content = QWidget()
        self._area = scrollable(self._content)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 0, 6, 0)
        outer.setSpacing(6)
        outer.addLayout(top)
        outer.addWidget(self._area, 1)
        outer.addLayout(end)
        self._bars = (top, end)
        layout = QVBoxLayout(self._content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self._help)
        layout.addWidget(self._list)
        layout.addWidget(self._backwards)
        layout.addLayout(turn)
        field_map.route_changed.connect(self._update)
        field_map.start_changed.connect(self._update)
        self._update()

    @property
    def _is_compass(self) -> bool:
        return self.last.is_compass

    @property
    def _key(self) -> str:
        return f"wro/route-{self._map.game.value}-{self._storage.key}"

    def load(self) -> None:
        """Goes on with the route for this field, also from last time."""
        self.last = Route.load(self._settings.value(self._key, "")) or Route(is_compass=self._is_compass)
        if self._map.route is not None:
            self._map.set_route(self.last)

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
        self._show(route)

    def _show(self, route: Route) -> None:
        self._map.set_route(route)

    # changes

    def _choose(self) -> None:
        if not self._is_filling and (items := self._list.selectedItems()):
            self._map.set_route(self._map.route, items[0].data(0, Qt.ItemDataRole.UserRole))

    def _change(self, **values: object) -> None:
        if not self._is_filling and self._map.route and self._map.selected >= 0:
            self._map.set_route(self._map.route.change(self._map.selected, **values), self._map.selected)

    def set_compass(self, on: bool) -> None:
        """Changes if turns say where to turn to, instead of how far."""
        self._settings.setValue("wro/compassTurns", on)
        field = self._map
        route = self.last.with_compass(on, field.frame, field.start_heading)
        if field.route is not None:
            field.set_route(route, field.selected)
        else:
            self.last = route
            self._settings.setValue(self._key, route.save())

    def _update(self) -> None:
        route = self._map.route
        if route is None:
            return
        if route != self.last:
            self.last = route
            self._settings.setValue(self._key, route.save())
        self._is_filling = True
        self._list.clear()
        for index, text in self._steps():
            item = QTreeWidgetItem(self._list, [text])
            item.setData(0, Qt.ItemDataRole.UserRole, index)
            item.setSelected(index == self._map.selected)
        stops = route.stops
        selected = stops[self._map.selected] if 0 <= self._map.selected < len(stops) else None
        self._help.setVisible(not stops)
        self._list.setVisible(bool(stops))
        for widget in (self._backwards, self._turn, self._heading):
            widget.setVisible(selected is not None)
        self._turn.setText(tr("route.turnTo" if route.is_compass else "route.turn"))
        self._turn.updateGeometry()
        if selected:
            self._backwards.setChecked(selected.backwards)
            self._turn.setChecked(selected.turn is not None)
            self._heading.setEnabled(selected.turn is not None)
            if selected.turn is not None:
                self._heading.setValue(selected.turn)
            for switch in (self._backwards, self._turn):
                switch.update()
        self._clear.setEnabled(bool(stops))
        self._copy_button.setEnabled(bool(stops))
        self._put_button.setEnabled(bool(stops) and bool(self.name.text().strip()))
        self._is_filling = False
        self._fit_list()
        self.updateGeometry()
        self.resized.emit()

    def _fit_list(self) -> None:
        """The list gets smaller before anything has to scroll."""
        self._list.setFixedHeight(self._wanted_list_height)
        self._content.layout().activate()
        missing = self._content.sizeHint().height() - self._area.height()
        if missing > 0 and self._list.isVisibleTo(self):
            self._list.setFixedHeight(max(MIN_LIST_HEIGHT, self._wanted_list_height - missing))
            self._content.layout().activate()
        if items := self._list.selectedItems():
            self._list.scrollToItem(items[-1])
            self._list.scrollToItem(items[0])

    @property
    def _wanted_list_height(self) -> int:
        count = self._list.topLevelItemCount()
        rows = count * self._list.sizeHintForRow(0) if count else 0
        return min(LIST_HEIGHT, max(MIN_LIST_HEIGHT, rows + 4))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_list()

    def sizeHint(self) -> QSize:
        """What it takes to show the whole list."""
        return self._get_size(self._wanted_list_height)

    @property
    def compact_height(self) -> int:
        """What it takes to scroll nothing but the list."""
        return self._get_size(MIN_LIST_HEIGHT).height()

    def _get_size(self, list_height: int) -> QSize:
        content = self._content.sizeHint()
        if self._list.isVisibleTo(self):
            content += QSize(0, list_height - self._list.height())
        return content + QSize(12, sum(bar.sizeHint().height() + 6 for bar in self._bars))

    def minimumSizeHint(self) -> QSize:
        return QSize(super().minimumSizeHint().width(), 110)

    def _put(self) -> None:
        if self._put_button.isEnabled():
            self.put_wanted.emit(self.name.text().strip(), [text for _, text in self._steps()])

    def _copy(self) -> None:
        self.copy_wanted.emit([text for _, text in self._steps()])

    def _steps(self) -> list[tuple[int, str]]:
        field = self._map
        return describe_route(field.route, field.frame, field.start_heading, field.unit)
