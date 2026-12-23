"""Pybricks Profile: UUIDs, commands and events shared by Bluetooth and USB.

https://github.com/pybricks/technical-info/blob/master/pybricks-ble-profile.md
https://github.com/pybricks/pybricks-micropython/blob/master/lib/pbio/include/pbio/protocol.h
"""

import re
import struct
from dataclasses import dataclass, field
from enum import Enum, IntEnum, IntFlag

SUPPORTED_PROFILE = (1, 7, 0)

PYBRICKS_SERVICE = "c5f50001-8280-46da-89f4-6d8051e4aeef"
PYBRICKS_COMMAND_EVENT = "c5f50002-8280-46da-89f4-6d8051e4aeef"
PYBRICKS_CAPABILITIES = "c5f50003-8280-46da-89f4-6d8051e4aeef"

DEVICE_INFO_SERVICE = "0000180a-0000-1000-8000-00805f9b34fb"
DEVICE_NAME = "00002a00-0000-1000-8000-00805f9b34fb"
FIRMWARE_REVISION = "00002a26-0000-1000-8000-00805f9b34fb"
SOFTWARE_REVISION = "00002a28-0000-1000-8000-00805f9b34fb"
PNP_ID = "00002a50-0000-1000-8000-00805f9b34fb"

NUS_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
NUS_CHUNK = 20

LEGO_COMPANY_ID = 0x0397


class Command(IntEnum):
    STOP_USER_PROGRAM = 0
    START_USER_PROGRAM = 1
    START_REPL = 2
    WRITE_USER_PROGRAM_META = 3
    WRITE_USER_RAM = 4
    RESET_IN_UPDATE_MODE = 5
    WRITE_STDIN = 6


class Event(IntEnum):
    STATUS_REPORT = 0
    WRITE_STDOUT = 1
    WRITE_APP_DATA = 2
    WRITE_TELEMETRY = 3


class Status(IntFlag):
    BATTERY_LOW_VOLTAGE_WARNING = 1 << 0
    USER_PROGRAM_RUNNING = 1 << 6


class Capability(IntFlag):
    HAS_REPL = 1 << 0
    MULTI_MPY6 = 1 << 1


class ErrorCode(IntEnum):
    INVALID_COMMAND = 0x80
    BUSY = 0x81


PROGRAM_ID_REPL = 0x80

# what Bluetooth allows for one message
MIN_WRITE_SIZE = 20
MAX_WRITE_SIZE = 512
MAX_NAME = 64


class FileFormat(Enum):
    MPY5 = "mpy5"
    MPY6 = "mpy6"
    MULTI_MPY6 = "multi-mpy6"


class HubKind(IntEnum):
    MOVE = 0x40
    CITY = 0x41
    TECHNIC = 0x80
    PRIME = 0x81
    ESSENTIAL = 0x83
    NXT = 0xE1
    EV3 = 0xE2


class CommandError(Exception):
    """The hub rejected a command."""

    def __init__(self, code: int):
        super().__init__(f"hub rejected the command with error 0x{code:02x}")
        self.code = code


class DisconnectedError(Exception):
    """The hub went away while it was being used."""

    def __init__(self) -> None:
        super().__init__("hub is no longer connected")


def stop_user_program() -> bytes:
    return bytes([Command.STOP_USER_PROGRAM])


def start_user_program(program_id: int | None) -> bytes:
    """Before profile v1.4.0, the command has no program ID."""
    if program_id is None:
        return bytes([Command.START_USER_PROGRAM])
    return bytes([Command.START_USER_PROGRAM, program_id])


def start_repl(legacy: bool) -> bytes:
    if legacy:
        return bytes([Command.START_REPL])
    return start_user_program(PROGRAM_ID_REPL)


def write_user_program_meta(size: int) -> bytes:
    return struct.pack("<BI", Command.WRITE_USER_PROGRAM_META, size)


def write_user_ram(offset: int, data: bytes) -> bytes:
    return struct.pack("<BI", Command.WRITE_USER_RAM, offset) + data


def reset_in_update_mode() -> bytes:
    return bytes([Command.RESET_IN_UPDATE_MODE])


