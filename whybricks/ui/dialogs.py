"""Dialogs, except for those about firmware."""

import importlib.metadata
import shutil
import subprocess
import sys
from collections.abc import Callable
from enum import Enum, auto
from html import escape
from pathlib import Path

from PySide6.QtCore import QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStyledItemDelegate,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from whybricks import __version__
from whybricks.constants import APP_NAME, FIRMWARE_VERSION, LEGO, RESOURCES, URL_WEBSITE, VENDOR
from whybricks.hub import ble
from whybricks.hub.firmware import Hub
from whybricks.hub.protocol import HubKind
from whybricks.hub.session import HubSession
from whybricks.hub.usb import UsbHub
from whybricks.i18n import tr
from whybricks.settings import read_bool
from whybricks.ui.paint import paints
from whybricks.ui.theme import app_pixmap, icon_pixmap, paint_icon, theme
from whybricks.ui.widgets import (
    Dialog,
    FileNameField,
    HubPicker,
    IconButton,
    Spinner,
    Switch,
    bold,
    button,
    label,
    open_url,
)


class NewFileDialog(Dialog):
    """Returns the file name and the hub to use a template for."""

    def __init__(self, window: QWidget, settings: QSettings, existing: list[str]):
        super().__init__(window, tr("explorer/newFileWizard.title"), "plus", 600)
        self._settings = settings
        self._name = FileNameField(existing)
        self._name.changed.connect(self._update)
        self._name.input.returnPressed.connect(self._create)
        self.body.addWidget(self._name)
        self.body.addSpacing(8)

        self.body.addWidget(label(tr("explorer/newFileWizard.template.label"), "heading"))
        self._use_template = Switch(tr("explorer/newFileWizard.useTemplate.label"))
        self._use_template.setChecked(read_bool(settings, "newFileWizard/useTemplate", True))
        self._use_template.toggled.connect(self._update)
        self.body.addWidget(self._use_template)
        self._description = label("", "muted")
        self.body.addWidget(self._description)
        self.body.addSpacing(8)
        self._picker = HubPicker(settings)
        self.body.addWidget(self._picker)

        self._accept = button(tr("explorer/newFileWizard.action.create"), self._create, "primary")
        self.add_buttons(self._accept)
        self._update()

    def _update(self) -> None:
        checked = self._use_template.isChecked()
        self._settings.setValue("newFileWizard/useTemplate", checked)
        state = "checked" if checked else "unchecked"
        self._description.setText(tr(f"explorer/newFileWizard.useTemplate.description.{state}"))
        self._picker.setEnabled(checked)
        self._accept.setEnabled(self._name.is_valid)

    def _create(self) -> None:
        if self._name.is_valid:
            hub = self._picker.hub if self._use_template.isChecked() else None
            self.accept((self._name.file_name, hub))


class NameDialog(Dialog):
    """Asks for the name of a file. Returns the new name."""

    def __init__(
        self, window: QWidget, title: str, name: str, existing: list[str], action: str,
        message: str = "", skip: str = "",
    ):  # fmt: skip
        super().__init__(window, title)
        if message:
            self.body.addWidget(label(message))
        self._name = FileNameField(existing, name.rsplit(".", 1)[0])
        self._name.changed.connect(lambda: self._accept.setEnabled(self._name.is_valid))
        self._name.input.returnPressed.connect(self._finish)
        self.body.addWidget(self._name)
        self._accept = button(action, self._finish, "primary")
        self._accept.setEnabled(self._name.is_valid)
        self.add_buttons(*([button(skip, self.reject)] if skip else []), self._accept)

    def focus_first(self) -> None:
        self._name.input.setFocus()
        self._name.input.selectAll()

    def _finish(self) -> None:
        if self._name.is_valid:
            self.accept(self._name.file_name)


