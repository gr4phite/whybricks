"""Installs firmware on SPIKE hubs over USB with DfuSe.

DfuSe is the ST extension to the USB DFU protocol, see application note AN3156.
"""

import errno
import logging
import re
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass

import usb.core
import usb.util

from whybricks.constants import VENDOR
from whybricks.hub.flash import NoDeviceError, Progress, UnsupportedDeviceError, UsbTransferError
from whybricks.hub.protocol import HubKind
from whybricks.hub.usb import LEGO_VID, AccessDeniedError, AlreadyInUseError, ProductId

logger = logging.getLogger(__name__)

BOOTLOADERS = {
    HubKind.PRIME: (ProductId.PRIME_BOOTLOADER, ProductId.INVENTOR_BOOTLOADER),
    HubKind.ESSENTIAL: (ProductId.ESSENTIAL_BOOTLOADER,),
}

FLASH_START = 0x08000000
AFTER_32K = 0x08008000
AFTER_64K = 0x08010000

DNLOAD, GETSTATUS, CLRSTATUS, ABORT = 1, 3, 4, 6
SET_ADDRESS, ERASE = 0x21, 0x41
STATE_DNBUSY, STATE_DNLOAD_IDLE, STATE_IDLE, STATE_MANIFEST, STATE_ERROR = 4, 5, 2, 7, 10
MANIFEST_STATES = (6, 7, 8)


@dataclass(frozen=True)
class Segment:
    start: int
    sector_size: int
    count: int
    erasable: bool

    @property
    def end(self) -> int:
        return self.start + self.sector_size * self.count


def parse_memory_map(name: str) -> list[Segment]:
    """Parses e.g. @Internal Flash  /0x08000000/04*016Ka,01*064Kg,07*128Kg"""
    segments = []
    for start, sectors in re.findall(r"/\s*(0x[0-9a-fA-F]+)\s*/\s*([^/]+)", name):
        address = int(start, 16)
        for count, size, unit, kind in re.findall(r"(\d+)\*(\d+)([ BKM])([a-g])", sectors):
            sector_size = int(size) * {" ": 1, "B": 1, "K": 1024, "M": 1024**2}[unit]
            segment = Segment(address, sector_size, int(count), bool((ord(kind) - ord("a") + 1) & 2))
            segments.append(segment)
            address = segment.end
    return segments


# (operation, address, data or size, share of the total time)
Step = tuple[str, int, bytes | int, float]


def identify(product_id: int, version: int, memory_map: str) -> str | None:
    """Finds out which bootloader we are talking to."""
    if product_id == ProductId.ESSENTIAL_BOOTLOADER:
        return "essential_hub"
    if version == 0x0100:
        return "prime_hub"
    if version == 0x0300:
        # second bootloader that is part of the firmware on the first hardware revision
        if "064Kg" in memory_map and "128Kg" in memory_map:
            return "prime_hub_f4"
        # hardware revision from 2026
        if "08Kg" in memory_map:
            return "prime_hub_h5"
    return None


