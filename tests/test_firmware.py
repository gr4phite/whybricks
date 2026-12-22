import io
import json
import struct
import zipfile

import pytest

from tests.fake_bluez import FakeBootloader
from whybricks.constants import FIRMWARE_VERSION, VENDOR
from whybricks.hub import flash_ble, flash_dfu, flash_ev3
from whybricks.hub.firmware import (
    OFFICIAL_EV3,
    OFFICIAL_USB,
    Firmware,
    FirmwareError,
    FirmwareProblem,
    Hub,
    crc32_stm32,
    sum_complement,
)
from whybricks.hub.flash import DeviceMismatchError, HubReportedError, UnsupportedDeviceError
from whybricks.hub.protocol import DisconnectedError, HubKind

pytestmark = pytest.mark.skipif(not VENDOR.exists(), reason="run scripts/fetch_assets.py first")


def load(hub: Hub) -> Firmware:
    return Firmware.load(hub.firmware.read_bytes())


def slow_crc32(data: bytes) -> int:
    """Straight from the STM32 reference manual."""
    crc = 0xFFFFFFFF
    for (word,) in struct.iter_unpack("<I", data):
        crc ^= word
        for _ in range(32):
            crc = (crc << 1 ^ (0x04C11DB7 if crc & 0x80000000 else 0)) & 0xFFFFFFFF
    return crc


def test_checksums():
    data = bytes(range(256)) * 5
    assert crc32_stm32(data) == slow_crc32(data)
    padded = data + sum_complement(data).to_bytes(4, "little")
    assert sum(w for (w,) in struct.iter_unpack("<I", padded)) % 2**32 == 0


@pytest.mark.parametrize("hub", Hub)
def test_included_firmware(hub):
    firmware = load(hub)
    assert firmware.kind == hub.kind
    assert firmware.version == FIRMWARE_VERSION
    assert firmware.license_text
    assert hub.image.exists()
    plain, named = firmware.build(), firmware.build("Rover 1")
    for platform, image in named.items():
        assert b"Rover 1\0" in image
        assert len(image) == len(plain[platform])


def test_sum_checksum_of_move_hub():
    (image,) = load(Hub.MOVE).build("Rover").values()
    words = struct.unpack(f"<{len(image) // 4}I", image)
    unused = (108544 - len(image)) // 4
    assert (sum(words) + unused * 0xFFFFFFFF) % 2**32 == 0


def test_long_names_are_cut_between_characters():
    (image,) = load(Hub.MOVE).build("ž" * 20).values()
    assert "ž".encode() * 7 + b"\0\0" in image


@pytest.mark.parametrize(
    "files, problem",
    [
        ({}, FirmwareProblem.BAD_ZIP),
        ({"firmware.metadata.json": "{", "ReadMe_OSS.txt": ""}, FirmwareProblem.BAD_METADATA),
        (
            {"firmware.metadata.json": json.dumps({"metadata-version": "9.0.0"}), "ReadMe_OSS.txt": ""},
            FirmwareProblem.BAD_METADATA,
        ),
    ],
)
def test_bad_files(files, problem):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as file:
        for name, text in files.items():
            file.writestr(name, text)
    with pytest.raises(FirmwareError) as e:
        Firmware.load(data.getvalue())
    assert e.value.problem == problem


# Bluetooth


def flash_bluetooth(driver, firmware, **kwargs):
    (hub,) = driver.scan(service=flash_ble.BOOTLOADER_SERVICE)
    events = []
    coro = flash_ble.flash(
        hub, firmware, "Rover", lambda *a: events.append(a), lambda: events.append("started")
    )
    driver.session.runner.submit(coro).result(120)
    return events


@pytest.mark.parametrize("hub", [Hub.MOVE, Hub.CITY, Hub.TECHNIC])
def test_flash_over_bluetooth(bluez, driver, hub):
    device = bluez.add_hub(FakeBootloader, name="LEGO Bootloader")
    device.kind = hub.kind
    firmware = load(hub)
    events = flash_bluetooth(driver, firmware)
    (image,) = firmware.build("Rover").values()
    assert bytes(device.flash) == image
    assert device.started
    assert events[:2] == [("erase", None), "started"]
    assert events[-1] == ("flash", 1)


