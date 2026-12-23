"""Tests USB with a pseudo terminal instead of a hub."""

import os
import select
import struct
import threading

import pytest

from tests.conftest import wait_until
from whybricks.hub import protocol as pb
from whybricks.hub import usb
from whybricks.hub.cobs import Decoder, decode, encode
from whybricks.hub.session import Link, Runtime

tty = pytest.importorskip("tty", reason="needs pseudo terminals")


class FakeUsbHub:
    def __init__(self, silent: bool = False):
        self.master, slave = os.openpty()
        tty.setraw(slave)
        self.port = os.ttyname(slave)
        self._slave = slave
        self.silent = silent
        self.commands = []
        self.busy = 0
        self.unplugged = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        decoder = Decoder()
        while not self.unplugged:
            if not select.select([self.master], [], [], 0.05)[0]:
                continue
            data = os.read(self.master, 1024)
            for message in decoder.feed(data):
                if not self.silent:
                    self._handle(message)

    def send(self, message: bytes):
        os.write(self.master, encode(message))

    def status(self, flags: int):
        self.send(bytes([usb.IN_EVENT]) + struct.pack("<BIBB", 0, flags, 0, 0))

    def _handle(self, message: bytes):
        if message[0] == usb.OUT_READ:
            value = {
                (1, 0x2A00): b"Rover",
                (1, 0x2A26): b"4.1.3",
                (1, 0x2A28): b"1.7.0",
                (1, 0x2A50): struct.pack("<BHHH", 1, pb.LEGO_COMPANY_ID, pb.HubKind.PRIME, 1),
                (2, 0x0003): struct.pack("<HIIB", 512, 0x3F, 100000, 5),
            }[struct.unpack("<BH", message[1:4])]
            self.send(bytes([usb.IN_READ_REPLY]) + message[1:4] + value)
        elif message[0] == usb.OUT_SUBSCRIBE:
            self.status(0)
        elif message[0] == usb.OUT_COMMAND:
            error = 0
            if self.busy:
                self.busy -= 1
                error = pb.ErrorCode.BUSY
            else:
                self.commands.append(message[2:])
            self.send(struct.pack("<BBI", usb.IN_RESPONSE, message[1], error))
            if message[2] == pb.Command.START_USER_PROGRAM:
                self.status(pb.Status.USER_PROGRAM_RUNNING)
                self.send(bytes([usb.IN_EVENT, pb.Event.WRITE_STDOUT]) + b"hello\x00\x01\x02")
                self.status(0)

    def unplug(self):
        self.unplugged = True
        self._thread.join()
        os.close(self._slave)
        os.close(self.master)


def test_framing():
    # from the documentation: escapes 0, 1 and 2, then XOR with 3
    assert encode(b"\x00") == bytes([3 ^ 3, 3 ^ 3, 2])
    for size in (0, 1, 83, 84, 85, 300):
        for data in (bytes(size), b"\x55" * size, bytes(i % 5 for i in range(size))):
            frame = encode(data)
            assert frame.count(2) == 1 and frame[-1] == 2
            assert decode(frame[:-1]) == data


def test_connect_and_run(driver):
    hub = FakeUsbHub()
    session = driver.session
    session.connect_usb(usb.UsbHub(hub.port, usb.ProductId.INVENTOR, ""))
    driver.wait_for(Runtime.IDLE)
    assert (session.info.name, session.info.hub_type) == ("Rover", "Inventor hub")

    hub.busy = 3
    driver.run()
    wait_until(lambda: "hello" in driver.output)
    driver.wait_for(Runtime.IDLE)
    assert driver.output == "hello\x00\x01\x02"

    session.disconnect_hub()
    wait_until(lambda: session.link == Link.DISCONNECTED)
    assert not driver.alerts


def test_unplug(driver):
    hub = FakeUsbHub()
    driver.session.connect_usb(usb.UsbHub(hub.port, usb.ProductId.PRIME, ""))
    driver.wait_for(Runtime.IDLE)
    hub.unplug()
    wait_until(lambda: driver.session.link == Link.DISCONNECTED)
    assert not driver.alerts


@pytest.mark.parametrize("quiet, alerts", [(False, ["usb_not_pybricks"]), (True, [])])
def test_other_firmware(driver, quiet, alerts):
    hub = FakeUsbHub(silent=True)
    driver.session.connect_usb(usb.UsbHub(hub.port, usb.ProductId.PRIME, ""), quiet)
    wait_until(lambda: driver.session.link == Link.DISCONNECTED)
    assert driver.alert_names == alerts
