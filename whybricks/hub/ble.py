"""Bluetooth Low Energy: finding hubs, connecting and exchanging data."""

import asyncio
import logging
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import (
    BleakBluetoothNotAvailableError,
    BleakBluetoothNotAvailableReason,
    BleakCharacteristicNotFoundError,
    BleakError,
    BleakGATTProtocolError,
)

from whybricks.hub import protocol as pb
from whybricks.hub.guard import guard, make_lock
from whybricks.hub.transport import HubConnection, HubInUseError

logger = logging.getLogger(__name__)

CONNECT_ATTEMPTS = 3
CONNECT_TIMEOUT = 20
HANDSHAKE_TIMEOUT = 15
COMMAND_TIMEOUT = 10
DISCONNECT_TIMEOUT = 8

# Bluetooth stacks may filter duplicate advertisements for several seconds, so
# a hub has to be silent for much longer than that before it is really gone.
FORGET_AFTER = 25


class BluetoothUnavailableError(Exception):
    def __init__(self, message: str, powered_off: bool = False):
        super().__init__(message)
        self.powered_off = powered_off


class ConnectFailedError(Exception):
    """All attempts to connect failed."""


class MissingServiceError(Exception):
    def __init__(self, service: str, hub_name: str):
        super().__init__(f"{hub_name} does not have the {service} service")
        self.service = service
        self.hub_name = hub_name


@dataclass
class FoundHub:
    device: BLEDevice
    name: str
    pnp_id: pb.PnpId
    rssi: int | None
    last_seen: float
    # connected to this computer already, e.g. left over from a crashed app
    connected: bool = False

    @property
    def address(self) -> str:
        return self.device.address


def _is_transient(err: Exception) -> bool:
    """Errors that are worth another attempt."""
    if isinstance(err, BleakBluetoothNotAvailableError):
        return False
    return isinstance(err, (BleakError, TimeoutError, EOFError, OSError, pb.DisconnectedError))


class HubScanner:
    """Keeps a live list of nearby devices that advertise a service."""

    def __init__(self, service: str, on_change: Callable[[list[FoundHub]], None]):
        self._service = service
        self._on_change = on_change
        self._hubs: dict[str, FoundHub] = {}
        self._scanner: BleakScanner | None = None
        self._expire_task: asyncio.Task | None = None
        # stopping has to wait until it started, or it would never stop
        self._lock = asyncio.Lock()
        self._is_stopped = False

    async def start(self) -> None:
        async with self._lock:
            if not self._is_stopped:
                await self._start()

    async def _start(self) -> None:
        for hub in await _connected_hubs(self._service):
            self._hubs[hub.address] = hub

        self._scanner = BleakScanner(self._detected, service_uuids=[self._service])
        try:
            async with asyncio.timeout(10):
                await self._scanner.start()
        except BleakBluetoothNotAvailableError as e:
            self._scanner = None
            raise BluetoothUnavailableError(
                str(e), e.reason == BleakBluetoothNotAvailableReason.POWERED_OFF
            ) from e
        except (BleakError, OSError) as e:
            self._scanner = None
            raise BluetoothUnavailableError(str(e)) from e

        self._expire_task = asyncio.create_task(self._expire())
        self._changed()

    async def stop(self) -> None:
        """Always stop before connecting. Scanning makes connecting unreliable."""
        self._is_stopped = True
        async with self._lock:
            await self._stop()

    async def _stop(self) -> None:
        if self._expire_task:
            self._expire_task.cancel()
            self._expire_task = None
        if self._scanner:
            scanner, self._scanner = self._scanner, None
            try:
                async with asyncio.timeout(5):
                    await scanner.stop()
            except (BleakError, OSError, TimeoutError) as e:
                logger.warning("failed to stop scanning: %s", e)

    def _detected(self, device: BLEDevice, adv: AdvertisementData) -> None:
        previous = self._hubs.get(device.address)
        # the name and hub type are in the scan response, which may come later
        name = pb.clean_name(adv.local_name or (previous.name if previous else "") or device.name or "")
        pnp_data = adv.service_data.get(pb.PNP_ID)
        pnp_id = previous.pnp_id if previous else pb.PnpId()
        if pnp_data and len(pnp_data) >= 7:
            pnp_id = pb.PnpId.decode(pnp_data)

        self._hubs[device.address] = FoundHub(device, name, pnp_id, adv.rssi, time.monotonic())
        self._changed()

    async def _expire(self) -> None:
        while True:
            await asyncio.sleep(2)
            now = time.monotonic()
            gone = [a for a, h in self._hubs.items() if not h.connected and now - h.last_seen > FORGET_AFTER]
            for address in gone:
                del self._hubs[address]
            if gone:
                self._changed()

    def _changed(self) -> None:
        self._on_change(list(self._hubs.values()))