def test_flash_wrong_hub_touches_nothing(bluez, driver):
    device = bluez.add_hub(FakeBootloader)
    device.kind = HubKind.CITY
    with pytest.raises(DeviceMismatchError):
        flash_bluetooth(driver, load(Hub.MOVE))
    assert device.flash is None
    assert not device.connected


def test_flash_detects_corruption(bluez, driver):
    device = bluez.add_hub(FakeBootloader)
    device.corrupt_packet = 20
    with pytest.raises(HubReportedError):
        flash_bluetooth(driver, load(Hub.MOVE))
    assert not device.started


def test_flash_without_erase_reply(bluez, driver, monkeypatch):
    device = bluez.add_hub(FakeBootloader)
    device.no_erase_reply = True
    flash_bluetooth(driver, load(Hub.MOVE))
    assert device.started


def test_flash_notices_disconnect(bluez, driver):
    device = bluez.add_hub(FakeBootloader)
    (hub,) = driver.scan(service=flash_ble.BOOTLOADER_SERVICE)
    future = driver.session.runner.submit(
        flash_ble.flash(hub, load(Hub.MOVE), "", lambda *a: None, lambda: bluez.call(device.disconnect))
    )
    with pytest.raises(DisconnectedError):
        future.result(20)


# USB

MEMORY_MAPS = {
    # LEGO bootloader, ST Microelectronics parts with 1 MB of flash memory
    "prime_hub": (0x0100, "@Internal Flash  /0x08000000/02*016Ka,02*016Kg,01*064Kg,07*128Kg"),
    "prime_hub_f4": (0x0300, "@Internal Flash  /0x08000000/04*016Ka,01*064Kg,07*128Kg"),
    "prime_hub_h5": (0x0300, "@Internal Flash  /0x08000000/08*08Ka,120*08Kg"),
}


class FakeFlash(flash_dfu.DfuDevice):
    """Replaces the USB transfers, but not the logic, of a DFU device."""

    def __init__(self, memory_map: str, fail_after: int | None = None):
        self.memory_map = memory_map
        self._segments = flash_dfu.parse_memory_map(memory_map)
        self._transfer_size = 2048
        self.start = self._segments[0].start
        self.memory = bytearray(b"\x55" * (self._segments[-1].end - self.start))
        self.erased = [False] * len(self.memory)
        self.address = 0
        self.left = False
        self.fail_after = fail_after

    def _out(self, request, value=0, data=b""):
        assert request == flash_dfu.DNLOAD
        if self.fail_after is not None:
            self.fail_after -= 1
            if self.fail_after < 0:
                raise ConnectionError
        if value == 0 and not data:
            self.left = True
        elif value == 0:
            command, self.address = struct.unpack("<BI", data)
            if command == flash_dfu.ERASE:
                segment = self._segment(self.address)
                assert segment.erasable
                offset = self.address - self.start
                assert (self.address - segment.start) % segment.sector_size == 0
                self.memory[offset : offset + segment.sector_size] = b"\xff" * segment.sector_size
                self.erased[offset : offset + segment.sector_size] = [True] * segment.sector_size
        else:
            offset = self.address - self.start
            assert all(self.erased[offset : offset + len(data)]), "wrote to memory that is not erased"
            self.memory[offset : offset + len(data)] = data
            self.erased[offset : offset + len(data)] = [False] * len(data)

    def _status(self):
        return 0, flash_dfu.STATE_DNLOAD_IDLE

    def run(self, plan):
        self.check(plan)
        for operation, address, data, _ in plan:
            (self.erase if operation == "erase" else self.write)(address, data, lambda part: None)
        self.leave()

    def read(self, address, size):
        return bytes(self.memory[address - self.start :][:size])