def write_stdin(data: bytes) -> bytes:
    return bytes([Command.WRITE_STDIN]) + data


def parse_status_report(event: bytes) -> tuple[int, int]:
    """Returns the status flags and the selected program slot."""
    (flags,) = struct.unpack_from("<I", event, 1)
    # the running program ID (v1.4.0) and slot (v1.5.0) follow the flags
    return flags, event[6] if len(event) > 6 else 0


def clean_name(name: str) -> str:
    """Names of hubs come from whoever is in range, so they get no control characters."""
    return "".join(c for c in name if c.isprintable())[:MAX_NAME].strip()


def parse_version(version: str) -> tuple[int, int, int]:
    parts = [int(p) for p in version.split(".")[:3]]
    return tuple(parts + [0] * (3 - len(parts)))


def parse_firmware_version(version: str) -> tuple:
    """Makes a sortable key from a Python style version, e.g. 3.6.0b5."""
    match = re.match(r"v?(\d+)\.(\d+)\.(\d+)(?:(a|b|c|rc|f)(\d+))?", version)
    if not match:
        raise ValueError(f"invalid firmware version: {version!r}")
    major, minor, patch, stage, number = match.groups()
    order = {"a": 0, "b": 1, "c": 2, "rc": 2, "f": 3, None: 4}[stage]
    return int(major), int(minor), int(patch), order, int(number or 0)


@dataclass(frozen=True)
class PnpId:
    vendor_source: int = 0
    vendor: int = 0
    product: int = 0
    variant: int = 0

    @classmethod
    def decode(cls, data: bytes) -> "PnpId":
        return cls(*struct.unpack_from("<BHHH", data))

    @property
    def hub_type(self) -> str:
        if self.vendor != LEGO_COMPANY_ID:
            return ""
        if self.product == HubKind.PRIME and self.variant == 1:
            return "Inventor hub"
        return {
            HubKind.MOVE: "Move hub",
            HubKind.CITY: "City hub",
            HubKind.TECHNIC: "Technic hub",
            HubKind.PRIME: "Prime hub",
            HubKind.ESSENTIAL: "Essential hub",
            HubKind.NXT: "NXT",
            HubKind.EV3: "EV3",
        }.get(self.product, "")


@dataclass
class HubInfo:
    """What is known about a connected hub and how to talk to it."""

    name: str = ""
    pnp_id: PnpId = field(default_factory=PnpId)
    hub_type: str = ""
    firmware: str = ""
    profile: tuple[int, int, int] = (1, 0, 0)
    max_write_size: int = 20
    max_program_size: int = 0
    has_repl: bool = False
    file_format: FileFormat | None = None

    def set_capabilities(self, data: bytes) -> None:
        size, flags, self.max_program_size = struct.unpack_from("<HII", data)
        # nonsense here would make us send nothing at all, forever
        self.max_write_size = min(max(size, MIN_WRITE_SIZE), MAX_WRITE_SIZE)
        self.has_repl = bool(flags & Capability.HAS_REPL)
        self.file_format = FileFormat.MULTI_MPY6 if flags & Capability.MULTI_MPY6 else None

    def infer_capabilities(self) -> None:
        """For hubs older than profile v1.2.0, which can not report them."""
        self.has_repl = self.pnp_id.product != HubKind.MOVE
        old = parse_firmware_version(self.firmware) <= parse_firmware_version("3.2.0b2")
        self.file_format = FileFormat.MPY5 if old else FileFormat.MPY6

    @property
    def legacy_download(self) -> bool:
        return self.profile < (1, 2, 0)

    @property
    def legacy_stdio(self) -> bool:
        return self.profile < (1, 3, 0)

    @property
    def legacy_start(self) -> bool:
        return self.profile < (1, 4, 0)

    @property
    def legacy_main_module(self) -> bool:
        return self.profile < (1, 5, 0)

    @property
    def uses_nus(self) -> bool:
        return self.profile < (1, 5, 0)

    @property
    def is_newer_than_app(self) -> bool:
        return self.profile[:2] > SUPPORTED_PROFILE[:2]