class TextDialog(Dialog):
    """Asks for a line of text. The check returns what is wrong with it, if anything."""

    def __init__(
        self, window: QWidget, title: str, name: str, action: str, check: Callable[[str], str],
        help_text: str = "", placeholder: str = "",
    ):  # fmt: skip
        super().__init__(window, title)
        self._check = check
        self._help_text = help_text
        self.body.addWidget(label(name, "heading"))
        self._help = label(help_text, "help")
        self.body.addWidget(self._help)
        self.input = QLineEdit()
        self.input.setAccessibleName(name)
        self.input.setPlaceholderText(placeholder)
        self.input.textChanged.connect(self._validate)
        self.input.returnPressed.connect(self._finish)
        self.body.addWidget(self.input)
        self._accept = button(action, self._finish, "primary")
        self.add_buttons(self._accept)
        self._validate("")

    def _validate(self, text: str) -> None:
        problem = self._check(text.strip())
        self._accept.setEnabled(not problem)
        # don't complain before anything was typed
        self._help.setText(problem if problem and text else self._help_text)
        self._help.setVisible(bool(self._help.text()))
        self.refresh()

    def _finish(self) -> None:
        text = self.input.text().strip()
        if not self._check(text):
            self.accept(text)


PROGRAMS = ("ports", "motor", "wheels", "color", "radio", "hub")


class ProgramsDialog(Dialog):
    """Programs to test a robot with. Returns the name of one, and if it should run or be copied."""

    def __init__(self, window: QWidget, session: HubSession):
        super().__init__(window, tr("programs.title"), "build", 520)
        self._session = session
        self._list = QListWidget()
        self._list.setAccessibleName(tr("programs.title"))
        self._list.setWordWrap(True)
        self._list.setFixedHeight(28 * len(PROGRAMS) + 4)
        for name in PROGRAMS:
            QListWidgetItem(tr(f"programs.{name}"), self._list).setData(Qt.ItemDataRole.UserRole, name)
        self._list.currentRowChanged.connect(self._update)
        self._list.itemDoubleClicked.connect(lambda _: self._run.isEnabled() and self._finish(True))
        self.body.addWidget(self._list)
        self._help = label("", "help")
        self._help.setMinimumHeight(48)
        self._help.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.body.addWidget(self._help)
        self._copy = button(tr("programs.copy"), lambda: self._finish(False))
        self._run = button(tr("programs.run"), lambda: self._finish(True), "primary")
        self.add_buttons(self._copy, self._run)
        session.changed.connect(self._update)
        self.finished.connect(lambda _: session.changed.disconnect(self._update))
        self._list.setCurrentRow(0)

    def _update(self) -> None:
        name = self._list.currentItem().data(Qt.ItemDataRole.UserRole)
        self._help.setText(tr(f"programs.{name}.help"))
        self._run.setEnabled(self._session.can_run)
        self._run.setToolTip(tr("creation.testHelp" if self._session.can_run else "programs.noHub"))

    def _finish(self, should_run: bool) -> None:
        self.accept((self._list.currentItem().data(Qt.ItemDataRole.UserRole), should_run))


