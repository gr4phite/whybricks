"""Things that all ways to install firmware have in common."""

from collections.abc import Callable

# called with "erase" or "flash" and a value from 0 to 1, if known
Progress = Callable[[str, float | None], None]


class NoDeviceError(Exception):
    """There is no hub in update mode."""


class DeviceMismatchError(Exception):
    """The firmware is for a different hub."""


class UnsupportedDeviceError(Exception):
    """We don't have firmware for this hardware."""


class HubReportedError(Exception):
    """The bootloader said that something went wrong."""


class UsbTransferError(Exception):
    """Something is wrong with the USB connection."""