async def _connected_hubs(service: str) -> list[FoundHub]:
    """Finds hubs that BlueZ still holds a connection to.

    Connected hubs do not advertise, so without this, a hub that was in use
    when an app crashed could not be found until it is restarted.
    """
    if sys.platform != "linux":
        return []

    from whybricks.hub import bluez

    try:
        found = await bluez.get_devices()
    except Exception as e:
        logger.warning("could not list connected devices: %s", e)
        return []

    return [
        FoundHub(
            BLEDevice(props["Address"], props.get("Alias"), {"path": path, "props": props}),
            props.get("Name") or props.get("Alias") or "",
            pb.PnpId(),
            None,
            time.monotonic(),
            connected=True,
        )
        for path, props in found.items()
        if props.get("Connected") and service in props.get("UUIDs", [])
    ]


async def forget_and_find_again(address: str, service: str) -> BLEDevice | None:
    """Drops what the operating system remembers about a hub.

    BlueZ keeps the list of services from the last time, which is wrong after
    the firmware was updated.
    """
    if sys.platform != "linux":
        return None

    from whybricks.hub import bluez

    try:
        await bluez.remove_device(address)
        return await BleakScanner.find_device_by_address(address, 10, service_uuids=[service])
    except Exception as e:
        logger.warning("could not refresh %s: %s", address, e)
        return None


async def turn_on_bluetooth() -> None:
    from whybricks.hub import bluez

    await bluez.power_on()