def make_plan(bootloader: str, images: dict[str, bytes]) -> list[Step]:
    """Decides what to write where.

    What the bootloader checks to see if there is a valid firmware is written
    last. If the update is interrupted, the hub stays in update mode.
    """

    def simple(image: bytes) -> list[Step]:
        return [("erase", AFTER_32K, len(image), 0.4), ("write", AFTER_32K, image, 0.6)]

    if bootloader == "essential_hub" and set(images) == {"essential_hub"}:
        return simple(images["essential_hub"])

    if bootloader == "prime_hub_h5" and "prime_hub_h5" in images:
        image = images["prime_hub_h5"]
        if len(image) < 16384 or image[612] >= 15:
            raise UnsupportedDeviceError
        vectors, page = 8192, 16
        split = 608
        return [
            ("erase", AFTER_64K, vectors, 0),
            ("write", AFTER_64K + split, image[split : split + page], 0),
            ("erase", AFTER_64K + vectors, len(image) - vectors, 0.1),
            ("write", AFTER_64K + split + page, image[split + page :], 0.9),
            ("write", AFTER_64K + page, image[page:split], 0),
            ("write", AFTER_64K, image[:page], 0),
        ]

    # firmware before v4.1 has no variants
    if bootloader == "prime_hub" and set(images) == {"prime_hub"}:
        return simple(images["prime_hub"])

    if bootloader in ("prime_hub", "prime_hub_f4") and "prime_hub_f4" in images:
        image = images["prime_hub_f4"]
        if image[496] >= 15:
            raise UnsupportedDeviceError
        if bootloader == "prime_hub_f4":
            return [
                ("erase", AFTER_64K, len(image), 0.4),
                ("write", AFTER_64K + 4, image[4:], 0.6),
                ("write", AFTER_64K, image[:4], 0),
            ]
        mboot = (VENDOR / "firmware" / "mboot.bin").read_bytes()
        if len(mboot) != 32768:
            raise ValueError("mboot.bin has the wrong size")
        return [
            ("erase", AFTER_32K, len(mboot) + len(image), 0.4),
            ("write", AFTER_32K, mboot, 0.1),
            ("write", AFTER_64K + 4, image[4:], 0.5),
            ("write", AFTER_64K, image[:4], 0),
        ]

    raise UnsupportedDeviceError


class DfuDevice:
    def __init__(self, device: "usb.core.Device"):
        self._device = device
        self._interface = usb.util.find_descriptor(
            device.get_active_configuration(),
            bInterfaceClass=0xFE,
            bInterfaceSubClass=1,
            bAlternateSetting=0,
        )
        if self._interface is None:
            raise UnsupportedDeviceError
        usb.util.claim_interface(device, self._interface)
        self.memory_map = usb.util.get_string(device, self._interface.iInterface) or ""
        self._segments = parse_memory_map(self.memory_map)
        self._transfer_size = self._get_transfer_size()

    def _get_transfer_size(self) -> int:
        extra = bytes(self._interface.extra_descriptors)
        while len(extra) >= 2 and extra[0]:
            if extra[1] == 0x21 and extra[0] >= 7:
                return struct.unpack_from("<H", extra, 5)[0]
            extra = extra[extra[0] :]
        return 1024

    def _out(self, request: int, value: int = 0, data: bytes = b"") -> None:
        index = self._interface.bInterfaceNumber
        self._device.ctrl_transfer(0x21, request, value, index, data, 5000)

    def _status(self) -> tuple[int, int]:
        index = self._interface.bInterfaceNumber
        data = bytes(self._device.ctrl_transfer(0xA1, GETSTATUS, 0, index, 6, 5000))
        delay = data[1] | data[2] << 8 | data[3] << 16
        time.sleep(delay / 1000)
        return data[0], data[4]

    def _finish(self) -> None:
        while True:
            status, state = self._status()
            if status or state == STATE_ERROR:
                raise UsbTransferError(f"DFU error: status {status}, state {state}")
            if state != STATE_DNBUSY:
                return

    def reset(self) -> None:
        """Gets back to a known state after an earlier attempt failed."""
        _, state = self._status()
        if state == STATE_ERROR:
            self._out(CLRSTATUS)
        elif state != STATE_IDLE:
            self._out(ABORT)

    def _command(self, command: int, address: int) -> None:
        self._out(DNLOAD, 0, struct.pack("<BI", command, address))
        self._finish()

    def _segment(self, address: int) -> Segment:
        for segment in self._segments:
            if segment.start <= address < segment.end:
                return segment
        raise UnsupportedDeviceError(f"0x{address:08x} is not in the memory map")

    def check(self, plan: list[Step]) -> None:
        """Makes sure that a plan fits the hub before touching anything."""
        for operation, address, data, _ in plan:
            size = data if operation == "erase" else len(data)
            segment = self._segment(address)
            self._segment(address + size - 1)
            if operation == "erase":
                if not segment.erasable or (address - segment.start) % segment.sector_size:
                    raise UnsupportedDeviceError(f"can't erase at 0x{address:08x}")

    def erase(self, start: int, size: int, progress: Callable[[float], None]) -> None:
        address = start
        while address < start + size:
            segment = self._segment(address)
            self._command(ERASE, address)
            address += segment.sector_size
            progress(min(1, (address - start) / size))

    def write(self, start: int, data: bytes, progress: Callable[[float], None]) -> None:
        for offset in range(0, len(data), self._transfer_size):
            chunk = data[offset : offset + self._transfer_size]
            self._command(SET_ADDRESS, start + offset)
            self._out(DNLOAD, 2, chunk)
            self._finish()
            progress((offset + len(chunk)) / len(data))

    def leave(self) -> None:
        """Starts the firmware. The hub disconnects."""
        self._command(SET_ADDRESS, FLASH_START)
        self._out(DNLOAD, 0)
        try:
            self._status()
        except usb.core.USBError as e:
            logger.debug("hub restarted: %s", e)

    def close(self) -> None:
        try:
            usb.util.dispose_resources(self._device)
        except usb.core.USBError:
            pass


