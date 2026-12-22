"""Reads firmware files and prepares them for a hub."""

import io
import json
import struct
import zipfile
import zlib
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from whybricks.constants import VENDOR
from whybricks.hub.protocol import HubKind


class Hub(Enum):
    """Hubs that the user can choose from."""

    MOVE = "movehub"
    CITY = "cityhub"
    TECHNIC = "technichub"
    PRIME = "primehub"
    INVENTOR = "inventorhub"
    ESSENTIAL = "essentialhub"
    EV3 = "ev3"

    @property
    def label(self) -> str:
        return {
            Hub.MOVE: "BOOST Move Hub",
            Hub.CITY: "City Hub",
            Hub.TECHNIC: "Technic Hub",
            Hub.PRIME: "SPIKE Prime Hub",
            Hub.INVENTOR: "MINDSTORMS Robot Inventor",
            Hub.ESSENTIAL: "SPIKE Essential Hub",
            Hub.EV3: "MINDSTORMS EV3",
        }[self]

    @property
    def image(self) -> Path:
        return VENDOR / "images" / f"hub-{self.value.removesuffix('hub')}.png"

    @property
    def kind(self) -> HubKind:
        return {
            Hub.MOVE: HubKind.MOVE,
            Hub.CITY: HubKind.CITY,
            Hub.TECHNIC: HubKind.TECHNIC,
            Hub.PRIME: HubKind.PRIME,
            Hub.INVENTOR: HubKind.PRIME,
            Hub.ESSENTIAL: HubKind.ESSENTIAL,
            Hub.EV3: HubKind.EV3,
        }[self]

    @property
    def has_usb(self) -> bool:
        return self not in (Hub.MOVE, Hub.CITY, Hub.TECHNIC)

    @property
    def has_bluetooth_button(self) -> bool:
        return self in (Hub.PRIME, Hub.INVENTOR)

    @property
    def firmware(self) -> Path:
        name = "primehub" if self is Hub.INVENTOR else self.value
        return VENDOR / "firmware" / f"{name}.zip"


class FirmwareProblem(Enum):
    BAD_ZIP = auto()
    BAD_METADATA = auto()
    TOO_BIG = auto()


class FirmwareError(Exception):
    def __init__(self, problem: FirmwareProblem, message: str):
        super().__init__(message)
        self.problem = problem


@dataclass(frozen=True)
class Firmware:
    """A firmware .zip file."""

    data: bytes
    metadata: dict
    license_text: str

    @classmethod
    def load(cls, data: bytes) -> "Firmware":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as file:
                metadata = json.loads(file.read("firmware.metadata.json"))
                license_text = file.read("ReadMe_OSS.txt").decode("utf-8", "replace")
        except (zipfile.BadZipFile, KeyError) as e:
            raise FirmwareError(FirmwareProblem.BAD_ZIP, str(e)) from e
        except ValueError as e:
            raise FirmwareError(FirmwareProblem.BAD_METADATA, str(e)) from e

        firmware = cls(data, metadata, license_text)
        if metadata.get("metadata-version", "").split(".")[0] not in ("2", "3"):
            raise FirmwareError(FirmwareProblem.BAD_METADATA, "unsupported metadata version")
        try:
            HubKind(metadata["device-id"])
            for variant in firmware._variants:
                for key in ("checksum-type", "checksum-size", "hub-name-offset", "hub-name-size"):
                    variant[key]
        except (KeyError, ValueError) as e:
            raise FirmwareError(FirmwareProblem.BAD_METADATA, str(e)) from e
        return firmware

    @property
    def kind(self) -> HubKind:
        return HubKind(self.metadata["device-id"])

    @property
    def version(self) -> str:
        # official builds look like ci-release-115-v4.1.3
        return self.metadata.get("firmware-version", "?").rsplit("-v", 1)[-1].removeprefix("v")

    @property
    def _variants(self) -> list[dict]:
        if "variants" in self.metadata:
            return self.metadata["variants"]
        platform = {
            HubKind.MOVE: "move_hub",
            HubKind.CITY: "city_hub",
            HubKind.TECHNIC: "technic_hub",
            HubKind.PRIME: "prime_hub",
            HubKind.ESSENTIAL: "essential_hub",
            HubKind.NXT: "nxt",
            HubKind.EV3: "ev3",
        }[self.kind]
        return [{**self.metadata, "platform": platform, "firmware": "firmware-base.bin"}]

    @property
    def max_name_length(self) -> int:
        """Size of the hub name in bytes, not counting the terminating zero."""
        return min(v["hub-name-size"] for v in self._variants) - 1

    def build(self, hub_name: str = "") -> dict[str, bytes]:
        """Makes the image for each platform that this firmware supports."""
        try:
            with zipfile.ZipFile(io.BytesIO(self.data)) as file:
                return {v["platform"]: _build(file.read(v["firmware"]), v, hub_name) for v in self._variants}
        except (zipfile.BadZipFile, KeyError) as e:
            raise FirmwareError(FirmwareProblem.BAD_ZIP, str(e)) from e


