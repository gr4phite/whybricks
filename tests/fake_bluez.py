"""A stand-in for bluetoothd with a virtual Pybricks hub.

It speaks the BlueZ D-Bus API on a private bus, so that tests exercise
everything from the session down to the D-Bus messages that bleak sends.
"""

import asyncio
import shutil
import struct
import subprocess
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path

try:
    from dbus_fast import Message, MessageType, Variant
    from dbus_fast.aio import MessageBus
except ImportError:
    # only Linux has it, and the tests with this hub skip themselves elsewhere
    Message = MessageType = Variant = MessageBus = None

from whybricks.hub import flash_ble
from whybricks.hub import protocol as pb

ADAPTER = "/org/bluez/hci0"
OBJECT_MANAGER = "org.freedesktop.DBus.ObjectManager"
PROPERTIES = "org.freedesktop.DBus.Properties"
CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><listen>unix:tmpdir=/tmp</listen><policy context="default">
<allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/>
</policy></busconfig>"""


class DBusError(Exception):
    def __init__(self, name: str, text: str = ""):
        self.name = name
        self.text = text


def failed(text: str) -> DBusError:
    return DBusError("org.bluez.Error.Failed", text)


def att_error(code: int) -> DBusError:
    return failed(f"Operation failed with ATT error: 0x{code:02x}")


Program = Callable[["FakeHub"], Awaitable[None]]


async def hello(hub: "FakeHub") -> None:
    hub.print("hello\r\n")


async def forever(hub: "FakeHub") -> None:
    hub.print("started\r\n")
    await asyncio.sleep(3600)


async def echo(hub: "FakeHub") -> None:
    while True:
        hub.print(await hub.read_stdin())


class FakeHub:
    """Behaves like firmware v4.1.3 unless told otherwise."""

    service = pb.PYBRICKS_SERVICE

    def __init__(self, bluez: "FakeBlueZ", address: str = "AA:BB:CC:DD:EE:01", name: str = "Rover"):
        self.bluez = bluez
        self.address = address
        self.name = name
        self.path = f"{ADAPTER}/dev_{address.replace(':', '_')}"

        self.firmware = "4.1.3"
        self.profile = "1.7.0"
        self.max_write_size = 158
        self.max_program_size = 100_000
        self.capabilities = pb.Capability.HAS_REPL | pb.Capability.MULTI_MPY6 | 1 << 5
        self.stdin_size = 32
        self.pnp_id = struct.pack("<BHHH", 1, pb.LEGO_COMPANY_ID, pb.HubKind.PRIME, 0)

        self.program: Program = hello
        self.commands: list[bytes] = []
        self.memory = bytearray()
        self.program_size = 0
        self.reads = 0
        self.advertising = True
        self.connected = False
        self.notifying: set[str] = set()
        self.stdin = b""
        self.stdin_changed = asyncio.Event()
        self.flags = 0
        self.last_status = b""
        self.task: asyncio.Task | None = None

        # faults
        self.connect_errors: list[str] = []
        self.hang_on_connect = 0
        self.disconnect_after_commands: int | None = None
        self.ignore_commands = False
        self.stale_services = False
        self.drop_status = False
        # still connected as far as BlueZ knows, but there is no answer
        self.is_silent = False

    # what BlueZ knows about the device

    def device_props(self) -> dict[str, Variant]:
        return {
            "Address": Variant("s", self.address),
            "AddressType": Variant("s", "public"),
            "Alias": Variant("s", self.name),
            "Name": Variant("s", self.name),
            "Adapter": Variant("o", ADAPTER),
            "UUIDs": Variant("as", [self.service]),
            "ServiceData": Variant("a{sv}", {pb.PNP_ID: Variant("ay", self.pnp_id)}),
            "RSSI": Variant("n", -50),
            "Connected": Variant("b", self.connected),
            "Paired": Variant("b", False),
            "ServicesResolved": Variant("b", self.connected),
        }

    def gatt(self) -> dict[str, dict]:
        services = {
            pb.DEVICE_INFO_SERVICE: {
                pb.FIRMWARE_REVISION: ["read"],
                pb.SOFTWARE_REVISION: ["read"],
                pb.PNP_ID: ["read"],
            },
            pb.PYBRICKS_SERVICE: {
                pb.PYBRICKS_COMMAND_EVENT: ["write", "write-without-response", "notify"],
                pb.PYBRICKS_CAPABILITIES: ["read"],
            },
        }
        if pb.parse_version(self.profile) < (1, 5, 0):
            services[pb.NUS_SERVICE] = {pb.NUS_RX: ["write"], pb.NUS_TX: ["notify"]}
        if self.stale_services:
            del services[pb.PYBRICKS_SERVICE]
        return services

    def gatt_objects(self) -> dict[str, dict]:
        objects = {}
        handle = 1
        for service, chars in self.gatt().items():
            service_path = f"{self.path}/service{handle:04x}"
            objects[service_path] = {
                "org.bluez.GattService1": {
                    "UUID": Variant("s", service),
                    "Device": Variant("o", self.path),
                    "Primary": Variant("b", True),
                }
            }
            for char, flags in chars.items():
                handle += 1
                objects[f"{service_path}/char{handle:04x}"] = {
                    "org.bluez.GattCharacteristic1": {
                        "UUID": Variant("s", char),
                        "Service": Variant("o", service_path),
                        "Flags": Variant("as", flags),
                        "Notifying": Variant("b", False),
                        "MTU": Variant("q", 161),
                        "Value": Variant("ay", b""),
                    }
                }
            handle += 1
        return objects

    def char_path(self, uuid: str) -> str:
        for path, interfaces in self.gatt_objects().items():
            props = interfaces.get("org.bluez.GattCharacteristic1")
            if props and props["UUID"].value == uuid:
                return path
        raise KeyError(uuid)

    # connection

    async def connect(self) -> None:
        if self.connect_errors:
            error = self.connect_errors.pop(0)
            if error == "le-connection-abort-by-local":
                self.bluez.changed(self.path, "org.bluez.Device1", {"Connected": Variant("b", True)})
                await asyncio.sleep(0.05)
                self.bluez.changed(self.path, "org.bluez.Device1", {"Connected": Variant("b", False)})
            raise failed(error)
        if self.hang_on_connect:
            self.hang_on_connect -= 1
            await asyncio.sleep(3600)
        self.connected = True
        self.advertising = False
        for path, interfaces in self.gatt_objects().items():
            self.bluez.add(path, interfaces)
        self.bluez.changed(self.path, "org.bluez.Device1", {"Connected": Variant("b", True)})
        self.bluez.changed(self.path, "org.bluez.Device1", {"ServicesResolved": Variant("b", True)})

    def disconnect(self) -> None:
        if not self.connected:
            return
        self.connected = False
        self.advertising = True
        self.notifying.clear()
        self.last_status = b""
        for path in self.gatt_objects():
            self.bluez.remove(path)
        self.bluez.changed(
            self.path,
            "org.bluez.Device1",
            {"ServicesResolved": Variant("b", False), "Connected": Variant("b", False)},
        )

    def notify(self, uuid: str, data: bytes) -> None:
        if self.connected and uuid in self.notifying:
            self.bluez.changed(
                self.char_path(uuid), "org.bluez.GattCharacteristic1", {"Value": Variant("ay", data)}
            )

    def did_start_notify(self, uuid: str) -> None:
        if uuid == pb.PYBRICKS_COMMAND_EVENT:
            self.send_status()

    def send_status(self) -> None:
        status = struct.pack("<BIBB", pb.Event.STATUS_REPORT, self.flags, 0, 0)
        # like the firmware, never repeat a status
        if status != self.last_status and not self.drop_status:
            self.last_status = status
            self.notify(pb.PYBRICKS_COMMAND_EVENT, status)

    def read(self, uuid: str) -> bytes:
        self.reads += 1
        return {
            pb.FIRMWARE_REVISION: self.firmware.encode(),
            pb.SOFTWARE_REVISION: self.profile.encode(),
            pb.PNP_ID: self.pnp_id,
            pb.PYBRICKS_CAPABILITIES: struct.pack(
                "<HIIB", self.max_write_size, self.capabilities, self.max_program_size, 1
            ),
        }[uuid]

    # firmware

    @property
    def running(self) -> bool:
        return bool(self.flags & pb.Status.USER_PROGRAM_RUNNING)

    def print(self, text: str | bytes) -> None:
        data = text.encode() if isinstance(text, str) else text
        size = self.max_write_size - 1
        for i in range(0, len(data), size):
            self.notify(pb.PYBRICKS_COMMAND_EVENT, bytes([pb.Event.WRITE_STDOUT]) + data[i : i + size])

    async def read_stdin(self) -> bytes:
        while not self.stdin:
            self.stdin_changed.clear()
            await self.stdin_changed.wait()
        data, self.stdin = self.stdin, b""
        return data

    async def _run(self, program: Program) -> None:
        self.flags |= pb.Status.USER_PROGRAM_RUNNING
        self.send_status()
        try:
            await program(self)
        except asyncio.CancelledError:
            pass
        finally:
            self.flags &= ~pb.Status.USER_PROGRAM_RUNNING
            self.send_status()

    async def write(self, uuid: str, data: bytes) -> None:
        self.commands.append(data)
        if self.disconnect_after_commands is not None:
            self.disconnect_after_commands -= 1
            if self.disconnect_after_commands < 0:
                self.disconnect()
                # this is what makes BlueZ slow to report a lost connection
                await asyncio.sleep(3600)
        if self.ignore_commands:
            await asyncio.sleep(3600)
        if len(data) > self.max_write_size:
            raise att_error(0x0D)

        payload = data[1:]
        match data[0]:
            case pb.Command.STOP_USER_PROGRAM:
                if self.task:
                    self.task.cancel()
            case pb.Command.START_USER_PROGRAM:
                if self.running:
                    raise att_error(pb.ErrorCode.BUSY)
                self.task = asyncio.create_task(self._run(self.program))
            case pb.Command.WRITE_USER_PROGRAM_META:
                if self.running:
                    raise att_error(pb.ErrorCode.BUSY)
                (self.program_size,) = struct.unpack("<I", payload)
            case pb.Command.WRITE_USER_RAM:
                (offset,) = struct.unpack_from("<I", payload)
                self.memory[offset:] = payload[4:]
            case pb.Command.WRITE_STDIN:
                if len(self.stdin) + len(payload) > self.stdin_size:
                    raise att_error(pb.ErrorCode.BUSY)
                self.stdin += payload
                self.stdin_changed.set()
            case pb.Command.RESET_IN_UPDATE_MODE:
                self.disconnect()
            case _:
                raise att_error(pb.ErrorCode.INVALID_COMMAND)

    def modules(self) -> dict[str, bytes]:
        """Decodes the program that was downloaded."""
        data, result = bytes(self.memory[: self.program_size]), {}
        while data:
            (size,) = struct.unpack_from("<I", data)
            name, rest = data[4:].split(b"\0", 1)
            result[name.decode()] = rest[:size]
            data = rest[size:]
        return result


class FakeBootloader(FakeHub):
    """A Powered Up hub in update mode."""

    service = flash_ble.BOOTLOADER_SERVICE
    start_address = 0x08005000

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.kind = pb.HubKind.MOVE
        self.flash: bytearray | None = None
        self.checksum = 0xFF
        self.started = False
        self.corrupt_packet: int | None = None
        self.packets_since_reply = 0
        self.no_erase_reply = False

    def gatt(self) -> dict[str, dict]:
        flags = ["write", "write-without-response", "notify"]
        return {self.service: {flash_ble.BOOTLOADER_CHAR: flags}}

    def did_start_notify(self, uuid: str) -> None:
        pass

    async def write(self, uuid: str, data: bytes) -> None:
        def reply(layout: str, *values: int) -> None:
            self.packets_since_reply = 0
            self.notify(uuid, data[:1] + struct.pack(layout, *values))

        match data[0]:
            case flash_ble.GET_INFO:
                reply("<IIIB", 1, self.start_address, 0x0801FFFF, self.kind)
            case flash_ble.ERASE_FLASH:
                self.flash = bytearray()
                if not self.no_erase_reply:
                    reply("<B", 0)
            case flash_ble.INIT_LOADER:
                (self.size,) = struct.unpack("<I", data[1:])
                reply("<B", 0)
            case flash_ble.PROGRAM_FLASH:
                self.packets_since_reply += 1
                assert self.packets_since_reply <= 8, "sent too much without checking"
                length, address = struct.unpack_from("<BI", data, 1)
                payload = data[6:]
                assert length == len(payload) + 4
                assert address == self.start_address + len(self.flash)
                if self.corrupt_packet is not None:
                    self.corrupt_packet -= 1
                    if self.corrupt_packet == 0:
                        payload = bytes([payload[0] ^ 1]) + payload[1:]
                self.flash += payload
                for byte in payload:
                    self.checksum ^= byte
                if len(self.flash) == self.size:
                    reply("<BI", self.checksum, self.size)
            case flash_ble.GET_CHECKSUM:
                reply("<B", self.checksum)
            case flash_ble.START_APP:
                self.started = True
                self.disconnect()


class FakeBlueZ:
    """Runs on its own thread, like the real one runs in its own process."""

    def __init__(self) -> None:
        self.objects: dict[str, dict] = {}
        self.hubs: dict[str, FakeHub] = {}
        self.powered = True
        self.scanning = False
        self.scanned_while_connecting = False
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, daemon=True)

    def start(self, tmp_path: Path) -> str:
        config = tmp_path / "bus.conf"
        config.write_text(CONFIG)
        self._daemon = subprocess.Popen(
            [shutil.which("dbus-daemon"), f"--config-file={config}", "--print-address", "--nofork"],
            stdout=subprocess.PIPE,
            text=True,
        )
        self.address = self._daemon.stdout.readline().strip()
        self._thread.start()
        self.do(self._serve())
        return self.address

    def do(self, coro) -> object:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(10)

    def call(self, fn, *args) -> object:
        async def run():
            return fn(*args)

        return self.do(run())

    async def _cancel_all(self) -> None:
        for task in asyncio.all_tasks() - {asyncio.current_task()}:
            task.cancel()
        self.bus.disconnect()

    def stop(self) -> None:
        self.do(self._cancel_all())
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(2)
        self._daemon.terminate()
        self._daemon.wait()

    async def _serve(self) -> None:
        self.bus = await MessageBus(bus_address=self.address).connect()
        self.bus.add_message_handler(self._handle)
        self.objects[ADAPTER] = {
            "org.bluez.Adapter1": {
                "Address": Variant("s", "00:00:00:00:00:01"),
                "Powered": Variant("b", self.powered),
                "Roles": Variant("as", ["central"]),
                "Discovering": Variant("b", False),
            }
        }
        await self.bus.request_name("org.bluez")
        asyncio.create_task(self._advertise())

    def add_hub(self, kind: type[FakeHub] = FakeHub, **kwargs) -> FakeHub:
        def add() -> FakeHub:
            hub = kind(self, **kwargs)
            self.hubs[hub.path] = hub
            return hub

        return self.call(add)

    async def _advertise(self) -> None:
        while True:
            if self.scanning:
                for hub in self.hubs.values():
                    if not hub.advertising:
                        continue
                    if hub.path in self.objects:
                        props = {k: hub.device_props()[k] for k in ("RSSI", "ServiceData")}
                        self.changed(hub.path, "org.bluez.Device1", props)
                    else:
                        self.add(hub.path, {"org.bluez.Device1": hub.device_props()})
            await asyncio.sleep(0.1)

    # objects and signals

    def add(self, path: str, interfaces: dict) -> None:
        self.objects[path] = interfaces
        self.bus.send(
            Message.new_signal("/", OBJECT_MANAGER, "InterfacesAdded", "oa{sa{sv}}", [path, interfaces])
        )

    def remove(self, path: str) -> None:
        interfaces = self.objects.pop(path, None)
        if interfaces:
            self.bus.send(
                Message.new_signal("/", OBJECT_MANAGER, "InterfacesRemoved", "oas", [path, list(interfaces)])
            )

    def changed(self, path: str, interface: str, props: dict[str, Variant]) -> None:
        if path in self.objects:
            self.objects[path][interface].update(props)
        self.bus.send(
            Message.new_signal(path, PROPERTIES, "PropertiesChanged", "sa{sv}as", [interface, props, []])
        )

    def set_powered(self, powered: bool) -> None:
        self.powered = powered
        self.changed(ADAPTER, "org.bluez.Adapter1", {"Powered": Variant("b", powered)})

    # methods

    def _handle(self, msg: Message) -> bool | None:
        if msg.message_type != MessageType.METHOD_CALL or not (msg.path or "").startswith("/"):
            return None
        asyncio.create_task(self._reply(msg))
        return True

    async def _reply(self, msg: Message) -> None:
        try:
            signature, body = await self._dispatch(msg) or ("", [])
            await self.bus.send(Message.new_method_return(msg, signature, body))
        except DBusError as e:
            await self.bus.send(Message.new_error(msg, e.name, e.text))

    async def _dispatch(self, msg: Message) -> tuple[str, list] | None:
        if msg.member == "GetManagedObjects":
            return "a{oa{sa{sv}}}", [self.objects]
        if msg.path not in self.objects:
            raise DBusError("org.freedesktop.DBus.Error.UnknownObject", "gone")
        hub = next((h for p, h in self.hubs.items() if msg.path.startswith(p)), None)

        match msg.member:
            case "Set":
                interface, name, value = msg.body
                self.powered = value.value
                self.changed(msg.path, interface, {name: value})
            case "StartDiscovery":
                if not self.powered:
                    raise DBusError("org.bluez.Error.NotReady", "Resource Not Ready")
                self.scanning = True
            case "StopDiscovery":
                self.scanning = False
            case "RemoveDevice":
                hub = self.hubs[msg.body[0]]
                hub.disconnect()
                hub.stale_services = False
                self.remove(hub.path)
            case "Connect":
                self.scanned_while_connecting |= self.scanning
                await hub.connect()
            case "Disconnect":
                hub.disconnect()
            case "ReadValue" | "WriteValue" | "StartNotify" | "StopNotify":
                uuid = self.objects[msg.path]["org.bluez.GattCharacteristic1"]["UUID"].value
                if hub.is_silent:
                    await asyncio.sleep(3600)
                if msg.member == "ReadValue":
                    return "ay", [hub.read(uuid)]
                if msg.member == "WriteValue":
                    await hub.write(uuid, bytes(msg.body[0]))
                elif msg.member == "StartNotify":
                    hub.notifying.add(uuid)
                    # BlueZ sends the reply before the first notification
                    self.loop.call_later(0.02, hub.did_start_notify, uuid)
        return None