def find_device(kind: HubKind) -> "usb.core.Device | None":
    products = BOOTLOADERS[kind]
    try:
        return usb.core.find(custom_match=lambda d: d.idVendor == LEGO_VID and d.idProduct in products)
    except usb.core.NoBackendError as e:
        raise UsbTransferError("libusb is not installed") from e


def wait_for_device(kind: HubKind, timeout: float) -> "usb.core.Device":
    deadline = time.monotonic() + timeout
    while not (device := find_device(kind)):
        if time.monotonic() > deadline:
            raise NoDeviceError
        time.sleep(0.25)
    return device


def _run(device: "usb.core.Device", make: Callable[[str], list[Step]], progress: Progress) -> None:
    dfu = None
    try:
        for attempt in range(5):
            try:
                dfu = DfuDevice(device)
                break
            except usb.core.USBError as e:
                # access rules can take a moment to apply
                if e.errno != errno.EACCES or attempt == 4:
                    raise
                time.sleep(0.2)
        bootloader = identify(device.idProduct, device.bcdDevice, dfu.memory_map)
        logger.info("found %s bootloader: %s", bootloader, dfu.memory_map)
        if bootloader is None:
            raise UnsupportedDeviceError
        plan = make(bootloader)
        dfu.check(plan)
        dfu.reset()

        total = sum(step[3] for step in plan)
        done = 0.0
        progress("flash", 0)
        for operation, address, data, share in plan:

            def report(part: float, done: float = done, share: float = share) -> None:
                progress("flash", (done + part * share) / total)

            if operation == "erase":
                dfu.erase(address, data, report)
            else:
                dfu.write(address, data, report)
            done += share
        dfu.leave()
        progress("flash", 1)
    except usb.core.USBError as e:
        if e.errno == errno.EACCES:
            raise AccessDeniedError(str(e)) from e
        if e.errno == errno.EBUSY:
            raise AlreadyInUseError(str(e)) from e
        raise UsbTransferError(str(e)) from e
    finally:
        if dfu:
            dfu.close()


def flash(kind: HubKind, images: dict[str, bytes], progress: Progress, wait: float = 0) -> None:
    """Installs firmware. Blocks, so don't call this on the asyncio thread."""
    _run(wait_for_device(kind, wait), lambda bootloader: make_plan(bootloader, images), progress)


def restore(kind: HubKind, image: bytes, progress: Progress) -> None:
    """Installs official firmware."""

    def make(bootloader: str) -> list[Step]:
        # the official firmware that we have predates the newer bootloaders
        if bootloader not in ("essential_hub", "prime_hub"):
            raise UnsupportedDeviceError
        return [("erase", AFTER_32K, len(image), 0.4), ("write", AFTER_32K, image, 0.6)]

    _run(wait_for_device(kind, 0), make, progress)
