"""Installs firmware on the EV3 over USB HID."""

import logging
import struct

import hid

from whybricks.hub.flash import HubReportedError, NoDeviceError, Progress, UsbTransferError
from whybricks.hub.usb import LEGO_VID, AccessDeniedError, ProductId

logger = logging.getLogger(__name__)

SYSTEM_COMMAND_REPLY = 0x01
SYSTEM_REPLY = 0x03

BEGIN_DOWNLOAD_WITH_ERASE = 0xF0
DOWNLOAD_DATA = 0xF2
START_APP = 0xF4

REPORT_SIZE = 1024
MAX_PAYLOAD = 1018

# Erasing two sectors at a time keeps the last packet large. Small packets
# trigger a bug in the bootloader that causes bad replies.
ERASE_SIZE = 2 * 64 * 1024


class _Bootloader:
    def __init__(self) -> None:
        self._count = 0
        found = hid.enumerate(LEGO_VID, ProductId.EV3_BOOTLOADER)
        if not found:
            raise NoDeviceError
        self._device = hid.device()
        try:
            self._device.open_path(found[0]["path"])
        except OSError as e:
            raise AccessDeniedError(str(e)) from e

    def close(self) -> None:
        self._device.close()

    def command(self, command: int, payload: bytes = b"") -> None:
        self._count = (self._count + 1) & 0x7FFF
        size = len(payload) + 4
        message = struct.pack("<HHBB", size, self._count, SYSTEM_COMMAND_REPLY, command) + payload
        try:
            # the first byte is the report ID
            if self._device.write(b"\0" + message.ljust(REPORT_SIZE, b"\0")) < 0:
                raise UsbTransferError(self._device.error())
            reply = bytes(self._device.read(REPORT_SIZE, 5000))
        except (OSError, ValueError) as e:
            raise UsbTransferError(str(e)) from e
        if len(reply) < 7:
            raise UsbTransferError("no reply from the EV3")

        _, count, kind, replied_command, status = struct.unpack_from("<HHBBB", reply)
        if kind == SYSTEM_COMMAND_REPLY:
            # The bootloader sometimes sends back the request instead of a
            # reply, but it did what was asked.
            logger.warning("bad EV3 reply: %s", reply[:8].hex())
            status = 0
        if count != self._count or replied_command != command:
            raise UsbTransferError("the EV3 replied to a different command")
        if status:
            raise HubReportedError(f"command 0x{command:02x} failed with status {status}")


def flash(image: bytes, progress: Progress) -> None:
    """Installs firmware. Blocks, so don't call this on the asyncio thread."""
    bootloader = _Bootloader()
    try:
        progress("flash", 0)
        for start in range(0, len(image), ERASE_SIZE):
            block = image[start : start + ERASE_SIZE]
            bootloader.command(BEGIN_DOWNLOAD_WITH_ERASE, struct.pack("<II", start, len(block)))
            # erasing takes about as long as writing
            progress("flash", (start + len(block) / 2) / len(image))
            for i in range(0, len(block), MAX_PAYLOAD):
                bootloader.command(DOWNLOAD_DATA, block[i : i + MAX_PAYLOAD])
            progress("flash", (start + len(block)) / len(image))
        bootloader.command(START_APP)
    finally:
        bootloader.close()
