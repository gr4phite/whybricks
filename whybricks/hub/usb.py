"""USB: finding hubs, connecting and exchanging data.

Hubs show up as a serial port that carries the same commands and events as
Bluetooth.
"""

import asyncio
import errno
import logging
import struct
import threading
from dataclasses import dataclass

import serial
from serial.tools import list_ports

from whybricks.hub import protocol as pb
from whybricks.hub.cobs import Decoder, encode
from whybricks.hub.transport import HubConnection, HubInUseError

logger = logging.getLogger(__name__)

LEGO_VID = 0x0694


class ProductId:
    EV3 = 0x0005
    EV3_BOOTLOADER = 0x0006
    PRIME_BOOTLOADER = 0x0008
    PRIME = 0x0009
    ESSENTIAL_BOOTLOADER = 0x000C
    ESSENTIAL = 0x000D
    INVENTOR = 0x0010
    INVENTOR_BOOTLOADER = 0x0011


HUB_TYPES = {
    ProductId.EV3: ("EV3", pb.HubKind.EV3),
    ProductId.PRIME: ("Prime hub", pb.HubKind.PRIME),
    ProductId.INVENTOR: ("Inventor hub", pb.HubKind.PRIME),
    ProductId.ESSENTIAL: ("Essential hub", pb.HubKind.ESSENTIAL),
}

READ_SERVICE_GATT = 1
READ_SERVICE_PYBRICKS = 2

IN_RESPONSE = 1
IN_EVENT = 2
IN_READ_REPLY = 3
OUT_SUBSCRIBE = 1
OUT_COMMAND = 2
OUT_READ = 3

RESPONSE_TIMEOUT = 3


class AccessDeniedError(Exception):
    """The operating system does not let us use the device."""


class AlreadyInUseError(HubInUseError):
    """Another app is using the device."""


class NotPybricksError(Exception):
    """The hub does not answer, so it probably runs other firmware."""


@dataclass(frozen=True)
class UsbHub:
    port: str
    product_id: int
    serial_number: str

    @property
    def hub_type(self) -> str:
        return HUB_TYPES[self.product_id][0]

    @property
    def kind(self) -> pb.HubKind:
        return HUB_TYPES[self.product_id][1]


def find_hubs() -> list[UsbHub]:
    return [
        UsbHub(p.device, p.pid, p.serial_number or "")
        for p in list_ports.comports()
        if p.vid == LEGO_VID and p.pid in HUB_TYPES
    ]


def _translate_error(err: OSError) -> Exception:
    # pyserial does not always fill in the error number
    text = str(err)
    if err.errno == errno.EACCES or "Permission denied" in text or "PermissionError" in text:
        return AccessDeniedError(text)
    if err.errno == errno.EBUSY or "exclusively lock" in text:
        return AlreadyInUseError(text)
    return pb.DisconnectedError()


