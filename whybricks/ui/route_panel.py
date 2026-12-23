"""Plans a route on the field and turns it into code."""

import re

from PySide6.QtCore import QSettings, QSize, Signal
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
from whybricks.route import Route
from whybricks.ui.widgets import DropButton, IconButton, Switch, button, label, scrollable
from whybricks.ui.wro_dialogs import number_field
from whybricks.wro import turn_to


class RoutePanel(QWidget):
    """The motions of a route, below the field."""

    put_wanted = Signal(str, object)
    close_wanted = Signal()

    def __init__(self, field_map, storage: FileStorage, settings: QSettings):
        super().__init__()
        self._map = field_map
        self._settings = settings
        self._is_filling = False
        # to go on where it was closed
        self.last = Route(is_compass=settings.value("wro/compass", True, bool))
        self._routes: dict[str, Route] = {}

        self._open = DropButton("route", tr("creation.open"), self._show_menu)
        self._open.setText(tr("creation.open"))
        self._clear = IconButton(
            "trash", tr("route.clear"), lambda: self._show(Route(is_compass=self._is_compass))
        )
        self._close = IconButton("cross", tr("route.stop"), self.close_wanted.emit)
        self._list = QTreeWidget()
        self._list.setRootIsDecorated(False)
        self._list.setHeaderHidden(True)
        self._list.setAccessibleName(tr("route.title"))
        self._list.setFixedHeight(112)
        self._list.setColumnCount(2)
        self._list.itemSelectionChanged.connect(self._choose)
        self._help = label(tr("route.help"), "help")
        self._compass = Switch(tr("route.compass"))
        self._compass.setChecked(self.last.is_compass)
        self._compass.setToolTip(tr("route.compassHelp"))
        self._compass.toggled.connect(self._change_compass)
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
        self._put_button = button(tr("creation.put"), self._put, "primary")

        top = QHBoxLayout()
        top.setSpacing(0)
        for widget in (self._open, self._clear, self._close):
            top.addWidget(widget)
        turn = QHBoxLayout()
        turn.addWidget(self._turn)
        turn.addWidget(self._heading)
        turn.addStretch()
        end = QHBoxLayout()
        end.addWidget(self.name, 1)
        end.addWidget(self._put_button)
        # small windows don't have enough space for everything
        self._content = QWidget()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scrollable(self._content))
        layout = QVBoxLayout(self._content)
        layout.setContentsMargins(6, 0, 6, 0)
        layout.setSpacing(6)
        layout.addLayout(top)
        layout.addWidget(self._help)
        layout.addWidget(self._list)
        layout.addWidget(self._backwards)
        layout.addLayout(turn)
        layout.addWidget(self._compass)
        layout.addLayout(end)
        field_map.route_changed.connect(self._update)
        field_map.start_changed.connect(self._update)
        self._update()

    @property
    def _is_compass(self) -> bool:
        return self._compass.isChecked()

    def forget(self) -> None:
        """Another field has other places."""
        self.last = Route(is_compass=self._is_compass)
        if self._map.route is not None:
            self._map.set_route(self.last)

    # what the program has

    def set_routes(self, routes: dict[str, Route]) -> None:
        self._routes = routes

    def make_menu(self) -> QMenu:
        menu = QMenu(self)
        for name, route in self._routes.items():
            menu.addAction(name).triggered.connect(lambda _, n=name, r=route: self.open_route(n, r))
        if not self._routes:
            menu.addAction(tr("route.none")).setEnabled(False)
        return menu

    def _show_menu(self) -> None:
        self.make_menu().exec(self._open.mapToGlobal(self._open.rect().bottomLeft()))

    def open_route(self, name: str, route: Route) -> None:
        self.name.setText(name)
        self._show(route)

    def _show(self, route: Route) -> None:
        self._map.set_route(route)

    # changes

    def _choose(self) -> None:
        if not self._is_filling and (items := self._list.selectedItems()):
            self._map.set_route(self._map.route, self._list.indexOfTopLevelItem(items[0]))

    def _change(self, **values: object) -> None:
        if not self._is_filling and self._map.route and self._map.selected >= 0:
            self._map.set_route(self._map.route.change(self._map.selected, **values), self._map.selected)

    def _change_compass(self, on: bool) -> None:
        self._settings.setValue("wro/compass", on)
        if not self._is_filling and self._map.route is not None:
            self._map.set_route(Route(self._map.route.stops, on), self._map.selected)

    def _update(self) -> None:
        route = self._map.route
        if route is None:
            return
        self.last = route
        self._is_filling = True
        self._compass.setChecked(route.is_compass)
        self._compass.update()
        self._list.clear()
        heading = self._map.start_heading
        for i, (stop, leg) in enumerate(zip(route.stops, route.legs(self._map.frame)), 1):
            turn = leg.heading if route.is_compass else round(turn_to(leg.heading - heading))
            heading = leg.heading if stop.turn is None else stop.turn
            key = "route.legCompass" if route.is_compass else "route.leg"
            item = QTreeWidgetItem(self._list, [f"{i}", tr(key, turn=turn, distance=leg.distance)])
            item.setSelected(i - 1 == self._map.selected)
        self._list.resizeColumnToContents(0)
        stops = route.stops
        selected = stops[self._map.selected] if 0 <= self._map.selected < len(stops) else None
        self._help.setVisible(not stops)
        self._list.setVisible(bool(stops))
        for widget in (self._backwards, self._turn, self._heading):
            widget.setVisible(selected is not None)
        if selected:
            self._backwards.setChecked(selected.backwards)
            self._turn.setChecked(selected.turn is not None)
            self._heading.setEnabled(selected.turn is not None)
            if selected.turn is not None:
                self._heading.setValue(selected.turn)
            for switch in (self._backwards, self._turn):
                switch.update()
        self._clear.setEnabled(bool(stops))
        self._put_button.setEnabled(
            bool(stops) and bool(re.fullmatch(r"[A-Za-z_]\w*", self.name.text().strip()))
        )
        self._is_filling = False
        self._content.layout().activate()
        self.setMaximumHeight(self._content.sizeHint().height())
        self.updateGeometry()

    def sizeHint(self) -> QSize:
        return self._content.sizeHint()

    def minimumSizeHint(self) -> QSize:
        return QSize(100, 110)

    def _put(self) -> None:
        if self._put_button.isEnabled():
            self.put_wanted.emit(self.name.text().strip(), self._map.route)