def _build(base: bytes, variant: dict, hub_name: str) -> bytes:
    image = bytearray(base)

    name_size = variant["hub-name-size"]
    if hub_name and name_size:
        name = hub_name.encode()[: name_size - 1]
        # don't cut a character in half
        name = name.decode("utf-8", "ignore").encode().ljust(name_size, b"\0")
        offset = variant["hub-name-offset"]
        image[offset : offset + name_size] = name

    checksum_type = variant["checksum-type"]
    if checksum_type != "none":
        size = variant["checksum-size"]
        if len(image) + 4 > size:
            raise FirmwareError(FirmwareProblem.TOO_BIG, "firmware does not fit")
        if checksum_type == "sum":
            # flash memory that is not used stays erased
            checksum = sum_complement(bytes(image) + b"\xff" * (size - len(image) - 4))
        elif checksum_type == "crc32":
            checksum = crc32_stm32(bytes(image))
        else:
            raise FirmwareError(FirmwareProblem.BAD_METADATA, f"checksum type {checksum_type}")
        image += checksum.to_bytes(4, "little")

    if variant["platform"] == "ev3":
        image += b"\0" * _ev3_padding(len(image))
    return bytes(image)


def sum_complement(data: bytes) -> int:
    """The value that makes the sum of all 32-bit words zero."""
    return -sum(struct.unpack(f"<{len(data) // 4}I", data)) & 0xFFFFFFFF


# bit-reversed bytes, to express the STM32 checksum with the usual CRC-32
_REVERSED = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))


def crc32_stm32(data: bytes) -> int:
    """CRC-32 as computed by the STM32 hardware.

    It uses the common polynomial, but processes each 32-bit word starting
    with the most significant bit and does not invert the result.
    """
    swapped = bytearray(len(data))
    for i in range(4):
        swapped[i::4] = data[3 - i :: 4]
    crc = zlib.crc32(bytes(swapped).translate(_REVERSED)) ^ 0xFFFFFFFF
    return int(f"{crc:032b}"[::-1], 2)


def _ev3_padding(size: int) -> int:
    """Small last packets can trigger a bug in the EV3 bootloader."""
    remainder = size % (2 * 64 * 1024)
    return 1018 - remainder % 1018 if remainder else 0


# official firmware that can be restored, by hub
OFFICIAL_USB = {
    Hub.PRIME: VENDOR / "official" / "prime.bin",
    Hub.INVENTOR: VENDOR / "official" / "prime.bin",
    Hub.ESSENTIAL: VENDOR / "official" / "essential.bin",
}
OFFICIAL_EV3 = {
    "home": VENDOR / "official" / "ev3-home.bin",
    "education": VENDOR / "official" / "ev3-education.bin",
    "makecode": VENDOR / "official" / "ev3-makecode.bin",
}