class DeleteDialog(Dialog):
    def __init__(self, window: QWidget, name: str):
        super().__init__(window, width=400)
        row = QHBoxLayout()
        row.setSpacing(20)
        picture = QLabel()
        picture.setPixmap(icon_pixmap("trash", "#ac2f33", 32))
        row.addWidget(picture, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(label(tr("explorer/deleteFileAlert.message", fileName=name)), 1)
        self.body.setContentsMargins(20, 20, 20, 20)
        self.body.addLayout(row)
        self._delete = button(tr("explorer/deleteFileAlert.action.accept"), self.accept, "danger")
        self.add_buttons(button(tr("explorer/deleteFileAlert.action.cancel"), self.reject), self._delete)

    def focus_first(self) -> None:
        self._delete.setFocus()


class ReplaceAction(Enum):
    SKIP = auto()
    REPLACE = auto()
    RENAME = auto()


class ReplaceDialog(Dialog):
    """Returns the action and whether to use it for all other files too."""

    def __init__(self, window: QWidget, name: str):
        super().__init__(window, tr("explorer/replaceImportDialog.title"))
        self.body.addWidget(label(tr("explorer/replaceImportDialog.message", fileName=name)))
        self._remember = QCheckBox(tr("explorer/replaceImportDialog.option.remember"))
        self.body.addWidget(self._remember)

        def choose(action: ReplaceAction) -> Callable[[], None]:
            return lambda: self.accept((action, self._remember.isChecked()))

        self.add_buttons(
            button(tr("explorer/replaceImportDialog.action.skip"), choose(ReplaceAction.SKIP)),
            button(
                tr("explorer/replaceImportDialog.action.replace"), choose(ReplaceAction.REPLACE), "danger"
            ),
            button(tr("explorer/replaceImportDialog.action.rename"), choose(ReplaceAction.RENAME), "primary"),
        )


# choosing a hub


def hub_image(kind: int, variant: int = 0) -> Path | None:
    hub = {
        HubKind.MOVE: Hub.MOVE,
        HubKind.CITY: Hub.CITY,
        HubKind.TECHNIC: Hub.TECHNIC,
        HubKind.PRIME: Hub.INVENTOR if variant == 1 else Hub.PRIME,
        HubKind.ESSENTIAL: Hub.ESSENTIAL,
        HubKind.EV3: Hub.EV3,
    }.get(kind)
    return hub.image if hub else None


class _HubDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:
        return QSize(100, 64)

    @paints
    def paint(self, painter: QPainter, option, index) -> None:
        name, description, image, bars = index.data(Qt.ItemDataRole.UserRole)
        c = theme.colors
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        selected = index.row() == self.parent().currentRow()
        if selected:
            painter.fillRect(option.rect, QColor(c.active))
        rect = option.rect
        if image:
            ratio = QApplication.instance().devicePixelRatio()
            pixmap = QPixmap(str(image)).scaled(
                QSize(48, 48) * ratio,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            pixmap.setDevicePixelRatio(ratio)
            painter.drawPixmap(rect.left() + 8, rect.top() + 8, pixmap)
        else:
            area = QRectF(rect.left() + 16, rect.top() + 16, 32, 32)
            paint_icon(painter, "logo", area, c.on_active if selected else c.icon)
        text = rect.adjusted(68, 10, -50, -10)
        painter.setPen(QColor(c.on_active if selected else c.text))
        painter.drawText(
            text, Qt.AlignmentFlag.AlignTop if description else Qt.AlignmentFlag.AlignVCenter, name
        )
        painter.setPen(QColor(c.on_active if selected else c.muted))
        painter.drawText(text, Qt.AlignmentFlag.AlignBottom, description)
        if bars is not None:
            for i in range(4):
                height = 5 + 4 * i
                color = QColor(c.on_active if selected else c.icon)
                color.setAlphaF(1 if i < bars else 0.25)
                painter.fillRect(
                    QRectF(rect.right() - 36 + i * 6, rect.center().y() + 9 - height, 4, height), color
                )


class HubChooser(Dialog):
    """Lists nearby hubs. Returns the one to connect to."""

    _found = Signal(list)
    _failed = Signal(object)

    def __init__(self, window: QWidget, session: HubSession, service: str, preferred: str = ""):
        super().__init__(window, tr("ble/bluetoothTypeDialog.title"), width=460)
        self._session = session
        self._service = service
        self._preferred = preferred
        self._hubs: list[ble.FoundHub] = []
        self._touched = False
        self.error: Exception | None = None

        self._list = QListWidget()
        self._list.setItemDelegate(_HubDelegate(self._list))
        self._list.setFixedHeight(260)
        self._list.setAccessibleName(tr("ble/bluetoothTypeDialog.title"))
        self._list.itemDoubleClicked.connect(lambda _: self._connect())
        self._list.itemActivated.connect(lambda _: self._connect())
        self._list.itemClicked.connect(self._did_touch)
        self.body.addWidget(self._list)

        row = QHBoxLayout()
        row.addWidget(Spinner(16))
        self._status = label(tr("ble/chooser.searching"), "muted")
        row.addWidget(self._status, 1)
        self.body.addLayout(row)
        self._button = button(tr("ble/chooser.connect"), self._connect, "primary")
        self._button.setEnabled(False)
        self.add_buttons(button(tr("ble/chooser.cancel"), self.reject), self._button)

        self._found.connect(self._update)
        self._failed.connect(self._fail)
        self._hint = QTimer(self, singleShot=True, interval=6000)
        self._hint.timeout.connect(self._show_hint)
        self._scanner: ble.HubScanner | None = None

    @property
    def saw_hubs(self) -> bool:
        return bool(self._hubs)

    def focus_first(self) -> None:
        self._list.setFocus()

    def exec(self) -> ble.FoundHub | None:
        self._scanner = ble.HubScanner(self._service, self._found.emit)
        self._session.runner.submit(self._start())
        self._hint.start()
        try:
            return super().exec()
        finally:
            # connecting is not reliable while scanning
            try:
                self._session.runner.submit(self._scanner.stop()).result(6)
            except Exception:
                pass

    async def _start(self) -> None:
        try:
            await self._scanner.start()
        except Exception as e:
            self._failed.emit(e)

    def _fail(self, error: Exception) -> None:
        self.error = error
        self.reject()

    def _show_hint(self) -> None:
        if not self._hubs:
            self._status.setText(f"{tr('ble/chooser.searching')} {tr('ble/chooser.empty')}")
            self.refresh()

    def _did_touch(self) -> None:
        self._touched = True

    def _update(self, hubs: list[ble.FoundHub]) -> None:
        if not self.isVisible():
            return
        current = self._list.currentRow()
        selected = self._hubs[current].address if 0 <= current < len(self._hubs) else ""
        # keep the order, so that nobody clicks the wrong hub
        order = {h.address: i for i, h in enumerate(self._hubs)}
        self._hubs = sorted(hubs, key=lambda h: order.get(h.address, len(order)))
        if not selected or not self._touched and any(h.address == self._preferred for h in hubs):
            addresses = [h.address for h in self._hubs]
            selected = (
                self._preferred if self._preferred in addresses else (selected or next(iter(addresses), ""))
            )

        while self._list.count() > len(self._hubs):
            self._list.takeItem(self._list.count() - 1)
        for i, hub in enumerate(self._hubs):
            if i == self._list.count():
                self._list.addItem(QListWidgetItem())
            item = self._list.item(i)
            description = tr("ble/chooser.alreadyConnected") if hub.connected else hub.pnp_id.hub_type
            bars = None if hub.rssi is None else sum(hub.rssi > level for level in (-95, -80, -67, -55))
            name = hub.name or hub.address
            data = (name, description, hub_image(hub.pnp_id.product, hub.pnp_id.variant), bars)
            if item.data(Qt.ItemDataRole.UserRole) != data:
                item.setData(Qt.ItemDataRole.UserRole, data)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{name}, {description}")
            if hub.address == selected and self._list.currentRow() != i:
                self._list.setCurrentRow(i)
        self._button.setEnabled(bool(self._hubs))
        if self._hubs:
            self._status.setText(tr("ble/chooser.searching"))

    def _connect(self) -> None:
        row = self._list.currentRow()
        if 0 <= row < len(self._hubs):
            self.accept(self._hubs[row])


class UsbChooser(Dialog):
    def __init__(self, window: QWidget, hubs: list[UsbHub]):
        super().__init__(window, tr("usb/alerts.multiple.title"), width=460)
        self._hubs = hubs
        self._list = QListWidget()
        self._list.setItemDelegate(_HubDelegate(self._list))
        self._list.setFixedHeight(200)
        for hub in hubs:
            item = QListWidgetItem()
            variant = 1 if hub.hub_type == "Inventor hub" else 0
            image = hub_image(hub.kind, variant)
            item.setData(Qt.ItemDataRole.UserRole, (hub.hub_type, hub.serial_number or hub.port, image, None))
            self._list.addItem(item)
        self._list.setCurrentRow(0)
        self._list.itemActivated.connect(lambda _: self._connect())
        self.body.addWidget(self._list)
        self.add_buttons(
            button(tr("ble/chooser.cancel"), self.reject),
            button(tr("ble/chooser.connect"), self._connect, "primary"),
        )

    def _connect(self) -> None:
        self.accept(self._hubs[self._list.currentRow()])


# information


class AboutDialog(Dialog):
    def __init__(self, window: QWidget):
        super().__init__(window, tr("about.title", appName=APP_NAME))
        row = QHBoxLayout()
        row.setSpacing(10)
        picture = QLabel()
        picture.setPixmap(app_pixmap(64))
        row.addWidget(picture, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(8)
        texts.addWidget(label(tr("about.description", lego=LEGO)))
        version = tr("about.version", version=__version__, firmware=FIRMWARE_VERSION)
        line = QHBoxLayout()
        line.addWidget(label(version, wrap=False))
        copy = IconButton(
            "duplicate", tr("about.copyVersion"), lambda: QApplication.clipboard().setText(version)
        )
        line.addWidget(copy)
        line.addStretch()
        texts.addLayout(line)
        texts.addWidget(label(tr("about.unofficial", appName=APP_NAME)))
        row.addLayout(texts, 1)
        self.body.addLayout(row)
        self.body.addSpacing(12)
        self.body.addWidget(label(tr("about.disclaimer"), "help"))
        self.add_buttons(
            button(tr("about.licenseButton.label"), lambda: LicensesDialog(window).popup()),
            button(tr("about.websiteButton.label") + " ↗", lambda: open_url(URL_WEBSITE)),
        )


def _license_texts() -> dict[str, tuple[str, str, str]]:
    """Finds the author, license and license text of everything we ship."""
    result = {}
    for name, title, author in (
        ("pybricks-code", "Pybricks Code (texts)", "The Pybricks Authors"),
        ("pybricks-firmware", "@pybricks/firmware", "The Pybricks Authors"),
        ("pybricks-ide-docs", "@pybricks/ide-docs", "The Pybricks Authors"),
        ("pybricks-images", "@pybricks/images", "The Pybricks Authors"),
        ("pybricks-jedi", "@pybricks/jedi", "The Pybricks Authors"),
    ):
        file = VENDOR / "licenses" / f"{name}.txt"
        if file.exists():
            text = file.read_text("utf-8", "replace")
            result[title] = (author, "Apache-2.0" if "Apache" in text[:300] else "MIT", text)
    official = VENDOR / "official" / "COPYING.md"
    if official.exists():
        result["Official LEGO firmware"] = ("LEGO System A/S", "LEGO EULA", official.read_text())

    for name in (
        "bleak", "dbus-fast", "docstring-parser", "hidapi", "jedi", "mpy-cross-v5", "mpy-cross-v6",
        "parso", "PySide6", "pyserial", "pyusb", "shiboken6", "typing-extensions",
    ):  # fmt: skip
        try:
            distribution = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            continue
        meta = distribution.metadata
        files = [
            f for f in distribution.files or [] if "licen" in f.name.lower() or "copying" in f.name.lower()
        ]
        texts = [f.locate().read_text("utf-8", "replace") for f in files if f.locate().is_file()]
        license_name = meta.get("License-Expression") or meta.get("License") or ""
        if not license_name or len(license_name) > 60:
            classifiers = [c for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
            license_name = classifiers[0].split(" :: ")[-1] if classifiers else "see license text"
        author = meta.get("Author") or meta.get("Author-email") or ""
        text = "\n\n".join(texts) or f"{license_name}\n\n{meta.get('Home-page') or ''}"
        result[name] = (author, license_name, text)
    return dict(sorted(result.items(), key=lambda i: i[0].lower().lstrip("@")))


class LicensesDialog(Dialog):
    def __init__(self, window: QWidget):
        super().__init__(window, tr("licenses.title"), width=800)
        self.body.addWidget(label(tr("licenses.description", name=APP_NAME)))
        self._licenses = _license_texts()
        row = QHBoxLayout()
        self._list = QListWidget()
        self._list.setAccessibleName(tr("licenses.packageList.label"))
        self._list.setFixedWidth(240)
        self._list.addItems(list(self._licenses))
        self._list.currentTextChanged.connect(self._show)
        row.addWidget(self._list)
        right = QVBoxLayout()
        self._info = label("", rich=True)
        self._text = QTextBrowser()
        self._text.setMinimumHeight(380)
        right.addWidget(self._info)
        right.addWidget(self._text, 1)
        row.addLayout(right, 1)
        self.body.addLayout(row)

    def _show(self, name: str) -> None:
        author, license_name, text = self._licenses[name]
        self._info.setText(
            f"{bold(tr('licenses.packageLabel'))} {escape(name)}<br>"
            f"{bold(tr('licenses.authorLabel'))} {escape(author)}<br>"
            f"{bold(tr('licenses.licenseLabel'))} {escape(license_name)}"
        )
        self._text.setPlainText(text)


RULES = RESOURCES / "70-pybricks.rules"
RULES_TARGET = Path("/etc/udev/rules.d/70-pybricks.rules")


class LinuxDialog(Dialog):
    """Explains how to get access to USB devices."""

    def __init__(self, window: QWidget):
        super().__init__(window, tr("linuxUdevRulesDialog.title"), width=640)
        self.body.addWidget(label(tr("linuxUdevRulesDialog.rulesTitle"), "title"))
        self.body.addWidget(label(tr("linuxUdevRulesDialog.intro")))
        self._status = label("")
        self._status.hide()
        if shutil.which("pkexec"):
            row = QHBoxLayout()
            row.addWidget(button(tr("linuxUdevRulesDialog.installButton"), self._install, "primary"))
            row.addStretch()
            self.body.addLayout(row)
            self.body.addWidget(self._status)
            self.body.addWidget(label(tr("linuxUdevRulesDialog.manual")))
        else:
            self.body.addWidget(label(tr("linuxUdevRulesDialog.step.install.message")))
        command = f"sudo install -m 644 '{RULES}' {RULES_TARGET} && sudo udevadm control --reload"
        row = QHBoxLayout()
        code = QLabel(command)
        code.setWordWrap(True)
        code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        code.setStyleSheet(
            f"font-family: '{theme.code_font.family()}'; font-size: 13px;"
            f"background: {theme.colors.input}; padding: 10px;"
        )
        row.addWidget(code, 1)
        copy = button(tr("linuxUdevRulesDialog.copy"), lambda: QApplication.clipboard().setText(command))
        row.addWidget(copy, 0, Qt.AlignmentFlag.AlignTop)
        self.body.addLayout(row)
        self.body.addWidget(label(tr("linuxUdevRulesDialog.step.replug")))
        self.add_buttons(button(tr("linuxUdevRulesDialog.closeButton.label"), self.reject))

    def _install(self) -> None:
        # Root gets the contents and not a file, which could be changed until the password is typed
        script = 'umask 022 && printf %s "$1" > "$2" && udevadm control --reload'
        self._process = subprocess.Popen(
            [
                shutil.which("pkexec"),
                "/bin/sh",
                "-c",
                script,
                "sh",
                RULES.read_text("utf-8"),
                str(RULES_TARGET),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self._timer = QTimer(self, interval=200)
        self._timer.timeout.connect(self._check)
        self._timer.start()

    def _check(self) -> None:
        if (code := self._process.poll()) is None:
            return
        self._timer.stop()
        self._status.setText(tr(f"linuxUdevRulesDialog.{'failed' if code else 'installed'}"))
        self._status.show()
        self.refresh()


def needs_usb_rules() -> bool:
    if sys.platform != "linux":
        return False
    folders = [Path("/etc/udev/rules.d"), Path("/usr/lib/udev/rules.d"), Path("/run/udev/rules.d")]
    for folder in folders:
        for file in folder.glob("*.rules") if folder.exists() else []:
            try:
                if '"0694"' in file.read_text(errors="replace"):
                    return False
            except OSError:
                continue
    return True