@pytest.mark.parametrize("bootloader", MEMORY_MAPS)
def test_flash_prime_hub(bootloader):
    version, memory_map = MEMORY_MAPS[bootloader]
    assert flash_dfu.identify(0x0008, version, memory_map) == bootloader

    images = load(Hub.PRIME).build("Rover")
    device = FakeFlash(memory_map)
    before = device.read(0x08000000, 0x8000)
    device.run(flash_dfu.make_plan(bootloader, images))

    image = images["prime_hub_h5" if bootloader == "prime_hub_h5" else "prime_hub_f4"]
    assert device.read(0x08010000, len(image)) == image
    assert device.read(0x08000000, 0x8000) == before, "the bootloader must survive"
    assert device.left
    if bootloader == "prime_hub":
        assert device.read(0x08008000, 0x8000) == (VENDOR / "firmware" / "mboot.bin").read_bytes()


@pytest.mark.parametrize("bootloader", ["prime_hub_f4", "prime_hub_h5"])
def test_interrupted_flash_does_not_look_complete(bootloader):
    images = load(Hub.PRIME).build()
    plan = flash_dfu.make_plan(bootloader, images)
    device = FakeFlash(MEMORY_MAPS[bootloader][1], fail_after=150)
    with pytest.raises(ConnectionError):
        device.run(plan)
    assert device.read(0x08010000, 4) == b"\xff" * 4


def test_flash_essential_hub():
    images = load(Hub.ESSENTIAL).build()
    device = FakeFlash("@Internal Flash  /0x08000000/16*02Ka,496*02Kg")
    assert flash_dfu.identify(0x000C, 0x0200, "") == "essential_hub"
    device.run(flash_dfu.make_plan("essential_hub", images))
    assert device.read(0x08008000, len(images["essential_hub"])) == images["essential_hub"]


def test_flash_refuses_unknown_hardware():
    assert flash_dfu.identify(0x0008, 0x0400, "") is None
    with pytest.raises(UnsupportedDeviceError):
        flash_dfu.make_plan("prime_hub", load(Hub.ESSENTIAL).build())
    with pytest.raises(UnsupportedDeviceError):
        FakeFlash(MEMORY_MAPS["prime_hub"][1]).check([("erase", 0x08000000, 16, 1)])


def test_official_firmware_is_included():
    for path in [*OFFICIAL_USB.values(), *OFFICIAL_EV3.values()]:
        assert path.stat().st_size > 100_000


class FakeEv3:
    """The bootloader of the EV3, including its habit to echo a request."""

    def __init__(self, status: int = 0):
        self.status = status
        self.flash = bytearray(b"\x55" * 16 * 1024 * 1024)
        self.started = False
        self.echo_every = 7
        self.count = 0

    def open_path(self, path):
        assert path == b"ev3"

    def close(self):
        pass

    def write(self, report):
        assert len(report) == 1025 and report[0] == 0
        size, self.id, kind, self.command = struct.unpack_from("<HHBB", report, 1)
        payload = report[7 : 7 + size - 4]
        self.request = report[1:]
        if self.command == 0xF0:
            self.address, size = struct.unpack("<II", payload)
            self.flash[self.address : self.address + size] = b"\xff" * size
        elif self.command == 0xF2:
            assert len(payload) not in range(1, 700), "small packets cause trouble"
            self.flash[self.address : self.address + len(payload)] = payload
            self.address += len(payload)
        elif self.command == 0xF4:
            self.started = True
        return len(report)

    def read(self, size, timeout):
        self.count += 1
        if self.count % self.echo_every == 0:
            return list(self.request)
        return list(struct.pack("<HHBBB", 5, self.id, 3, self.command, self.status).ljust(1024, b"\0"))


def test_flash_ev3(monkeypatch):
    device = FakeEv3()
    monkeypatch.setattr(flash_ev3.hid, "enumerate", lambda *ids: [{"path": b"ev3"}])
    monkeypatch.setattr(flash_ev3.hid, "device", lambda: device)
    (image,) = load(Hub.EV3).build("Rover").values()
    progress = []
    flash_ev3.flash(image, lambda action, value: progress.append(value))
    assert bytes(device.flash[: len(image)]) == image
    assert device.started
    assert progress == sorted(progress) and progress[-1] == 1

    device = FakeEv3(status=5)
    with pytest.raises(HubReportedError):
        flash_ev3.flash(image, lambda *_: None)
    assert not device.started