class BleHubConnection(HubConnection):
    def __init__(self, device: BLEDevice, name: str):
        super().__init__()
        self._address = device.address
        self._lock = make_lock(device.address)
        self.info.name = pb.clean_name(name or device.name or "") or "Pybricks Hub"
        self._client = BleakClient(
            device, disconnected_callback=lambda _: self._handle_closed(), timeout=CONNECT_TIMEOUT
        )

    async def open(self) -> None:
        """Connects and learns how to talk to the hub."""
        if not self._lock.tryLock(0):
            raise HubInUseError(self.info.name)
        guard.watch(self._address)
        try:
            await self._client.connect()
            async with asyncio.timeout(HANDSHAKE_TIMEOUT):
                await self._handshake()
        except BaseException:
            await self.disconnect()
            raise

    async def _handshake(self) -> None:
        services = self._client.services
        if not services.get_service(pb.DEVICE_INFO_SERVICE):
            raise MissingServiceError("Device Information", self.info.name)
        if not services.get_service(pb.PYBRICKS_SERVICE):
            raise MissingServiceError("Pybricks", self.info.name)

        info = self.info
        info.firmware = (await self._read(pb.FIRMWARE_REVISION)).decode()
        info.profile = pb.parse_version((await self._read(pb.SOFTWARE_REVISION)).decode())
        info.pnp_id = pb.PnpId.decode(await self._read(pb.PNP_ID))
        info.hub_type = info.pnp_id.hub_type

        if info.profile >= (1, 2, 0):
            info.set_capabilities(await self._read(pb.PYBRICKS_CAPABILITIES))
        else:
            info.infer_capabilities()

        if info.uses_nus and not services.get_service(pb.NUS_SERVICE):
            raise MissingServiceError("Nordic UART", info.name)

    async def _read(self, uuid: str) -> bytes:
        return bytes(await self._guard(self._client.read_gatt_char(uuid), COMMAND_TIMEOUT))

    async def start(self) -> None:
        if self.info.uses_nus:
            await self._guard(
                self._client.start_notify(pb.NUS_TX, lambda _, data: self.on_uart(bytes(data))),
                COMMAND_TIMEOUT,
            )
        await self._guard(
            self._client.start_notify(pb.PYBRICKS_COMMAND_EVENT, lambda _, data: self.on_event(bytes(data))),
            COMMAND_TIMEOUT,
        )

    async def write_command(self, data: bytes) -> None:
        # only one GATT operation can be in progress at a time
        async with self._write_lock:
            try:
                await self._guard(
                    self._client.write_gatt_char(pb.PYBRICKS_COMMAND_EVENT, data, response=True),
                    COMMAND_TIMEOUT,
                )
            except BleakGATTProtocolError as e:
                raise pb.CommandError(e.args[0]) from e
            except BleakError as e:
                raise self._explain(e) from e

    async def write_command_without_reply(self, data: bytes) -> None:
        async with self._write_lock:
            try:
                await self._guard(
                    self._client.write_gatt_char(pb.PYBRICKS_COMMAND_EVENT, data, response=False),
                    COMMAND_TIMEOUT,
                )
            except BleakError as e:
                raise self._explain(e) from e

    async def write_uart(self, data: bytes) -> None:
        async with self._write_lock:
            try:
                await self._guard(
                    self._client.write_gatt_char(pb.NUS_RX, data, response=False), COMMAND_TIMEOUT
                )
            except BleakError as e:
                raise self._explain(e) from e

    async def check(self) -> None:
        async with self._write_lock:
            try:
                await self._read(pb.SOFTWARE_REVISION)
            except BleakError as e:
                raise self._explain(e) from e

    def _explain(self, err: BleakError) -> Exception:
        return err if self._client.is_connected else pb.DisconnectedError()

    async def disconnect(self) -> None:
        try:
            async with asyncio.timeout(DISCONNECT_TIMEOUT):
                await self._client.disconnect()
        except (BleakError, OSError, EOFError, TimeoutError) as e:
            logger.warning("disconnecting was not clean: %s", e)
        finally:
            try:
                await self._make_sure()
            finally:
                self._handle_closed()

    async def _make_sure(self) -> None:
        """BlueZ can still have a connection that bleak gave up on, and then nobody else finds the hub."""
        if sys.platform != "linux" or not self._lock.isLocked():
            return

        from whybricks.hub import bluez

        try:
            async with asyncio.timeout(3):
                await bluez.disconnect_device(self._address)
        except Exception as e:
            logger.warning("the hub could still be connected: %r", e)

    def _handle_closed(self) -> None:
        if self._lock.isLocked():
            self._lock.unlock()
            guard.forget()
        super()._handle_closed()


async def connect(hub: FoundHub, on_attempt: Callable[[int], None] = lambda n: None) -> BleHubConnection:
    """Connects to a hub, trying again when the radio lets us down."""
    device = hub.device
    refreshed = False
    attempt = 1

    while True:
        on_attempt(attempt)
        logger.info("connecting to %s (attempt %d)", device, attempt)
        connection = BleHubConnection(device, hub.name)
        try:
            await connection.open()
            return connection
        except (MissingServiceError, BleakCharacteristicNotFoundError) as e:
            logger.warning("unexpected services on %s: %s", device, e)
            fresh = None
            if not refreshed:
                refreshed = True
                fresh = await forget_and_find_again(device.address, pb.PYBRICKS_SERVICE)
            if fresh is None:
                if isinstance(e, MissingServiceError):
                    raise
                raise MissingServiceError("Pybricks", hub.name) from e
            device = fresh
        except Exception as e:
            if not _is_transient(e):
                raise
            logger.warning("failed to connect to %s: %r", device, e)
            if attempt >= CONNECT_ATTEMPTS:
                raise ConnectFailedError(str(e) or type(e).__name__) from e
            attempt += 1
            await asyncio.sleep(1)
