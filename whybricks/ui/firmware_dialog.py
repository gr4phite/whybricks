"""The wizard to install Pybricks or restore the official firmware."""

import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRectF, QSettings, Qt, QUrl
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from whybricks.constants import LEGO, MINDSTORMS, VENDOR
from whybricks.hub import usb
from whybricks.hub.firmware import Firmware, FirmwareError, Hub
from whybricks.i18n import tr
from whybricks.ui.dialogs import LinuxDialog, needs_usb_rules
from whybricks.ui.paint import paints
from whybricks.ui.theme import RED, icon, theme
from whybricks.ui.widgets import Dialog, HubPicker, bold, button, clear_layout, label, paint_icon, scrollable

INSTALL = "firmware/installPybricksDialog."
STEPS = "firmware/bootloaderInstructions.instructionGroup."
CHECK = "firmware/bootloaderInstructions.checkHub."

BOOTLOADER_NAMES = {
    Hub.MOVE: "LEGO Bootloader",
    Hub.CITY: "LEGO Bootloader",
    Hub.TECHNIC: "LEGO Bootloader",
}


@dataclass
class InstallJob:
    hub: Hub
    firmware: Firmware
    hub_name: str
    # a running hub that can restart itself in update mode
    running_hub: usb.UsbHub | None = None


@dataclass
class RestoreJob:
    hub: Hub
    ev3_version: str = "home"


def parse_cues(text: str) -> list[tuple[str, int, int]]:
    """Reads the steps in a video: name, start and end in milliseconds."""

    def milliseconds(time: str) -> int:
        minutes, seconds = time.split(":")[-2:]
        return round((int(minutes) * 60 + float(seconds)) * 1000)

    cues = re.findall(r"^([\w-]+)\s*\n([\d:.]+)\s*-->\s*([\d:.]+)", text, re.MULTILINE)
    return [(name, milliseconds(start), milliseconds(end)) for name, start, end in cues]


class Video(QWidget):
    """Shows how to enter update mode and highlights the current step."""

    def __init__(self, name: str, on_step: Callable[[str], None]):
        super().__init__()
        from PySide6.QtMultimedia import QMediaPlayer, QVideoSink

        self.setFixedHeight(300)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._image = None
        self._on_step = on_step
        self._cues = parse_cues((VENDOR / "video" / f"{name}.vtt").read_text())
        self._sink = QVideoSink(self)
        self._sink.videoFrameChanged.connect(self._show)
        self._player = QMediaPlayer(self)
        self._player.setVideoSink(self._sink)
        self._player.setSource(QUrl.fromLocalFile(str(VENDOR / "video" / f"{name}.mp4")))
        self._player.positionChanged.connect(self._moved)
        self._player.playbackStateChanged.connect(lambda _: self.update())
        # shows the first frame
        self._player.pause()

    def _show(self, frame) -> None:
        image = frame.toImage()
        if not image.isNull():
            self._image = image
            self.update()

    def _moved(self, position: int) -> None:
        self._on_step(next((n for n, start, end in self._cues if start <= position < end), ""))

    @property
    def _is_playing(self) -> bool:
        return self._player.playbackState() == self._player.PlaybackState.PlayingState

    def mousePressEvent(self, event) -> None:
        self._player.pause() if self._is_playing else self._player.play()

    def hideEvent(self, event) -> None:
        self._player.pause()

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        size = (
            self._image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            if self._image
            else self.size()
        )
        area = QRectF((self.width() - size.width()) / 2, 0, size.width(), size.height())
        painter.fillRect(area, QColor("black"))
        if self._image:
            painter.drawImage(area, self._image)
        if not self._is_playing:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 150))
            painter.drawEllipse(area.center(), 34, 34)
            center = area.center()
            paint_icon(painter, "play", QRectF(center.x() - 16, center.y() - 18, 36, 36), "#ffffff")


