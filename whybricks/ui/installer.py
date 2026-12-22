"""Installs firmware and keeps the user informed about it."""

import asyncio
import logging

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QProgressBar

from whybricks.hub import ble, flash_ble, flash_dfu, flash_ev3, usb
from whybricks.hub.firmware import OFFICIAL_EV3, OFFICIAL_USB, FirmwareError, FirmwareProblem, Hub
from whybricks.hub.flash import (
    DeviceMismatchError,
    HubReportedError,
    NoDeviceError,
    UnsupportedDeviceError,
    UsbTransferError,
)
from whybricks.hub.protocol import DisconnectedError, reset_in_update_mode
from whybricks.hub.runner import UiCaller
from whybricks.hub.session import HubSession, Link, Transport
from whybricks.i18n import percent, tr
from whybricks.ui.firmware_dialog import InstallJob, RestoreJob
from whybricks.ui.widgets import Toast, Toaster

logger = logging.getLogger(__name__)

PROGRESS = "firmware.progress"


class Installer(QObject):
    changed = Signal()
    failed = Signal(object)
    rules_wanted = Signal()

    def __init__(self, session: HubSession, toaster: Toaster, parent: QObject):
        super().__init__(parent)
        self._session = session
        self._toaster = toaster
        self._ui = UiCaller(self)
        self.busy = False
        self._last: tuple | None = None

    def install(self, job: InstallJob, bootloader: ble.FoundHub | None = None) -> None:
        self._start(self._install, job, bootloader)

    def restore(self, job: RestoreJob) -> None:
        self._start(self._restore, job)

    def _start(self, function, *arguments: object) -> None:
        if self.busy:
            return
        self._last = (function, *arguments)
        self.busy = True
        self.changed.emit()
        self._session.runner.submit(self._run(function(*arguments)))

    async def _run(self, coro) -> None:
        error = None
        try:
            await coro
        except Exception as e:
            logger.warning("installing firmware failed", exc_info=e)
            error = e
        self._ui(lambda: self._finish(error))

    def _finish(self, error: Exception | None) -> None:
        self.busy = False
        self.changed.emit()
        if error is None:
            QTimer.singleShot(1000, lambda: self._toaster.dismiss(PROGRESS))
            return
        self._toaster.dismiss(PROGRESS)
        self._show_error(error)

    async def _install(self, job: InstallJob, bootloader: ble.FoundHub | None) -> None:
        self._progress("erase", None)
        if job.hub is Hub.EV3:
            (image,) = (await asyncio.to_thread(job.firmware.build, job.hub_name)).values()
            await asyncio.to_thread(flash_ev3.flash, image, self._progress)
        elif job.hub.has_usb:
            images = await asyncio.to_thread(job.firmware.build, job.hub_name)
            wait = 0
            if job.running_hub:
                await self._restart_in_update_mode(job.running_hub)
                wait = 20
            await asyncio.to_thread(flash_dfu.flash, job.hub.kind, images, self._progress, wait)
        else:
            await flash_ble.flash(
                bootloader,
                job.firmware,
                job.hub_name,
                self._progress,
                lambda: self._ui(self._show_release_button),
            )

    async def _restart_in_update_mode(self, hub: usb.UsbHub) -> None:
        if self._session.link == Link.CONNECTED and self._session.transport == Transport.USB:
            await self._session.reset_in_update_mode()
            return
        connection = await usb.connect(hub)
        try:
            await connection.write_command_without_reply(reset_in_update_mode())
        finally:
            await connection.disconnect()

    async def _restore(self, job: RestoreJob) -> None:
        self._progress("erase", None)
        if job.hub is Hub.EV3:
            image = OFFICIAL_EV3[job.ev3_version].read_bytes()
            await asyncio.to_thread(flash_ev3.flash, image, self._progress)
        else:
            image = OFFICIAL_USB[job.hub].read_bytes()
            await asyncio.to_thread(flash_dfu.restore, job.hub.kind, image, self._progress)

    # messages

    def _progress(self, action: str, value: float | None) -> None:
        self._ui(lambda: self._show_progress(action, value))

    def _show_progress(self, action: str, value: float | None) -> None:
        if not self.busy:
            return
        toast = self._toaster.get(PROGRESS)
        if toast is None:
            toast = Toast(self._toaster, "primary", "download")
            toast.add_text("")
            toast.bar = QProgressBar()
            toast.bar.setTextVisible(False)
            toast.bar.setMinimumWidth(320)
            toast.content.addWidget(toast.bar)
            toast.text = toast.content.itemAt(0).widget()
            self._toaster.show_toast(toast, PROGRESS, 0)
        name = "erasing" if action == "erase" else "flashing"
        text = tr(f"firmware/alerts.flashProgress.{name}", percent="" if value is None else percent(value))
        if toast.text.text() != text:
            toast.text.setText(text)
        toast.bar.setRange(0, 0 if value is None else 1000)
        toast.bar.setValue(int((value or 0) * 1000))

    def _show_release_button(self) -> None:
        toast = Toast(self._toaster, "primary")
        toast.add_text(tr("firmware/alerts.releaseButton.message"))
        self._toaster.show_toast(toast)

    def _show_error(self, error: Exception) -> None:
        def show(*keys: str, intent: str = "danger", buttons: tuple = ()) -> None:
            toast = Toast(self._toaster, intent)
            toast.add_text(*(tr(k) for k in keys))
            if buttons:
                toast.add_buttons(*buttons)
            self._toaster.show_toast(toast, "firmware.error", 0)

        failed = "notifications.flashFirmware."
        dfu = "firmware/alerts."
        rules = ("help", tr("linuxUdevRulesDialog.setupButton"), self.rules_wanted.emit, True)
        match error:
            case NoDeviceError():
                keys = [dfu + "noDfuHub.message"]
                show(*keys, intent="primary")
            case usb.AccessDeniedError():
                show("usb/alerts.accessDenied.message", buttons=(rules,))
            case usb.AlreadyInUseError():
                show("usb/alerts.alreadyInUse.message")
            case UnsupportedDeviceError():
                show(dfu + "unsupportedDfuHub.message")
            case UsbTransferError():
                again = (
                    "refresh",
                    tr(dfu + "dfuError.tryAgainButton"),
                    lambda: self._start(*self._last),
                    True,
                )
                show(dfu + "dfuError.message", dfu + "dfuError.suggestion", buttons=(again,))
            case DeviceMismatchError():
                show(failed + "deviceMismatch")
            case HubReportedError():
                show(failed + "hubError")
            case DisconnectedError():
                show(failed + "disconnected")
            case TimeoutError():
                show(failed + "timedOut")
            case FirmwareError():
                show(
                    failed
                    + {
                        FirmwareProblem.BAD_ZIP: "badZipFile",
                        FirmwareProblem.BAD_METADATA: "badMetadata",
                        FirmwareProblem.TOO_BIG: "sizeTooBig",
                    }[error.problem]
                )
            case _:
                self.failed.emit(error)
