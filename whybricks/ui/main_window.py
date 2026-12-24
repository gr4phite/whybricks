"""The main window. Connects the user interface to the hub and the files."""

import io
import json
import logging
import sys
import time
import traceback
import zipfile
from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings, Qt, QTimer
from PySide6.QtGui import QIcon, QImage, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from whybricks import desktop
from whybricks.camera import CODE_MARK, CODE_NAMES, load_camera, save_camera, write_camera_code
from whybricks.constants import APP_NAME, RESOURCES, URL_BLUETOOTH_HELP, VENDOR
from whybricks.creations import (
    Picture,
    find_creations,
    put_code,
    put_in_program,
    used_names,
    write_call,
    write_code,
    write_test,
)
from whybricks.files import FileStorage
from whybricks.hub import ble, flash_ble, usb
from whybricks.hub import protocol as pb
from whybricks.hub.protocol import HubKind
from whybricks.hub.runner import AsyncRunner
from whybricks.hub.session import HubSession, Link, Runtime, Transport
from whybricks.i18n import percent, tr
from whybricks.python.completion import CompletionEngine
from whybricks.python.modules import (
    CODE_ERRORS,
    EXTENSION,
    CompileError,
    FileNameValidation,
    compile_mpy,
    validate_file_name,
)
from whybricks.python.parameters import set_values
from whybricks.route import Written, find_routes, put_route
from whybricks.settings import read_bool, read_json, read_number
from whybricks.telemetry import Telemetry
from whybricks.ui.camera_dialog import CameraDialog
from whybricks.ui.creation_dialogs import CreationDialog, PictureDialog, TuneDialog
from whybricks.ui.dialogs import (
    AboutDialog,
    DeleteDialog,
    HubChooser,
    LinuxDialog,
    NameDialog,
    NewFileDialog,
    ProgramsDialog,
    ReplaceAction,
    ReplaceDialog,
    UsbChooser,
    needs_usb_rules,
)
from whybricks.ui.editor_panel import EditorPanel
from whybricks.ui.editor_tools import make_template
from whybricks.ui.field import Field
from whybricks.ui.firmware_dialog import FirmwareDialog, InstallJob, RestoreJob
from whybricks.ui.git_panel import GitPanel
from whybricks.ui.graph import Graph
from whybricks.ui.installer import Installer
from whybricks.ui.panels import CameraView, Docs, Explorer, Settings, StatusBar
from whybricks.ui.parameters_panel import ParametersPanel
from whybricks.ui.projects import ProjectMenu, remember_project
from whybricks.ui.terminal import Terminal
from whybricks.ui.theme import app_pixmap, theme
from whybricks.ui.widgets import (
    Dialog,
    FloatingButton,
    Splitter,
    Toast,
    Toaster,
    ToolbarButton,
    ToolbarGroup,
    open_url,
)

logger = logging.getLogger(__name__)

USB_POLL_INTERVAL = 2000