class Instructions(QWidget):
    """Tells how to enter update mode, for each kind of hub."""

    def __init__(self, hub: Hub, restore: bool, action: str, dialog: "FirmwareDialog"):
        super().__init__()
        self._steps: list[tuple[str, str, object]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        if hub.has_usb and sys.platform == "linux" and needs_usb_rules():
            layout.addWidget(rules_callout(dialog))

        prefix = "recover" if restore and not hub.has_usb else "bootloader"
        name = "ev3brick" if hub is Hub.EV3 else hub.value
        layout.addWidget(Video(f"{prefix}-{name}", self._highlight))
        layout.addSpacing(8)

        number = 0

        def group(title: str, steps: list[tuple[str, str]]) -> None:
            nonlocal number
            layout.addWidget(label(tr(STEPS + title), "heading"))
            for step, text in steps:
                number += 1
                widget = label(f"{number}. {text}", rich=True)
                widget.setContentsMargins(16, 0, 0, 0)
                layout.addWidget(widget)
                self._steps.append((step, f"{number}. {text}", widget))
            layout.addSpacing(8)

        mode = STEPS + "bootloaderMode."
        prepare = [("", tr(STEPS + "prepare.turnOff"))]
        if hub is not Hub.EV3:
            prepare.insert(0, ("", tr(STEPS + ("prepare.usb" if hub.has_usb else "prepare.batteries"))))
        if restore and not hub.has_usb:
            create = bold(tr(STEPS + "prepare.createMode"))
            prepare.append(("", tr(STEPS + "prepare.app", lego=LEGO, create=create)))
        group("prepare.title", prepare)

        pressed = "right" if hub is Hub.EV3 else "bluetooth" if hub.has_bluetooth_button else "power"
        light = "bluetooth" if hub.has_bluetooth_button else "status"
        connect = ("connect-usb", tr(mode + "connectUsb"))
        steps = []
        if hub is Hub.CITY:
            steps.append(("disconnect-io", tr(mode + "disconnectIo")))
        steps.append(("hold-button", tr(mode + f"holdButton.{pressed}")))
        if hub.has_bluetooth_button:
            steps.append(connect)
        if hub is not Hub.EV3:
            steps.append(("wait-for-light", tr(mode + f"waitForLight.{light}")))
        if hub is Hub.ESSENTIAL:
            steps.append(connect)
        if hub is Hub.EV3:
            steps.append(("press-power-button", tr(mode + "pressPowerButtonEV3")))
            updating = bold("Updating...")
            steps.append(("release-button", tr(mode + "releaseButtonsEV3", updating=updating)))
            steps.append(connect)
        elif hub.has_usb:
            steps.append(("release-button", tr(mode + f"releaseButton.{pressed}")))
        elif restore:
            steps.append(("wait-app-connect", tr(mode + "waitAppConnect")))
            steps.append(("release-button", tr(mode + "releaseButtonAndWait")))
            steps.append(("", tr(mode + "restoreComplete")))
        else:
            steps.append(("keep-holding", tr(mode + "keepHolding")))
        group("bootloaderMode.title", steps)

        if hub.has_usb or not restore:
            install = [("", tr(STEPS + "connect.clickConnectAndFlash", flashButton=bold(action)))]
            if hub.has_usb:
                install.append(("", tr(STEPS + "connect.waitDevice")))
            else:
                names = {
                    "deviceName": bold(BOOTLOADER_NAMES[hub]),
                    "connectButton": bold(tr("ble/chooser.connect")),
                }
                install.append(("", tr(STEPS + "connect.selectDevice", **names)))
            group("connect.title", install)
        layout.addStretch()

    def _highlight(self, current: str) -> None:
        for step, text, widget in self._steps:
            widget.setText(f"<b>{text}</b>" if step and step == current else text)


def rules_callout(dialog: Dialog) -> QWidget:
    link = f'<a href="rules" style="color: {theme.colors.accent}">'
    link += tr("firmware/bootloaderInstructions.warning.linux.instructions") + "</a>"
    result = label(
        tr("firmware/bootloaderInstructions.warning.linux.message", instructions=link), "callout", rich=True
    )
    result.linkActivated.connect(lambda _: LinuxDialog(dialog.parentWidget()).popup())
    return result


class _Step(QFrame):
    """An entry in the list of steps on the left."""

    def __init__(self, number: int, title: str, on_click: Callable[[], None]):
        super().__init__()
        self._number, self._title, self._on_click = number, title, on_click
        self.current = False
        self.available = False
        self.setFixedHeight(45)

    def mousePressEvent(self, event) -> None:
        if self.available:
            self._on_click()

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = theme.colors
        if self.available or self.current:
            painter.fillRect(self.rect(), QColor(c.card_header))
        painter.fillRect(0, self.height() - 1, self.width(), 1, QColor(c.divider))
        painter.setPen(Qt.PenStyle.NoPen)
        circle = QColor(c.active if self.current else c.muted)
        if not self.current:
            circle.setAlphaF(0.65)
        painter.setBrush(circle)
        painter.drawEllipse(QRectF(18, 10, 24, 24))
        painter.setPen(QColor(c.on_active if self.current else c.background))
        painter.drawText(QRectF(18, 10, 24, 24), Qt.AlignmentFlag.AlignCenter, str(self._number))
        painter.setPen(QColor(c.active if self.current else c.text if self.available else c.muted))
        painter.drawText(QRectF(50, 0, self.width() - 54, 44), Qt.AlignmentFlag.AlignVCenter, self._title)


class DropZone(QPushButton):
    def __init__(self, on_file: Callable[[Path], None]):
        super().__init__(tr(INSTALL + "selectHubPanel.advanced.customFirmwareDropzone.label"))
        self.setObjectName("dropzone")
        self.setProperty("kind", "minimal")
        self.setMinimumHeight(60)
        self.setAcceptDrops(True)
        self._on_file = on_file
        self.clicked.connect(self._browse)

    def _browse(self) -> None:
        name, _ = QFileDialog.getOpenFileName(self.window(), "", "", "Zip Files (*.zip)")
        if name:
            self._on_file(Path(name))

    def dragEnterEvent(self, event) -> None:
        if any(u.toLocalFile().endswith(".zip") for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        event.acceptProposedAction()
        self._on_file(Path(next(u.toLocalFile() for u in event.mimeData().urls())))


class FirmwareDialog(Dialog):
    """Returns an InstallJob or a RestoreJob."""

    def __init__(self, window: QWidget, settings: QSettings, restore: bool = False, busy: bool = False):
        title = tr(INSTALL + "restore.title", lego=LEGO) if restore else tr(INSTALL + "title")
        super().__init__(window, title, width=800)
        self._settings = settings
        self._restore = restore
        self._busy = busy
        self._custom: Firmware | None = None
        self._error = ""
        self._accepted = False
        self._manual = False
        self._hub_name = ""
        self._ev3_version = settings.value("restore/ev3Version", "home")
        self._advanced = False
        self._page = 0
        self.hub = Hub(settings.value("hubPicker/selectedHub", Hub.MOVE.value))

        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(0)
        row = QHBoxLayout()
        row.setSpacing(0)
        left = QWidget()
        left.setFixedWidth(200)
        self._steps_layout = QVBoxLayout(left)
        self._steps_layout.setContentsMargins(0, 0, 0, 0)
        self._steps_layout.setSpacing(0)
        row.addWidget(left)
        line = QFrame()
        line.setFixedWidth(1)
        line.setStyleSheet(f"background: {theme.colors.divider};")
        row.addWidget(line)
        right = QVBoxLayout()
        right.setSpacing(0)
        self._content = QWidget()
        self._content.setMinimumHeight(min(500, window.height() - 140))
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(16, 16, 16, 16)
        right.addWidget(self._content, 1)
        footer = QFrame()
        footer.setObjectName("cardFooter")
        buttons = QHBoxLayout(footer)
        buttons.setContentsMargins(8, 8, 8, 8)
        buttons.addStretch()
        self._back = button(tr(INSTALL + "backButton.label"), lambda: self._go(self._page - 1))
        self._next = button("", self._did_click_next, "primary")
        buttons.addWidget(self._back)
        buttons.addWidget(self._next)
        right.addWidget(footer)
        row.addLayout(right, 1)
        self.body.addLayout(row)
        self._go(0)

    @property
    def firmware(self) -> Firmware | None:
        if self._custom:
            return self._custom
        try:
            return Firmware.load(self.hub.firmware.read_bytes())
        except (OSError, FirmwareError):
            return None

    @property
    def _pages(self) -> list[tuple[str, Callable[[], None]]]:
        hub_page = (tr(INSTALL + "selectHubPanel.title"), self._show_hub)
        license_page = (tr(INSTALL + "licensePanel.title"), self._show_license)
        if self._restore:
            last = (tr(INSTALL + "restore.panel.title"), self._show_restore)
            return [hub_page, license_page, last] if self.hub.has_usb else [hub_page, last]
        return [
            hub_page,
            license_page,
            (tr(INSTALL + "optionsPanel.title"), self._show_options),
            (tr(INSTALL + "bootloaderPanel.title"), self._show_install),
        ]

    def _go(self, page: int) -> None:
        self._page = page
        pages = self._pages
        clear_layout(self._steps_layout)
        for i, (title, _) in enumerate(pages):
            step = _Step(i + 1, title, lambda i=i: self._go(i))
            step.current = i == page
            step.available = i < page
            self._steps_layout.addWidget(step)
        self._steps_layout.addStretch()
        clear_layout(self._content_layout)
        self._back.setVisible(page > 0)
        self._next.setText(tr(INSTALL + "nextButton.label"))
        self._next.setEnabled(True)
        pages[page][1]()
        self.refresh()
        if self.isVisible():
            self.focus_first()

    def _did_click_next(self) -> None:
        if self._page + 1 < len(self._pages):
            self._go(self._page + 1)
        elif not self._restore:
            self.accept(InstallJob(self.hub, self.firmware, self._hub_name))
        elif self.hub.has_usb:
            self.accept(RestoreJob(self.hub, self._ev3_version))
        else:
            self.accept(None)

    def _add(self, widget: QWidget, stretch: int = 0) -> QWidget:
        self._content_layout.addWidget(widget, stretch)
        return widget

    # pages

    def _show_hub(self) -> None:
        if self._custom:
            panel = INSTALL + "selectHubPanel.customFirmware."
            self._add(label(tr(panel + "message")))
            self._add(label(tr(panel + "hubType", hubTypeName=self.hub.label)))
            self._add(label(tr(panel + "firmwareVersion", version=self._custom.version)))
            row = QHBoxLayout()
            row.addWidget(button(tr(panel + "clearButton"), self._clear_custom))
            row.addStretch()
            self._content_layout.addLayout(row)
            self._content_layout.addStretch()
            return

        if self._restore:
            text = tr(INSTALL + "restore.selectHubPanel.message", next=bold(tr(INSTALL + "nextButton.label")))
        else:
            text = tr(INSTALL + "selectHubPanel.message")
        self._add(label(text))
        self._content_layout.addSpacing(8)
        picker = HubPicker(self._settings)
        self.hub = picker.hub

        def select() -> None:
            self.hub = picker.hub
            self._accepted = self._manual = False
            self._go(0)

        picker.changed.connect(select)
        self._add(picker)
        self._content_layout.addStretch()
        if self._restore:
            return
        if self._error:
            error = label(self._error)
            error.setStyleSheet(f"color: {RED};")
            self._add(error)
        toggle = button(tr(INSTALL + "selectHubPanel.advanced.label"), self._toggle_advanced, "minimal")
        toggle.setIcon(icon("chevron-down" if self._advanced else "chevron-right"))
        row = QHBoxLayout()
        row.addWidget(toggle)
        row.addStretch()
        self._content_layout.addLayout(row)
        if self._advanced:
            self._add(DropZone(self._use_custom))

    def _toggle_advanced(self) -> None:
        self._advanced = not self._advanced
        self._go(0)

    def _use_custom(self, path: Path) -> None:
        try:
            self._custom = Firmware.load(path.read_bytes())
            self.hub = next(h for h in Hub if h.kind == self._custom.kind)
            self._error = ""
        except StopIteration:
            self._custom = None
            self._error = tr("notifications.flashFirmware.unsupportedDevice")
        except (OSError, FirmwareError) as e:
            self._error = f"{tr('notifications.flashFirmware.badZipFile')} ({e})"
        self._accepted = False
        self._go(0)

    def _clear_custom(self) -> None:
        self._custom = None
        self._go(0)

    def _show_license(self) -> None:
        view = QTextBrowser()
        view.setProperty("role", "plain")
        if self._restore:
            text = (VENDOR / "official" / "COPYING.md").read_text().replace("\n", " ")
        else:
            firmware = self.firmware
            text = firmware.license_text if firmware else ""
            if not firmware:
                view.setPlainText(tr(INSTALL + "licensePanel.licenseText.error"))
        if text:
            view.setPlainText(text)
        self._add(view, 1)
        accept = QCheckBox(tr(INSTALL + "licensePanel.acceptCheckbox.label"))
        accept.setChecked(self._accepted)
        accept.setEnabled(bool(text))

        def toggled(checked: bool) -> None:
            self._accepted = checked
            self._next.setEnabled(checked)

        accept.toggled.connect(toggled)
        self._add(accept)
        self._next.setEnabled(self._accepted)

    def _show_options(self) -> None:
        panel = INSTALL + "optionsPanel.hubName."
        self._add(label(tr(panel + "label"), "heading"))
        field = QLineEdit(self._hub_name)
        field.setPlaceholderText("Pybricks Hub")
        field.setAccessibleName(tr(panel + "label"))
        field.setMaximumWidth(300)
        self._add(field)
        help_text = label(tr(panel + "help"), "help")
        self._add(help_text)
        limit = self.firmware.max_name_length

        def changed(name: str) -> None:
            fits = len(name.encode()) <= limit
            self._hub_name = name
            field.setProperty("invalid", not fits)
            field.style().unpolish(field)
            field.style().polish(field)
            help_text.setText(tr(panel + ("help" if fits else "error")))
            self._next.setEnabled(fits)

        field.textChanged.connect(changed)
        field.returnPressed.connect(lambda: self._next.isEnabled() and self._did_click_next())
        changed(self._hub_name)
        self._content_layout.addStretch()

    def _show_install(self) -> None:
        self._next.setText(tr(INSTALL + "flashFirmwareButton.label"))
        self._next.setEnabled(not self._busy)
        if self.hub.has_bluetooth_button and not self._manual:
            self._show_choice()
            return
        action = tr(INSTALL + "flashFirmwareButton.label")
        self._add(scrollable(Instructions(self.hub, False, action, self)), 1)

    def _show_choice(self) -> None:
        self._next.setEnabled(False)
        self._add(label(tr(CHECK + "easy.title"), "title"))
        self._add(label(tr(CHECK + "easy.intro")))
        check = tr(CHECK + "easy.checkButton")
        for i, text in enumerate(
            (
                tr(CHECK + "easy.step1"),
                tr(CHECK + "easy.step2", checkButton=bold(check)),
                tr(CHECK + "easy.step3"),
            ),
            1,
        ):
            self._add(label(f"{i}. {text}", rich=True)).setContentsMargins(16, 0, 0, 0)
        if needs_usb_rules():
            self._add(rules_callout(self))
        status = label("")
        status.hide()

        def look() -> None:
            hubs = [h for h in usb.find_hubs() if h.kind == self.hub.kind]
            if hubs:
                self.accept(InstallJob(self.hub, self.firmware, self._hub_name, hubs[0]))
            else:
                status.setText(tr("usb/alerts.noHub.message"))
                status.setStyleSheet(f"color: {RED};")
                status.show()

        start = button(check, look, "primary")
        start.setEnabled(not self._busy)
        row = QHBoxLayout()
        row.addWidget(start)
        row.addWidget(status, 1)
        row.addStretch()
        self._content_layout.addLayout(row)
        self._content_layout.addSpacing(16)

        self._add(label(tr(CHECK + "manual.title"), "title"))
        self._add(label(tr(CHECK + "manual.intro")))
        for reason in ("reason1", "reason2"):
            self._add(label(f"• {tr(CHECK + f'manual.{reason}')}")).setContentsMargins(16, 0, 0, 0)

        def manual() -> None:
            self._manual = True
            self._go(self._page)

        row = QHBoxLayout()
        row.addWidget(button(tr(CHECK + "manual.manualButton"), manual))
        row.addStretch()
        self._content_layout.addLayout(row)
        self._content_layout.addStretch()

    def _show_restore(self) -> None:
        action = tr(INSTALL + "restore.panel.flashButton")
        if self.hub is Hub.EV3:
            self._add(label(tr(INSTALL + "restore.selectHubPanel.firmwareMessage")))
            for version, app in (
                ("home", MINDSTORMS),
                ("education", "LEGO® Education™"),
                ("makecode", "Microsoft® MakeCode"),
            ):
                choice = QRadioButton(tr(INSTALL + f"restore.panel.ev3FirmwareType.{version}", app=app))
                choice.setChecked(version == self._ev3_version)
                choice.toggled.connect(
                    lambda checked, version=version: self._set_ev3_version(checked, version)
                )
                self._add(choice)
        self._add(scrollable(Instructions(self.hub, True, action, self)), 1)
        self._next.setText(action if self.hub.has_usb else tr(INSTALL + "doneButton.label"))
        self._next.setEnabled(not self._busy)

    def _set_ev3_version(self, checked: bool, version: str) -> None:
        if checked:
            self._ev3_version = version
            self._settings.setValue("restore/ev3Version", version)