class UsbHubConnection(HubConnection):
    def __init__(self, hub: UsbHub):
        super().__init__()
        self._hub = hub
        self._loop = asyncio.get_running_loop()
        self._port: serial.Serial | None = None
        self._reader: threading.Thread | None = None
        self._stop = threading.Event()
        self._tag = 0
        self._pending: dict[object, asyncio.Future] = {}

    async def open(self) -> None:
        try:
            try:
                self._port = await asyncio.to_thread(
                    serial.Serial, self._hub.port, 115200, timeout=0.2, write_timeout=2, exclusive=True
                )
            except OSError as e:
                raise _translate_error(e) from e
            self._reader = threading.Thread(target=self._read_loop, name="usb-read", daemon=True)
            self._reader.start()
            await self._handshake()
        except BaseException:
            await self.disconnect()
            raise

    async def _handshake(self) -> None:
        # Whoever had the port open before may have left half a message
        await self._write(b"\x02")
        info = self.info
        try:
            info.profile = pb.parse_version((await self._read(pb.SOFTWARE_REVISION)).decode())
        except TimeoutError as e:
            raise NotPybricksError(self._hub.port) from e
        info.firmware = (await self._read(pb.FIRMWARE_REVISION)).decode()
        info.name = pb.clean_name((await self._read(pb.DEVICE_NAME)).decode()) or "Pybricks Hub"
        info.pnp_id = pb.PnpId.decode(await self._read(pb.PNP_ID))
        info.hub_type = info.pnp_id.hub_type or self._hub.hub_type
        info.set_capabilities(await self._read(pb.PYBRICKS_CAPABILITIES))

    async def _read(self, uuid: str) -> bytes:
        service = READ_SERVICE_PYBRICKS if uuid.startswith("c5f5") else READ_SERVICE_GATT
        selector = struct.pack("<BH", service, int(uuid[4:8], 16))
        async with self._write_lock:
            return await self._request(selector, bytes([OUT_READ]) + selector, 1.5)

    async def _request(self, key: object, message: bytes, timeout: float):
        reply = self._loop.create_future()
        self._pending[key] = reply
        try:
            await self._write(encode(message))
            return await self._guard(reply, timeout)
        finally:
            del self._pending[key]

    async def _write(self, data: bytes) -> None:
        if not self.is_connected:
            raise pb.DisconnectedError
        try:
            await asyncio.to_thread(self._port.write, data)
        except serial.SerialTimeoutException as e:
            raise TimeoutError("the hub took too long to respond") from e
        except OSError as e:
            raise pb.DisconnectedError from e

    async def start(self) -> None:
        # the hub answers this with a status report, not with a response
        async with self._write_lock:
            await self._write(encode(bytes([OUT_SUBSCRIBE, 1])))

    def _read_loop(self) -> None:
        decoder = Decoder()
        while not self._stop.is_set():
            try:
                data = self._port.read(max(1, self._port.in_waiting))
            except (OSError, TypeError) as e:
                logger.info("USB hub is gone: %s", e)
                break
            for message in decoder.feed(data):
                self._loop.call_soon_threadsafe(self._received, message)
        self._port.close()
        self._loop.call_soon_threadsafe(self._handle_closed)

    def _received(self, message: bytes) -> None:
        if message[0] == IN_EVENT:
            self.on_event(message[1:])
        elif message[0] == IN_RESPONSE and len(message) >= 6:
            self._reply(message[1], struct.unpack_from("<I", message, 2)[0])
        elif message[0] == IN_READ_REPLY and len(message) >= 4:
            self._reply(message[1:4], message[4:])
        else:
            logger.warning("unknown USB message: %s", message.hex())

    def _reply(self, key: object, value: object) -> None:
        pending = self._pending.get(key)
        if pending and not pending.done():
            pending.set_result(value)

    async def write_command(self, data: bytes) -> None:
        async with self._write_lock:
            self._tag = (self._tag + 1) & 0xFF
            message = bytes([OUT_COMMAND, self._tag]) + data
            status = await self._request(self._tag, message, RESPONSE_TIMEOUT)
        if status:
            raise pb.CommandError(status)

    async def write_command_without_reply(self, data: bytes) -> None:
        async with self._write_lock:
            self._tag = (self._tag + 1) & 0xFF
            await self._write(encode(bytes([OUT_COMMAND, self._tag]) + data))

    async def check(self) -> None:
        await self._read(pb.SOFTWARE_REVISION)

    async def disconnect(self) -> None:
        if self._reader:
            self._stop.set()
            # closing the port ends the subscription
            await asyncio.to_thread(self._reader.join, 2)
        self._handle_closed()


async def connect(hub: UsbHub) -> UsbHubConnection:
    # access rules can take a moment to apply after a hub is plugged in
    for attempt in range(5):
        connection = UsbHubConnection(hub)
        try:
            await connection.open()
            return connection
        except AccessDeniedError:
            if attempt == 4:
                raise
            await asyncio.sleep(0.2)
    raise AssertionError("unreachable")
