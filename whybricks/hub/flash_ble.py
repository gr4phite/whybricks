"""Installs firmware on Powered Up hubs over Bluetooth Low Energy.

https://lego.github.io/lego-ble-wireless-protocol-docs/index.html#lego-hub-boot-loader-service
"""

import asyncio
import logging
import struct
import sys
from collections.abc import Callable
from functools import reduce
from operator import xor

from bleak import BleakClient
from bleak.exc import BleakError

from whybricks.hub.ble import CONNECT_TIMEOUT, DISCONNECT_TIMEOUT, FoundHub, MissingServiceError
from whybricks.hub.firmware import Firmware
from whybricks.hub.flash import DeviceMismatchError, HubReportedError, Progress
from whybricks.hub.protocol import DisconnectedError, HubKind

logger = logging.getLogger(__name__)

BOOTLOADER_SERVICE = "00001625-1212-efde-1623-785feabcd123"
BOOTLOADER_CHAR = "00001626-1212-efde-1623-785feabcd123"

ERASE_FLASH = 0x11
PROGRAM_FLASH = 0x22
START_APP = 0x33
INIT_LOADER = 0x44
GET_INFO = 0x55
GET_CHECKSUM = 0x66
ERROR = 0x05

# Hubs say that they can take more, but then they lock up.
PAYLOAD_SIZE = {HubKind.MOVE: 14, HubKind.CITY: 32, HubKind.TECHNIC: 32}

# How many packets the hub can queue is not known, so ask it for a response
# every now and then to avoid overrunning it.
PACKETS_BETWEEN_CHECKSUMS = 8


class _Bootloader:
    def __init__(self, hub: FoundHub):
        self._closed = asyncio.Event()
        self._replies: asyncio.Queue[bytes] = asyncio.Queue()
        self._client = BleakClient(
            hub.device, disconnected_callback=lambda _: self._closed.set(), timeout=CONNECT_TIMEOUT
        )

    async def __aenter__(self) -> "_Bootloader":
        # The bootloader turns off soon after, so there is time for only one
        # more attempt.
        for attempt in range(2):
            try:
                await self._client.connect()
                break
            except (BleakError, TimeoutError, OSError, EOFError):
                if attempt:
                    raise
                await asyncio.sleep(1)
        self._closed.clear()
        try:
            if not self._client.services.get_characteristic(BOOTLOADER_CHAR):
                raise MissingServiceError("LEGO Bootloader", "LEGO Bootloader")
            await self._client.start_notify(
                BOOTLOADER_CHAR, lambda _, data: self._replies.put_nowait(bytes(data))
            )
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def __aexit__(self, *_: object) -> None:
        try:
            async with asyncio.timeout(DISCONNECT_TIMEOUT):
                await self._client.disconnect()
        except (BleakError, OSError, EOFError, TimeoutError) as e:
            logger.debug("disconnecting was not clean: %s", e)

    async def send(self, command: int, payload: bytes = b"", response: bool = True) -> None:
        if self._closed.is_set():
            raise DisconnectedError
        try:
            async with asyncio.timeout(10):
                await self._client.write_gatt_char(
                    BOOTLOADER_CHAR, bytes([command]) + payload, response=response
                )
        except BleakError as e:
            raise DisconnectedError if self._closed.is_set() else e from e

    async def receive(self, command: int, layout: str, timeout: float) -> tuple:
        closed = asyncio.ensure_future(self._closed.wait())
        reply = None
        try:
            async with asyncio.timeout(timeout):
                while True:
                    reply = asyncio.ensure_future(self._replies.get())
                    await asyncio.wait({reply, closed}, return_when=asyncio.FIRST_COMPLETED)
                    if not reply.done():
                        raise DisconnectedError
                    data = reply.result()
                    if data[0] == command:
                        return struct.unpack_from(layout, data, 1)
                    if data[0] == ERROR:
                        raise HubReportedError(f"unknown command: {data.hex()}")
                    # late reply to an earlier command
                    logger.warning("ignoring bootloader message: %s", data.hex())
        finally:
            closed.cancel()
            # otherwise it would take the reply to the next command
            if reply:
                reply.cancel()


async def flash(
    hub: FoundHub, firmware: Firmware, hub_name: str, progress: Progress, started: Callable[[], None]
) -> None:
    """Installs firmware.

    Args:
        started: Called when the hub no longer needs its button to be held.
    """
    (image,) = (await asyncio.to_thread(firmware.build, hub_name)).values()

    async with _Bootloader(hub) as bootloader:
        await bootloader.send(GET_INFO)
        _version, start_address, _end, kind = await bootloader.receive(GET_INFO, "<IIIB", 5)
        if kind != firmware.kind:
            raise DeviceMismatchError

        progress("erase", None)
        started()

        # The City hub responds to every write, even if it should not, which
        # makes BlueZ and macOS disconnect. Other hubs respond only after
        # erasing, which can be too late.
        await bootloader.send(ERASE_FLASH, response=kind == HubKind.CITY and sys.platform != "win32")
        try:
            (result,) = await bootloader.receive(ERASE_FLASH, "<B", 5)
            if result:
                raise HubReportedError("could not erase")
        except TimeoutError:
            # The reply sometimes gets stuck until the next command. If there
            # is a real problem, then that one fails too.
            logger.warning("no reply to erase command, continuing anyway")

        await bootloader.send(INIT_LOADER, struct.pack("<I", len(image)))
        (result,) = await bootloader.receive(INIT_LOADER, "<B", 5)
        if result:
            raise HubReportedError("could not prepare the update")

        size = PAYLOAD_SIZE[kind]
        checksum = 0xFF
        for count, offset in enumerate(range(0, len(image), size), 1):
            payload = image[offset : offset + size]
            checksum = reduce(xor, payload, checksum)
            header = struct.pack("<BI", len(payload) + 4, start_address + offset)
            await bootloader.send(PROGRAM_FLASH, header + payload, response=False)
            progress("flash", offset / len(image))

            # the hub replies to the last packet by itself
            is_last = offset + size >= len(image)
            if count % PACKETS_BETWEEN_CHECKSUMS == 0 and not is_last:
                await bootloader.send(GET_CHECKSUM)
                (actual,) = await bootloader.receive(GET_CHECKSUM, "<B", 5)
                if actual != checksum:
                    raise HubReportedError("checksum mismatch")

        actual, written = await bootloader.receive(PROGRAM_FLASH, "<BI", 5)
        if written != len(image) or actual != checksum:
            raise HubReportedError("checksum mismatch")

        progress("flash", 1)
        await bootloader.send(START_APP, response=False)