class MainWindow(QWidget):
    def __init__(self, settings: QSettings, storage: FileStorage, runner: AsyncRunner):
        super().__init__()
        self._settings = settings
        self._storage = storage
        self._runner = runner
        self.session = HubSession(runner, self)
        self.engine = CompletionEngine(self)
        self._last_runtime = self.session.runtime
        self._is_new_run = False
        self._can_follow = False
        self._is_test = False
        # what to run after connecting
        self._run_next = ""
        self._known_usb: set[usb.UsbHub] | None = None
        self.projects = ProjectMenu(self, settings)

        self.setObjectName("window")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setWindowTitle(APP_NAME)

        self._build()
        self.toaster = Toaster(self)
        self.installer = Installer(self.session, self.toaster, self)
        self.git = GitPanel(self, self._storage, self._runner, self.toaster, settings)
        self.explorer.add_footer(self.git)
        self._connect()
        self._update()

        geometry = settings.value("window/geometry")
        if not (isinstance(geometry, QByteArray) and self.restoreGeometry(geometry)):
            self.resize(1280, 800)

    # layout

    def _build(self) -> None:
        self.explorer_button = ToolbarButton("files", tr("toolbar/buttons/explorer.label"))
        self.settings_button = ToolbarButton("cog", tr("toolbar/buttons/settings.label"))
        self.parameters_button = ToolbarButton("sliders", tr("toolbar/buttons/parameters.label"))
        self.usb_button = ToolbarButton("usb-disconnected", tr("toolbar/buttons/usb.label"))
        self.bluetooth_button = ToolbarButton("bluetooth-disconnected", tr("toolbar/buttons/bluetooth.label"))
        self.run_button = ToolbarButton("run", tr("toolbar/buttons/run.label"))
        self.stop_button = ToolbarButton("stop", tr("toolbar/buttons/stop.label"))
        self.repl_button = ToolbarButton("repl", tr("toolbar/buttons/repl.label"))

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(15, 10, 15, 10)
        toolbar.setSpacing(20)
        toolbar.addWidget(ToolbarGroup(self.explorer_button, self.parameters_button, self.settings_button))
        toolbar.addWidget(ToolbarGroup(self.usb_button, self.bluetooth_button))
        toolbar.addWidget(ToolbarGroup(self.run_button, self.stop_button, self.repl_button))
        toolbar.addStretch()

        self.explorer = Explorer(self._storage)
        self.settings_panel = Settings(desktop.can_install(), self._settings)
        self._sidebar = QStackedWidget()
        self._sidebar.setObjectName("sidebar")
        self._sidebar.setFixedWidth(250)
        self._sidebar.addWidget(self.explorer)
        self._sidebar.addWidget(self.settings_panel)
        self.parameters_panel = ParametersPanel()
        self._sidebar.addWidget(self.parameters_panel)

        self.editor_panel = EditorPanel(self._storage, self.engine, self._settings, self)
        self.camera = CameraView(self._settings)
        self.camera.hide()
        self.terminal = Terminal()
        self.telemetry = Telemetry(self)
        self.graph = Graph(self.telemetry)
        self.graph.hide()
        self.field = Field(self.telemetry, self._storage, self._settings, self._runner, self)
        self.field.hide()
        self.docs = Docs(self._runner)
        self.docs.hide()

        # camera above field
        self._side = Splitter(Qt.Orientation.Vertical)
        self._side.addWidget(self.camera)
        self._side.addWidget(self.field)
        # editor | camera and field
        self._upper = Splitter(Qt.Orientation.Horizontal)
        self._upper.addWidget(self.editor_panel)
        self._upper.addWidget(self._side)
        # terminal | graph
        self._lower = Splitter(Qt.Orientation.Horizontal)
        self._lower.addWidget(self.terminal)
        self._lower.addWidget(self.graph)
        # above the terminal
        self._above = QWidget()
        above = QVBoxLayout(self._above)
        above.setContentsMargins(0, 0, 0, 0)
        above.addWidget(self._upper)
        self._middle = Splitter(Qt.Orientation.Vertical)
        self._middle.addWidget(self._above)
        self._middle.addWidget(self._lower)
        # next to the docs
        left = QWidget()
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self._sidebar)
        body.addWidget(self._middle, 1)
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(toolbar)
        column.addLayout(body, 1)
        self._outer = Splitter(Qt.Orientation.Horizontal)
        self._outer.addWidget(left)
        self._outer.addWidget(self.docs)
        for splitter in (self._side, self._upper, self._lower, self._middle, self._outer):
            splitter.setStretchFactor(0, 1)
            splitter.setStretchFactor(1, 0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._outer, 1)
        self.status_bar = StatusBar(self.session, self.engine)
        layout.addWidget(self.status_bar)

        self._docs_button = FloatingButton("manual", self._above)
        self._terminal_button = FloatingButton("console", self._above)
        self._graph_button = FloatingButton("graph", self._above)
        self._field_button = FloatingButton("field", self._above)
        self._camera_button = FloatingButton("camera", self._above)
        self._floating = (
            self._docs_button,
            self._terminal_button,
            self._graph_button,
            self._field_button,
            self._camera_button,
        )
        self._above.installEventFilter(self)

        for splitter, name, default in (
            (self._upper, "camera", 40),
            (self._side, "field", 50),
            (self._middle, "terminal", 20),
            (self._lower, "graph", 60),
            (self._outer, "docs", 30),
        ):
            splitter.splitterMoved.connect(lambda *_, s=splitter, n=name: self._save_split(s, n))
            splitter.share = read_number(self._settings, f"split/{name}", default, 5, 95)
        panel = self._settings.value("window/sidebar", "settings_panel")
        if panel in ("explorer", "settings_panel", "parameters_panel"):
            self.show_sidebar(panel)
        else:
            self._sidebar.hide()
        self.terminal.setVisible(read_bool(self._settings, "window/terminal", True))
        self.graph.setVisible(read_bool(self._settings, "window/graph", False))
        self.field.setVisible(read_bool(self._settings, "window/field", False))
        self._hide_empty()

    def _hide_empty(self) -> None:
        self._lower.setVisible(not (self.terminal.isHidden() and self.graph.isHidden()))
        self._side.setVisible(not (self.camera.isHidden() and self.field.isHidden()))

    def _save_split(self, splitter: Splitter, name: str) -> None:
        sizes = splitter.sizes()
        if sum(sizes) and sizes[1]:
            splitter.share = 100 * sizes[1] / sum(sizes)
            self._settings.setValue(f"split/{name}", splitter.share)

    def _apply_splits(self) -> None:
        for splitter in (self._outer, self._middle, self._lower, self._upper, self._side):
            total = (
                splitter.width() if splitter.orientation() == Qt.Orientation.Horizontal else splitter.height()
            )
            second = int(total * splitter.share / 100)
            splitter.setSizes([total - second, second])

    def _place_floating(self) -> None:
        x = self._above.width() - 5 - 45 * len(self._floating)
        if self._docs_button.isVisible() and not self._side.isVisible():
            bar = self.editor_panel.editor.verticalScrollBar()
            if self.editor_panel.active and bar.isVisible():
                x -= 8
        for b in self._floating:
            b.move(x, self._above.height() - 50)
            b.raise_()
            x += 45

    def eventFilter(self, watched, event) -> bool:
        if watched is self._above and event.type() in (event.Type.Resize, event.Type.LayoutRequest):
            QTimer.singleShot(0, self._place_floating)
        return False

    def showEvent(self, event) -> None:
        super().showEvent(event)
        # otherwise the first button looks like it is selected
        self.setFocus()
        QTimer.singleShot(0, self._apply_splits)

    def show_sidebar(self, panel: str) -> None:
        self._sidebar.setCurrentWidget(getattr(self, panel))
        self._sidebar.show()
        self._update_parameters()
        self._settings.setValue("window/sidebar", panel)
        self._update_views()

    def _toggle_sidebar(self, panel: str) -> None:
        if self._sidebar.isVisible() and self._sidebar.currentWidget() is getattr(self, panel):
            self._sidebar.hide()
            self._settings.setValue("window/sidebar", "")
            self._update_views()
        else:
            self.show_sidebar(panel)

    def _toggle_view(self, view: QWidget, splitter: Splitter) -> None:
        view.setVisible(view.isHidden())
        self._hide_empty()
        self._apply_splits()
        self._settings.setValue("window/terminal", not self.terminal.isHidden())
        self._settings.setValue("window/graph", not self.graph.isHidden())
        self._settings.setValue("window/field", not self.field.isHidden())
        self._update_views()
        QTimer.singleShot(0, self._place_floating)

    def _update_views(self) -> None:
        for b, panel, name in (
            (self.explorer_button, "explorer", "explorer"),
            (self.parameters_button, "parameters_panel", "parameters"),
            (self.settings_button, "settings_panel", "settings"),
        ):
            shown = not self._sidebar.isHidden() and self._sidebar.currentWidget() is getattr(self, panel)
            b.setToolTip(tr(f"toolbar/buttons/{name}.tooltip.{'hide' if shown else 'show'}"))
        if hasattr(self, "_floating"):
            for b, view, name in (
                (self._docs_button, self.docs, "docs"),
                (self._terminal_button, self.terminal, "terminal"),
                (self._graph_button, self.graph, "graph"),
                (self._field_button, self.field, "field"),
                (self._camera_button, self.camera, "camera"),
            ):
                shown = not view.isHidden()
                text = tr(f"app.{name}.{'hide' if shown else 'show'}")
                # the terminal is normally there, so it does not stand out
                b.setChecked(shown and view is not self.terminal)
                b.setToolTip(text)
                b.setAccessibleName(text)

    # behavior

    def _connect(self) -> None:
        self.explorer_button.clicked.connect(lambda: self._toggle_sidebar("explorer"))
        self.parameters_button.clicked.connect(lambda: self._toggle_sidebar("parameters_panel"))
        self.settings_button.clicked.connect(lambda: self._toggle_sidebar("settings_panel"))
        self.bluetooth_button.clicked.connect(self._toggle_bluetooth)
        self.usb_button.clicked.connect(self._toggle_usb)
        self.run_button.clicked.connect(lambda: self.run_program())
        self.stop_button.clicked.connect(self.session.stop_program)
        self.repl_button.clicked.connect(self.session.start_repl)
        self._docs_button.clicked.connect(lambda: self._toggle_view(self.docs, self._outer))
        self._terminal_button.clicked.connect(lambda: self._toggle_view(self.terminal, self._middle))
        self._graph_button.clicked.connect(lambda: self._toggle_view(self.graph, self._lower))
        self._field_button.clicked.connect(lambda: self._toggle_view(self.field, self._side))
        self._camera_button.clicked.connect(lambda: self._toggle_view(self.camera, self._side))

        for key, action in (
            ("F5", self.run_program),
            ("F6", self.session.stop_program),
            ("Ctrl++", lambda: theme.set_zoom(theme.zoom + 1)),
            ("Ctrl+=", lambda: theme.set_zoom(theme.zoom + 1)),
            ("Ctrl+-", lambda: theme.set_zoom(theme.zoom - 1)),
            ("Ctrl+0", lambda: theme.set_zoom(0)),
            ("Ctrl+N", self.create_file),
            (
                "Ctrl+W",
                lambda: self.editor_panel.active and self.editor_panel.close_file(self.editor_panel.active),
            ),
            ("Ctrl+O", lambda: self.import_files([])),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda action=action: self._run_shortcut(action))

        self.explorer.open_wanted.connect(self.editor_panel.open)
        self.explorer.create_wanted.connect(self.create_file)
        self.explorer.rename_wanted.connect(self.rename_file)
        self.explorer.duplicate_wanted.connect(self.duplicate_file)
        self.explorer.export_wanted.connect(self.export_file)
        self.explorer.delete_wanted.connect(self.delete_file)
        self.explorer.run_wanted.connect(self.run_program)
        self.explorer.main_wanted.connect(self.set_main_program)
        self._storage.renamed.connect(self._renamed)
        self._storage.list_changed.connect(self._update)
        self.explorer.archive_wanted.connect(self.archive_files)
        self.explorer.import_wanted.connect(self.import_files)
        self.explorer.projects_wanted.connect(self._show_projects)
        self.projects.chosen.connect(self.open_project)
        self.projects.clone_wanted.connect(self.git.clone)
        self.git.cloned.connect(self.open_project)
        self.git.save_wanted.connect(self.editor_panel.save)
        self.git.changes_updated.connect(self.explorer.set_changes)

        self.settings_panel.install_wanted.connect(self.install_firmware)
        self.settings_panel.restore_wanted.connect(self.restore_firmware)
        self.settings_panel.about_wanted.connect(lambda: AboutDialog(self).popup())
        self.settings_panel.programs_wanted.connect(self.choose_program)
        self.settings_panel.desktop_wanted.connect(self._install_desktop)

        self.parameters_panel.send_wanted.connect(self.session.send_input)
        self.parameters_panel.values_changed.connect(self._keep_values)
        self.parameters_panel.save_wanted.connect(self.save_parameters)
        self._parameters_timer = QTimer(self, singleShot=True, interval=400)
        self._parameters_timer.timeout.connect(self._update_parameters)
        self.editor_panel.editor.textChanged.connect(self._parameters_timer.start)

        welcome = self.editor_panel.welcome
        welcome.create_wanted.connect(self.create_file)
        welcome.field_wanted.connect(
            lambda: self.field.isHidden() and self._toggle_view(self.field, self._side)
        )
        welcome.rules_wanted.connect(lambda: self._show_rules(self.field.rules_name))
        self.editor_panel.active_changed.connect(self._active_changed)
        self.editor_panel.failed.connect(self.show_failure)
        self.editor_panel.file_in_use.connect(
            lambda name: self.show_text(
                tr("explorer/alerts.fileInUse.message", fileName=name, appName=APP_NAME), "danger"
            )
        )
        self.editor_panel.changed_externally.connect(self._show_external_change)
        self.docs.update_failed.connect(lambda: self.show_text(tr("docs.wro.failed"), "warning", "rules"))
        self.editor_panel.docs_wanted.connect(self._show_docs)
        for panel in (self.graph, self.field, self.parameters_panel):
            panel.guide_wanted.connect(self._show_guide)
        self.settings_panel.guide_wanted.connect(lambda: self._show_guide(""))
        self.editor_panel.no_definition.connect(
            lambda name: self.show_text(tr("editor.noDefinition", name=name), key="definition")
        )
        self.editor_panel.cannot_rename.connect(
            lambda name: self.show_text(tr("editor.cannotRename", name=name), key="definition")
        )
        self.editor_panel.editor.check_wanted.connect(self.check_syntax)
        insight = self.editor_panel.insight
        insight.changed.connect(
            lambda: self.status_bar.set_problems(
                sum(p.kind != "unused" for p in self.editor_panel.editor.problems)
            )
        )
        self.status_bar.problems_wanted.connect(insight.next_problem)
        self.settings_panel.editor_changed.connect(insight.set_options)
        insight.set_options(self.settings_panel.check.isChecked(), self.settings_panel.hints.isChecked())
        for source in (self.editor_panel.editor, self.settings_panel):
            source.picture_wanted.connect(lambda: self.make_creation(PictureDialog))
            source.tune_wanted.connect(lambda: self.make_creation(TuneDialog))

        self.terminal.typed.connect(self._send_input)
        self.terminal.is_file = self._storage.exists
        self.terminal.line_wanted.connect(self.goto)
        self.session.output.connect(self.terminal.write)
        self.session.output.connect(lambda text: self.telemetry.write(text, time.monotonic()))
        self.session.changed.connect(self._follow_program)
        # look at the graph to see where the robot was
        self.graph.plot.hovered.connect(lambda: self.field.look_back(self.graph.plot.hovered_time))
        self.field.stop_wanted.connect(self.session.stop_program)
        self.field.camera_wanted.connect(self.map_camera)
        self.field.routes_wanted.connect(self._find_routes)
        self.field.route_wanted.connect(self.put_route)
        self.field.copy_wanted.connect(self.copy_route)
        self.field.failed.connect(self.show_failure)
        self.field.rules_wanted.connect(self._show_rules)
        self.graph.save_wanted.connect(self.save_telemetry)
        self.session.repl_started.connect(self._focus_terminal)
        self.session.changed.connect(self._update)
        self.session.changed.connect(self._run_when_connected)
        self.session.alert.connect(self.show_alert)
        self.installer.changed.connect(self._update)
        self.installer.failed.connect(self.show_error)
        self.installer.rules_wanted.connect(lambda: LinuxDialog(self).popup())
        theme.changed.connect(self._repaint)

        self._usb_timer = QTimer(self, interval=USB_POLL_INTERVAL)
        self._usb_timer.timeout.connect(self._look_for_usb)

    def start(self) -> None:
        """Does what takes a while, after the window is visible."""
        self.engine.start()
        self._did_open_project()
        self._usb_timer.start()

    def _repaint(self) -> None:
        for widget in self.findChildren(QWidget):
            widget.update()

    @property
    def _is_blocked(self) -> bool:
        return any(d.isVisible() for d in self.findChildren(Dialog))

    def _run_shortcut(self, action) -> None:
        if not self._is_blocked:
            action()

    def _active_changed(self, name: str | None) -> None:
        self.explorer.set_active(name)
        folder = self._storage.folder
        folders = [(folder / name).parent, folder] if name else [folder]
        self.engine.folders = [str(f) for f in dict.fromkeys(folders)]
        self._update()

    def _update(self) -> None:
        session = self.session
        idle = session.link == Link.DISCONNECTED and not self.installer.busy
        busy = session.link in (Link.CONNECTING, Link.DISCONNECTING)
        for b, transport, name, other in (
            (self.bluetooth_button, Transport.BLUETOOTH, "bluetooth", "usbConnected"),
            (self.usb_button, Transport.USB, "usb", "bluetoothConnected"),
        ):
            mine = session.transport == transport
            tooltip = "connect" if session.link == Link.DISCONNECTED else "disconnect" if mine else other
            b.set_state(
                icon_name=f"{name}-{'connected' if mine and session.link == Link.CONNECTED else 'disconnected'}",
                enabled=idle or mine and session.link == Link.CONNECTED,
                tooltip=tr(f"toolbar/buttons/{name}.tooltip.{tooltip}"),
                busy=mine and busy,
            )

        self.explorer.set_main(self.main_program)
        if hasattr(self, "_parameters_timer"):
            self._parameters_timer.start()
        program = self.main_program or self.editor_panel.active
        run = "toolbar/buttons/run.tooltip."
        self.run_button.set_state(
            enabled=(session.can_run or self._can_connect) and program is not None,
            tooltip=tr(run + "progress", percent=percent(session.progress))
            if session.progress
            else tr(run + ("connect" if self._can_connect else "action"), fileName=program, key="F5")
            if program
            else tr(run + "none", key="F5"),
            busy=session.runtime == Runtime.LOADING,
            progress=session.progress,
        )
        self.stop_button.set_state(
            enabled=session.runtime == Runtime.RUNNING,
            tooltip=tr("toolbar/buttons/stop.tooltip", key="F6"),
            busy=session.runtime == Runtime.STOPPING,
        )
        self.repl_button.set_state(
            enabled=session.can_start_repl,
            tooltip=tr("toolbar/buttons/repl.tooltip"),
            busy=session.runtime == Runtime.STARTING_REPL,
        )
        self._update_views()

    # hub

    def _toggle_bluetooth(self) -> None:
        if self.session.link == Link.CONNECTED:
            self.session.disconnect_hub()
        elif self.session.link == Link.DISCONNECTED:
            preferred = self._settings.value("bluetooth/lastHub", "")
            chooser = HubChooser(self, self.session, pb.PYBRICKS_SERVICE, preferred)
            hub = chooser.exec()
            if hub:
                self._settings.setValue("bluetooth/lastHub", hub.address)
                self.session.connect_bluetooth(hub)
            elif chooser.error:
                self._show_bluetooth_error(chooser.error)
            elif not chooser.saw_hubs:
                self.show_alert("no_hub", {})

    def _show_bluetooth_error(self, error: Exception) -> None:
        if isinstance(error, ble.BluetoothUnavailableError):
            self.show_alert("bluetooth_off" if error.powered_off else "no_bluetooth", {})
        else:
            self.show_error(error)

    def _turn_on_bluetooth(self) -> None:
        def done(future) -> None:
            if future.exception():
                self.session._ui(lambda: self.show_error(future.exception()))
            else:
                # the adapter needs a moment until it can scan
                self.session._ui(lambda: QTimer.singleShot(700, self._toggle_bluetooth))

        self._runner.submit(ble.turn_on_bluetooth()).add_done_callback(done)

    def _toggle_usb(self) -> None:
        if self.session.link == Link.CONNECTED:
            self.session.disconnect_hub()
            return
        hubs = usb.find_hubs()
        if len(hubs) > 1:
            hub = UsbChooser(self, hubs).exec()
        else:
            hub = hubs[0] if hubs else None
        if hub:
            self.session.connect_usb(hub)
        elif not hubs:
            self.show_alert("no_usb_hub", {})

    def _look_for_usb(self) -> None:
        """Connects by itself when a hub is plugged in."""
        hubs = set(usb.find_hubs())
        new = hubs - (self._known_usb or set())
        self._known_usb = hubs
        if (
            len(new) == 1
            and self.session.link == Link.DISCONNECTED
            and not self.installer.busy
            and not self._is_blocked
        ):
            self.session.connect_usb(new.pop(), quiet=True)

    @property
    def main_program(self) -> str | None:
        """What to run no matter which file is open, if the user chose something."""
        name = self._settings.value(f"project/main-{self._storage.key}", "")
        return name if self._storage.exists(name) else None

    def set_main_program(self, name: str) -> None:
        self._settings.setValue(f"project/main-{self._storage.key}", name)
        self._update()

    def _renamed(self, old: str, new: str) -> None:
        if self._settings.value(f"project/main-{self._storage.key}", "") == old:
            self.set_main_program(new)

    def run_program(self, name: str = "") -> None:
        name = name or self.main_program or self.editor_panel.active
        if name and self._can_connect:
            self._connect_and_run(name)
            return
        if not name or not self.session.can_run:
            return
        self.toaster.dismiss("mpy.error")
        self.editor_panel.save()
        files = self.editor_panel.contents()
        if name in files:
            self.field.program = name
            self.parameters_panel.commit()
            self.parameters_panel.show_program(files, name)
            changed = self.parameters_panel.changed
            if self._tweaks or changed:
                info = self.session.info
                can_listen = (
                    info.file_format == pb.FileFormat.MULTI_MPY6 and info.pnp_id.product != HubKind.MOVE
                )
                files = self.parameters_panel.prepare(files, name, can_listen)
                if changed and not self._tweaks:
                    self._show_changed_parameters([p.name for p in changed])
            self.session.run_program(name, files[name], files)
        else:
            self.show_failure("notifications.editor.failedToOpenFile", OSError(name))

    @property
    def _can_connect(self) -> bool:
        return self.session.link == Link.DISCONNECTED and not self.installer.busy

    def _connect_and_run(self, name: str) -> None:
        """Hubs turn off all the time, so this saves a few clicks."""
        if usb.find_hubs():
            self._toggle_usb()
        else:
            self._toggle_bluetooth()
        # not if the user changed their mind
        if self.session.link == Link.CONNECTING:
            self._run_next = name

    def _run_when_connected(self) -> None:
        if not self._run_next or self.session.link == Link.CONNECTING:
            return
        # a hub that just connected tells a bit later what it is doing
        if self.session.link == Link.CONNECTED and self.session.runtime == Runtime.UNKNOWN:
            return
        name, self._run_next = self._run_next, ""
        if self.session.can_run and self._storage.exists(name):
            QTimer.singleShot(0, lambda: self.session.can_run and self.run_program(name))

    @property
    def _tweaks(self) -> bool:
        """If the panel is open."""
        return not self._sidebar.isHidden() and self._sidebar.currentWidget() is self.parameters_panel

    @property
    def _values_key(self) -> str:
        return f"parameters/{self._storage.key}"

    def _load_values(self) -> None:
        """Changes that were not saved in the program yet are kept for each project."""
        values = {}
        for entry in read_json(self._settings, self._values_key, []):
            match entry:
                case [str(file), str(name), bool() | int() | float() as value]:
                    values[file, name] = value
        self.parameters_panel.set_values(values)

    def _keep_values(self) -> None:
        saved = [[file, name, value] for (file, name), value in self.parameters_panel.values.items()]
        self._settings.setValue(self._values_key, json.dumps(saved))

    def _update_parameters(self) -> None:
        if self._tweaks and self.session.runtime not in (Runtime.LOADING, Runtime.RUNNING, Runtime.STOPPING):
            program = self.main_program or self.editor_panel.active
            self.parameters_panel.show_program(self.editor_panel.contents(), program)

    def save_parameters(self) -> None:
        """Writes the values from the panel to the files."""
        files = self.editor_panel.contents()
        values = dict(self.parameters_panel.values)
        program = self.parameters_panel.program
        try:
            for name, text in set_values(files, program, values).items():
                if self.editor_panel.is_open(name):
                    self.editor_panel.replace_text(name, text)
                else:
                    self._storage.write(name, text)
        except OSError as e:
            self.show_error(e)
        self.parameters_panel.show_program(self.editor_panel.contents(), program)
        self._keep_values()

    def _show_changed_parameters(self, names: list[str]) -> None:
        """The panel is closed, so it would not be clear that the file says something else."""
        toast = Toast(self.toaster, "primary", "sliders")
        toast.add_text(tr("parameters.running", names=", ".join(names)))
        toast.add_buttons(
            ("", tr("parameters.save"), self.save_parameters, True),
            ("", tr("parameters.undo"), self.parameters_panel.undo, True),
        )
        self.toaster.show_toast(toast, "parameters", 8000)

    def _send_input(self, text: str) -> None:
        if not self.session.send_input(text):
            self.terminal.ring()

    def _follow_program(self) -> None:
        """Starts over for each program, also if the button on the hub started it."""
        runtime = self.session.runtime
        if runtime == self._last_runtime:
            return
        self._last_runtime = runtime
        if runtime == Runtime.LOADING:
            self._is_new_run = True
            self._can_follow = not self._is_test
            self._is_test = False
            self.telemetry.clear()
        elif runtime == Runtime.RUNNING:
            # output can be faster than the news that the program is running
            if not self._is_new_run:
                self.telemetry.clear()
                self.field.program = ""
            self._is_new_run = False
            # not if it was already running before, and not for the REPL
            if self._can_follow:
                self._can_follow = False
                self.field.program_started()
        elif runtime == Runtime.IDLE:
            self._is_new_run = False
            self._can_follow = True
            self.field.program_ended()
            self.parameters_panel.program_ended()
        elif runtime != Runtime.UNKNOWN:
            self._can_follow = False

    def save_telemetry(self) -> None:
        name = f"{self._storage.folder.name}-{datetime.now():%Y-%m-%d_%H-%M-%S}.csv"
        if path := self._ask_where_to_save(name, "CSV Files (*.csv)"):
            try:
                self.telemetry.save(path)
            except OSError as e:
                self.show_failure("graph.failedToSave", e)

    def _focus_terminal(self) -> None:
        if self.terminal.isHidden():
            self._toggle_view(self.terminal, self._middle)
        self.terminal.setFocus()

    def _show_docs(self, page: str) -> None:
        self.docs.open(page)
        if self.docs.isHidden():
            self._toggle_view(self.docs, self._outer)

    def _show_guide(self, section: str) -> None:
        self.docs.open_guide(section)
        if self.docs.isHidden():
            self._toggle_view(self.docs, self._outer)

    def _show_rules(self, name: str) -> None:
        self.docs.open_rules(name)
        if self.docs.isHidden():
            self._toggle_view(self.docs, self._outer)

    def goto(self, name: str, line: int) -> None:
        if self.editor_panel.open(name):
            self.editor_panel.editor.goto_line(line)

    def check_syntax(self) -> None:
        if not self.editor_panel.active or self.editor_panel.insight.next_problem():
            return
        try:
            compile_mpy(self.editor_panel.active, self.editor_panel.text)
            self.toaster.dismiss("mpy.error")
        except CompileError as e:
            self.show_alert("compile_error", {"error": e})

    def make_creation(self, kind: type[CreationDialog]) -> None:
        """Draws a picture or makes a tune, and puts it in the open program."""
        name, source = self.editor_panel.active, self.editor_panel.text
        is_picture = kind is PictureDialog
        existing, used = {}, frozenset()
        if name:
            try:
                found = find_creations(source)
                used = frozenset(used_names(source))
            except CODE_ERRORS:
                self.show_text(tr("creation.failed"), "danger", "creation")
                return
            existing = {n: f for n, f in found.items() if isinstance(f.creation, Picture) == is_picture}
        dialog = kind(self, self._settings, existing, bool(name), used)
        line = self.editor_panel.editor.textCursor().blockNumber() + 1
        for old, place in existing.items():
            if place.first_line <= line <= place.last_line:
                dialog.open_existing(old)

        product = lambda: self.session.info.pnp_id.product  # noqa: E731

        def update() -> None:
            can_do = product() == HubKind.PRIME or product() == HubKind.EV3 and not is_picture
            dialog.set_can_test(self.session.can_run and can_do)

        def test(creation: object) -> None:
            self._is_test = self.session.can_run
            hub = "EV3Brick" if product() == HubKind.EV3 else "PrimeHub"
            self.session.run_program("test.py", write_test(creation, hub), {})

        dialog.test_wanted.connect(test)
        self.session.changed.connect(update)
        update()
        try:
            result = dialog.exec()
        finally:
            self.session.changed.disconnect(update)
        if not result:
            return
        new, creation = result
        call = write_call(new, creation)
        if not name or name != self.editor_panel.active:
            # nothing is open, or it was deleted meanwhile, so there is only the clipboard
            QApplication.clipboard().setText(f"{write_code(new, creation)}\n")
            self.show_text(tr("creation.copied"), key="creation")
            return
        text, line = put_in_program(source, new, creation)
        self.editor_panel.replace_text(name, text)
        self.editor_panel.editor.goto_line(line)
        self._show_added(new, name, call, "picture" if is_picture else "music")

    def choose_program(self) -> None:
        """Runs one of the programs to test a robot, or copies it to the project."""
        result = ProgramsDialog(self, self.session).exec()
        if not result:
            return
        name, should_run = result
        code = (RESOURCES / "programs" / f"{name}.py").read_text("utf-8")
        if should_run:
            self._is_test = self.session.can_run
            self.session.run_program(f"{name}.py", code, {})
            # it shows its results there, and takes keys
            self._focus_terminal()
            return
        file, number = f"{name}_test.py", 2
        while self._storage.exists(file):
            file = f"{name}_test_{number}.py"
            number += 1
        try:
            self._storage.write(file, code)
        except OSError as e:
            self.show_failure("notifications.explorer.failedToCreate", e)
            return
        self.editor_panel.open(file)

    def _written_routes(self) -> dict[str, Written]:
        field = self.field.map
        return find_routes(self.editor_panel.text, field.frame, field.start_heading)

    def _find_routes(self) -> None:
        self.field.route_panel.set_routes({n: w.route for n, w in self._written_routes().items()})

    def put_route(self, name: str, steps: list[str]) -> None:
        """Writes the pseudo code of a route as comments, above the line with the cursor."""
        file = self.editor_panel.active
        if not file:
            self.copy_route(steps)
            return
        editor = self.editor_panel.editor
        old = self._written_routes().get(name)
        text, line = put_route(self.editor_panel.text, name, steps, old, editor.textCursor().blockNumber())
        self.editor_panel.replace_text(file, text)
        editor.goto_line(line + 1)

    def copy_route(self, steps: list[str]) -> None:
        QApplication.clipboard().setText("\n".join(steps) + "\n")
        self.show_text(tr("route.copied"), key="creation")

    def _show_added(self, name: str, file: str, call: str, icon_name: str) -> None:
        toast = Toast(self.toaster, "primary", icon_name)
        code = f"<br><code>{escape(call)}</code>"
        text = tr("creation.added", name=escape(name), fileName=escape(file), code=code)
        toast.add_text(text, rich=True)
        copy = lambda: QApplication.clipboard().setText(call)  # noqa: E731
        toast.add_buttons(("duplicate", tr("creation.copyCall"), copy, True))
        self.toaster.show_toast(toast, "creation", 15000)

    def map_camera(self) -> None:
        """Finds out which place on the field each pixel of a camera shows."""
        path = self.field.camera_path
        picture_path = path.with_suffix(".png")
        try:
            camera = load_camera(path)
        except (OSError, ValueError) as e:
            self.show_failure("camera.failed", e)
            camera = None
        name = self.editor_panel.active
        result = CameraDialog(
            self,
            self._settings,
            self.field.map,
            camera,
            QImage(str(picture_path)) if camera else QImage(),
            lambda: self.camera.picture,
            has_program=bool(name),
        ).exec()
        if not result:
            return
        camera, picture, wants_code = result
        try:
            save_camera(path, camera)
            if not picture.save(str(picture_path)):
                raise OSError(picture_path.name)
        except OSError as e:
            self.show_failure("camera.failed", e)
            return
        self.field.show_camera(True)
        if self.field.isHidden():
            self._toggle_view(self.field, self._side)
        if wants_code:
            code = write_camera_code(camera, self.field.map.origin, self.field.map.unit)
            try:
                source = self.editor_panel.text
                if name != self.editor_panel.active:
                    # it was deleted meanwhile
                    QApplication.clipboard().setText(f"{code}\n")
                    self.show_text(tr("creation.copied"), key="creation")
                    return
                if CODE_MARK not in source and used_names(source) & set(CODE_NAMES):
                    QApplication.clipboard().setText(f"{code}\n")
                    self.show_text(tr("camera.usedNames", names=", ".join(CODE_NAMES)), "warning", "creation")
                    return
                text, line = put_code(source, CODE_NAMES, code)
            except CODE_ERRORS:
                self.show_text(tr("creation.failed"), "danger", "creation")
                return
            self.editor_panel.replace_text(name, text)
            self.editor_panel.editor.goto_line(line)

    # firmware

    def install_firmware(self) -> None:
        job = FirmwareDialog(self, self._settings, busy=self.installer.busy).exec()
        if not isinstance(job, InstallJob):
            return
        if job.hub.has_usb:
            self.installer.install(job)
            return
        if self.session.link == Link.CONNECTED:
            self.session.disconnect_hub()
        chooser = HubChooser(self, self.session, flash_ble.BOOTLOADER_SERVICE)
        bootloader = chooser.exec()
        if bootloader:
            self.installer.install(job, bootloader)
        elif chooser.error:
            self._show_bluetooth_error(chooser.error)

    def restore_firmware(self) -> None:
        if not (VENDOR / "official" / "prime.bin").exists():
            self.show_text(tr("settings.firmware.notIncluded"), key="restore")
            return
        job = FirmwareDialog(self, self._settings, restore=True, busy=self.installer.busy).exec()
        if isinstance(job, RestoreJob):
            self.installer.restore(job)

    # projects

    def _show_projects(self) -> None:
        b = self.explorer.project_button
        self.projects.make(self._storage.folder).exec(b.mapToGlobal(b.rect().bottomLeft()))

    def open_project(self, folder: Path) -> None:
        if folder.resolve() == self._storage.folder or not self.editor_panel.close_project():
            return
        try:
            self._storage.open_folder(folder)
        except OSError as e:
            self.show_failure("projects.failed", e)
        self._did_open_project()

    def _did_open_project(self) -> None:
        remember_project(self._settings, self._storage.folder)
        self.setWindowTitle(f"{self._storage.folder.name} – {APP_NAME}")
        self.editor_panel.restore()
        self.field.load()
        self._load_values()
        self.git.refresh()

    # files

    def _ask_name(self, name: str, title: str, action: str) -> str | None:
        """Asks for a new name in the same folder."""
        folder, _, base = name.rpartition("/")
        prefix = f"{folder}/" if folder else ""
        siblings = [
            n.removeprefix(prefix)
            for n in self._storage.names()
            if n.startswith(prefix) and "/" not in n.removeprefix(prefix)
        ]
        new = NameDialog(self, title, base, siblings, action).exec()
        return prefix + new if new else None

    def create_file(self) -> None:
        result = NewFileDialog(self, self._settings, self._storage.names()).exec()
        if not result:
            return
        name, hub = result
        try:
            self._storage.write(name, make_template(hub.value) if hub else "")
        except OSError as e:
            self.show_failure("notifications.explorer.failedToCreate", e)
            return
        self.editor_panel.open(name)
        # the settings are there at first, to install the firmware
        if self._sidebar.isVisible():
            self.show_sidebar("explorer")

    def rename_file(self, name: str) -> None:
        title = tr("explorer/renameFileDialog.title", fileName=name)
        action = tr("explorer/renameFileDialog.action.rename")
        new = self._ask_name(name, title, action)
        if new:
            self.editor_panel.save()
            try:
                self._storage.rename(name, new)
            except OSError as e:
                self.show_error(e)

    def duplicate_file(self, name: str) -> None:
        title = tr("explorer/duplicateFileDialog.title", fileName=name)
        action = tr("explorer/duplicateFileDialog.action.accept")
        new = self._ask_name(name, title, action)
        if new:
            self.editor_panel.save()
            try:
                self._storage.copy(name, new)
            except (OSError, UnicodeDecodeError) as e:
                self.show_failure("notifications.explorer.failedToDuplicate", e)
                return
            self.editor_panel.open(new)

    def delete_file(self, name: str) -> None:
        if not DeleteDialog(self, name).exec():
            return
        self.editor_panel.close_file(name, save=False)
        try:
            self._storage.delete(name)
        except OSError as e:
            self.show_failure("notifications.explorer.failedToDelete", e)

    def _ask_where_to_save(self, name: str, file_type: str) -> Path | None:
        folder = self._settings.value("files/exportFolder", str(Path.home()))
        path, _ = QFileDialog.getSaveFileName(self, "", str(Path(folder) / name), file_type)
        if not path:
            return None
        self._settings.setValue("files/exportFolder", str(Path(path).parent))
        return Path(path)

    def export_file(self, name: str) -> None:
        self.editor_panel.save()
        if path := self._ask_where_to_save(Path(name).name, "Python Files (*.py)"):
            try:
                path.write_bytes(self._storage.path(name).read_bytes())
            except OSError as e:
                self.show_failure("notifications.explorer.failedToExport", e)

    def archive_files(self) -> None:
        if not self._storage.names():
            text = tr("explorer/alerts.noFilesToBackup.message", icon="+")
            self.show_text(text)
            return
        self.editor_panel.save()
        name = f"{self._storage.folder.name}-{datetime.now():%Y-%m-%d_%H-%M-%S}.zip"
        if path := self._ask_where_to_save(name, "Zip Files (*.zip)"):
            try:
                with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as file:
                    for name in self._storage.names():
                        file.write(self._storage.path(name), name)
            except OSError as e:
                self.show_failure("notifications.explorer.failedToArchive", e)

    def import_files(self, paths: list[str]) -> None:
        if not paths:
            folder = self._settings.value("files/importFolder", str(Path.home()))
            file_types = "Python and ZIP Files (*.py *.zip);;Python Files (*.py);;ZIP Files (*.zip)"
            paths, _ = QFileDialog.getOpenFileNames(self, "", folder, file_types)
            if not paths:
                return
            self._settings.setValue("files/importFolder", str(Path(paths[0]).parent))
        remembered: list[ReplaceAction] = []
        for path in map(Path, paths):
            try:
                if path.suffix.lower() == ".zip":
                    self._import_zip(path.read_bytes(), remembered)
                else:
                    self._import_file(path.name, path.read_bytes(), remembered)
            except (OSError, ValueError, zipfile.BadZipFile) as e:
                self.show_failure("notifications.explorer.failedToImportFiles", e)

    def _import_zip(self, data: bytes, remembered: list[ReplaceAction]) -> None:
        with zipfile.ZipFile(io.BytesIO(data)) as file:
            entries = [i for i in file.infolist() if i.filename.endswith(EXTENSION) and not i.is_dir()]
            if not entries:
                text = tr("explorer/alerts.noPyFiles.message", py=".py", zip=".zip")
                self.show_text(text)
            for entry in entries:
                if entry.file_size > 10_000_000:
                    raise ValueError(f"{entry.filename} is too big")
                # folders are not supported
                self._import_file(Path(entry.filename).name, file.read(entry), remembered)

    def _import_file(self, name: str, data: bytes, remembered: list[ReplaceAction]) -> None:
        text = data.decode("utf-8-sig")
        name = Path(name).stem + EXTENSION
        result = validate_file_name(Path(name).stem, self._storage.names())
        replace = False
        if result == FileNameValidation.ALREADY_EXISTS:
            if remembered:
                action = remembered[0]
            else:
                answer = ReplaceDialog(self, name).exec()
                if not answer:
                    return
                action, remember = answer
                if remember:
                    remembered.append(action)
            if action == ReplaceAction.SKIP:
                return
            replace = action == ReplaceAction.REPLACE

        if result != FileNameValidation.OK and not replace:
            new = NameDialog(
                self,
                tr("explorer/renameImportDialog.title"),
                name,
                self._storage.names(),
                tr("explorer/renameImportDialog.action.rename"),
                message=tr("explorer/renameImportDialog.message", fileName=name),
                skip=tr("explorer/renameImportDialog.action.skip"),
            ).exec()
            if not new:
                return
            name = new

        if self.editor_panel.is_open(name):
            # keep the undo history
            self.editor_panel.replace_text(name, text)
        else:
            self._storage.write(name, text)

    def _install_desktop(self) -> None:
        try:
            desktop.install()
        except OSError as e:
            self.show_error(e)
            return
        self.settings_panel.hide_desktop_button()
        self.show_text(tr("settings.app.installed", appName=APP_NAME))

    # messages

    def show_text(self, text: str, intent: str = "primary", key: str = "", rich: bool = False) -> None:
        toast = Toast(self.toaster, intent)
        toast.add_text(text, rich=rich)
        self.toaster.show_toast(toast, key)

    def show_failure(self, key: str, error: Exception) -> None:
        logger.error("%s", tr(key), exc_info=error)
        self.show_text(f"{tr(key)}\n{error}", "danger")

    def show_error(self, error: Exception) -> None:
        logger.error("unexpected error", exc_info=error)
        details = "".join(traceback.format_exception(error))
        toast = Toast(self.toaster, "danger")
        toast.add_text(
            tr("alerts.message", copyErrorMessage=tr("alerts.copyErrorMessage")),
            (str(error) or type(error).__name__)[:500],
        )
        copy = lambda: QApplication.clipboard().setText(f"```\n{details}```")  # noqa: E731
        toast.add_buttons(("duplicate", tr("alerts.copyErrorMessage"), copy, False))
        self.toaster.show_toast(toast, "unexpected_error", 0)

    def _show_external_change(self, name: str) -> None:
        toast = Toast(self.toaster, "warning")
        toast.add_text(tr("editor.externalChange.message", fileName=name))
        toast.add_buttons(
            ("refresh", tr("editor.externalChange.reload"), lambda: self.editor_panel.reload(name), True),
            ("document", tr("editor.externalChange.keep"), self.editor_panel.save, True),
        )
        self.toaster.show_toast(toast, f"changed.{name}", 0)

    def show_alert(self, name: str, values: dict) -> None:
        """Shows one of the messages that the session can send."""
        if name == "unexpected_error":
            self.show_error(values["error"])
            return

        ble_ = "ble/alerts."
        usb_ = "usb/alerts."
        connection_help = (
            "help",
            tr(ble_ + "noHub.troubleshootButton"),
            lambda: open_url(URL_BLUETOOTH_HELP),
            False,
        )

        def install(key: str) -> tuple:
            return ("download", tr(key), self.install_firmware, True)

        rules = ("help", tr("linuxUdevRulesDialog.setupButton"), lambda: LinuxDialog(self).popup(), True)
        intent, timeout, texts, buttons = "danger", 0, [], []
        match name:
            case "no_bluetooth":
                texts = [tr(ble_ + f"bluetoothNotAvailable.{k}") for k in ("message", "suggestion")]
            case "bluetooth_off":
                texts = [tr(ble_ + "bluetoothOff.message")]
                if sys.platform == "linux":
                    buttons = [("", tr(ble_ + "bluetoothOff.button"), self._turn_on_bluetooth, True)]
            case "no_hub":
                intent, timeout = "primary", 15000
                texts = [tr(ble_ + "noHub.message"), tr(ble_ + "noHub.suggestion")]
                buttons = [install(ble_ + "noHub.flashFirmwareButton"), connection_help]
            case "connect_failed":
                texts = [tr(ble_ + "connectFailed.message"), tr(ble_ + "connectFailed.suggestion")]
                buttons = [
                    ("refresh", tr(ble_ + "connectionLost.button"), self.session.reconnect_bluetooth, True)
                ]
                buttons.append(connection_help)
            case "connection_lost":
                intent = "warning"
                texts = [tr(ble_ + "connectionLost.message", hubName=values["hub"])]
                buttons = [
                    ("refresh", tr(ble_ + "connectionLost.button"), self.session.reconnect_bluetooth, True)
                ]
            case "missing_service":
                texts = [
                    tr(ble_ + "missingService.message", serviceName=values["service"]),
                    tr(ble_ + "missingService.suggestion1"),
                    tr(ble_ + "missingService.suggestion2", hubName=values["hub"]),
                ]
            case "disconnected":
                texts, timeout = [tr(ble_ + "disconnected.message")], 5000
            case "old_firmware":
                intent = "primary"
                texts = [tr(ble_ + "oldFirmware.message")]
                buttons = [install(ble_ + "oldFirmware.flashFirmware.label")]
            case "new_profile":
                intent, timeout = "warning", 15000
                versions = {
                    "hubVersion": f"v{values['version']}",
                    "app": APP_NAME,
                    "appVersion": f"v{'.'.join(map(str, pb.SUPPORTED_PROFILE))}",
                }
                texts = [
                    tr(ble_ + "newPybricksProfile.message", app=APP_NAME),
                    tr(ble_ + "newPybricksProfile.versions", **versions),
                    tr(ble_ + "newPybricksProfile.suggestion", app=APP_NAME),
                ]
            case "program_size":
                sizes = {k: f"{v:,}" for k, v in values.items()}
                texts = [
                    tr("hub/alerts.userProgramSize.message", **sizes),
                    tr("hub/alerts.userProgramSize.suggestion"),
                ]
            case "compile_error":
                self._show_compile_error(values["error"])
                return
            case "no_usb_hub":
                intent, texts, timeout = "primary", [tr(usb_ + "noHub.message")], 15000
                buttons = [install(ble_ + "noHub.flashFirmwareButton")]
                if needs_usb_rules():
                    buttons.append(rules)
            case "usb_access_denied":
                texts, buttons = [tr(usb_ + "accessDenied.message")], [rules]
            case "usb_in_use":
                texts = [tr(usb_ + "alreadyInUse.message")]
            case "usb_not_pybricks":
                intent, texts = "primary", [tr(usb_ + "notPybricks.message")]
                buttons = [install(usb_ + "notPybricks.button")]

        # these no longer matter as soon as there is a new attempt
        key = (
            "connection" if name in ("connect_failed", "connection_lost", "no_hub", "disconnected") else name
        )
        toast = Toast(self.toaster, intent)
        toast.add_text(*texts)
        if buttons:
            toast.add_buttons(*buttons)
        self.toaster.show_toast(toast, key, timeout)

    def _show_compile_error(self, error: CompileError) -> None:
        toast = Toast(self.toaster, "danger")
        toast.add_text(tr("mpy/alerts.compilerError.message"))
        toast.add_code(str(error))
        if error.location and self._storage.exists(error.location[0]):
            name, line = error.location

            toast.add_buttons(
                ("code", tr("mpy/alerts.compilerError.gotoErrorButton"), lambda: self.goto(name, line), True)
            )
        self.toaster.show_toast(toast, "mpy.error", 0)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        # something may have happened in a terminal
        if event.type() == event.Type.ActivationChange and self.isActiveWindow() and hasattr(self, "git"):
            self.git.refresh()

    def closeEvent(self, event) -> None:
        self._settings.setValue("window/geometry", self.saveGeometry())
        self._usb_timer.stop()
        for dialog in self.findChildren(Dialog):
            dialog.close_now()
        self.camera.hide()
        self.editor_panel.shutdown()
        self.engine.stop()
        self.hide()
        self.session.shutdown()
        event.accept()


def app_icon() -> QIcon:
    result = QIcon()
    for size in (16, 32, 64, 128, 256):
        result.addPixmap(app_pixmap(size))
    return result
