import signal
import subprocess
import sys
import time

import pytest

from tests.conftest import SessionDriver, wait_until
from tests.fake_bluez import echo, forever
from whybricks.hub import ble, session
from whybricks.hub import protocol as pb
from whybricks.hub.guard import is_in_use
from whybricks.hub.session import HubSession, Link, Runtime


def test_scan_shows_name_and_type_before_connecting(bluez, driver):
    bluez.add_hub()
    (hub,) = driver.scan()
    assert hub.name == "Rover"
    assert hub.pnp_id.hub_type == "Prime hub"
    assert hub.rssi == -50


def test_scan_without_power(bluez, driver):
    bluez.call(bluez.set_powered, False)
    scanner = ble.HubScanner(pb.PYBRICKS_SERVICE, lambda hubs: None)
    with pytest.raises(ble.BluetoothUnavailableError) as e:
        driver.session.runner.submit(scanner.start()).result(10)
    assert e.value.powered_off

    driver.session.runner.submit(ble.turn_on_bluetooth()).result(10)
    assert bluez.powered


def test_connect_run_and_disconnect(bluez, driver):
    hub = bluez.add_hub()
    driver.connect()
    session = driver.session
    assert session.info.name == "Rover"
    assert session.info.hub_type == "Prime hub"
    assert session.info.firmware == "4.1.3"
    assert not bluez.scanned_while_connecting

    driver.run("import helper\n" + "x = 'data' \n" * 200, {"helper.py": "import other", "other.py": ""})
    wait_until(lambda: "hello" in driver.output)
    driver.wait_for(Runtime.IDLE)
    assert list(hub.modules()) == ["main_program", "helper", "other"]
    assert max(len(c) for c in hub.commands) == hub.max_write_size
    assert not driver.alerts

    session.disconnect_hub()
    wait_until(lambda: session.link == Link.DISCONNECTED)
    assert not hub.connected
    assert not driver.alerts

    # and again, since stale state is a common problem
    driver.output = ""
    driver.connect()
    driver.run()
    wait_until(lambda: "hello" in driver.output)


@pytest.mark.parametrize(
    "errors",
    [
        ["le-connection-abort-by-local"],
        ["br-connection-canceled"],
        ["Software caused connection abort", "le-connection-abort-by-local"],
    ],
)
def test_connecting_survives_radio_problems(bluez, driver, errors):
    hub = bluez.add_hub()
    hub.connect_errors = errors
    driver.connect()
    assert not driver.alerts


def test_connecting_gives_up(bluez, driver):
    hub = bluez.add_hub()
    hub.connect_errors = ["Connection refused"] * 10
    driver.session.connect_bluetooth(driver.scan()[0])
    wait_until(lambda: driver.alerts, 15)
    assert driver.alert_names == ["connect_failed"]
    assert driver.session.link == Link.DISCONNECTED


def test_connecting_does_not_hang(bluez, driver, monkeypatch):
    monkeypatch.setattr(ble, "CONNECT_TIMEOUT", 1)
    hub = bluez.add_hub()
    hub.hang_on_connect = 1
    driver.connect()
    assert not driver.alerts


def test_outdated_service_cache_is_refreshed(bluez, driver):
    """BlueZ remembers the services from before a firmware update."""
    hub = bluez.add_hub()
    hub.stale_services = True
    driver.connect()
    assert not driver.alerts


def test_finds_hub_that_is_still_connected(bluez, driver):
    hub = bluez.add_hub()
    driver.scan()
    bluez.do(hub.connect())
    (found,) = driver.scan()
    assert found.connected
    driver.session.connect_bluetooth(found)
    driver.wait_for(Runtime.IDLE)


def test_losing_the_hub_and_reconnecting(bluez, driver):
    hub = bluez.add_hub()
    hub.program = forever
    driver.connect()
    driver.run()
    driver.wait_for(Runtime.RUNNING)

    bluez.call(hub.disconnect)
    wait_until(lambda: driver.session.link == Link.CONNECTING)
    # it comes back by itself, and the program kept running without us
    driver.wait_for(Runtime.RUNNING)
    assert not driver.alerts


def test_losing_the_hub_for_good(bluez, driver, monkeypatch):
    monkeypatch.setattr("whybricks.hub.session.FIND_AGAIN_TIME", 1)
    hub = bluez.add_hub()
    driver.connect()

    def vanish():
        hub.disconnect()
        hub.advertising = False

    bluez.call(vanish)
    wait_until(lambda: driver.alerts)
    assert driver.alert_names == ["connection_lost"] and driver.session.link == Link.DISCONNECTED

    hub.advertising = True
    driver.session.reconnect_bluetooth()
    driver.wait_for(Runtime.IDLE)


def test_bad_connection_does_not_try_forever(bluez, driver):
    hub = bluez.add_hub()
    driver.connect()
    for _ in range(session.MAX_LOSSES):
        bluez.call(hub.disconnect)
        wait_until(lambda: driver.session.link == Link.CONNECTING)
        driver.wait_for(Runtime.IDLE)
    assert not driver.alerts
    bluez.call(hub.disconnect)
    wait_until(lambda: driver.alerts)
    assert driver.session.link == Link.DISCONNECTED


def test_hub_that_is_gone_without_a_word(bluez, driver, monkeypatch):
    """The system still calls it connected, for example after the computer slept."""
    monkeypatch.setattr(ble, "COMMAND_TIMEOUT", 0.3)
    monkeypatch.setattr(session, "CHECK_INTERVAL", 0.1)
    hub = bluez.add_hub()
    driver.connect()
    # asking doesn't disturb a hub that is fine
    wait_until(lambda: hub.reads > 10)
    assert driver.session.runtime == Runtime.IDLE and not driver.alerts
    hub.is_silent = True
    wait_until(lambda: driver.session.link == Link.CONNECTING)
    hub.is_silent = False
    driver.wait_for(Runtime.IDLE)


def test_frozen_app_lets_go(bluez, driver, monkeypatch):
    monkeypatch.setattr(session, "CHECK_INTERVAL", 0.1)
    monkeypatch.setattr(session, "MAX_FREEZE", 1.5)
    hub = bluez.add_hub()
    driver.connect()
    # without any events
    deadline = time.monotonic() + 10
    while hub.connected and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not hub.connected
    # and if it was only busy, it goes on
    wait_until(lambda: driver.session.link == Link.CONNECTING)
    driver.wait_for(Runtime.IDLE)
    assert hub.connected


APP = """
import os, sys, time
from PySide6.QtCore import QCoreApplication
from tests.conftest import SessionDriver
from whybricks.hub.runner import AsyncRunner
from whybricks.hub.session import HubSession
app = QCoreApplication([])
SessionDriver(HubSession(AsyncRunner())).connect()
print("connected", flush=True)
time.sleep(60)
"""


@pytest.mark.parametrize("sign", [signal.SIGKILL, signal.SIGSEGV] if sys.platform == "linux" else [])
def test_crashed_app_lets_go(bluez, driver, sign):
    """Without help, BlueZ would keep the hub, and no other computer could find it."""
    hub = bluez.add_hub()
    app = subprocess.Popen([sys.executable, "-c", APP], stdout=subprocess.PIPE, text=True)
    try:
        assert app.stdout.readline() == "connected\n"
        assert hub.connected and is_in_use(hub.address)
        app.send_signal(sign)
        wait_until(lambda: not hub.connected)
    finally:
        app.kill()
        app.communicate()
    # what it left behind doesn't stop others
    driver.connect()


def test_guard_of_an_app_that_hangs(bluez, driver):
    hub = bluez.add_hub()
    driver.scan()
    bluez.do(hub.connect())
    guard = subprocess.Popen(
        [sys.executable, "-I", "-m", "whybricks.hub.guard", "2"], stdin=subprocess.PIPE, bufsize=0
    )
    try:
        for _ in range(6):
            guard.stdin.write(f"{hub.address}\n".encode())
            time.sleep(0.5)
        assert hub.connected
        wait_until(lambda: not hub.connected)
        # a hub that was disconnected normally is not its business
        guard.stdin.write(b"\n")
        bluez.do(hub.connect())
        guard.stdin.close()
        assert guard.wait(10) == 0
        assert hub.connected
    finally:
        guard.kill()


def test_two_apps_do_not_share_a_hub(bluez, driver):
    hub = bluez.add_hub()
    driver.connect()
    other = SessionDriver(HubSession(driver.session.runner))
    other.session.connect_bluetooth(other.scan()[0])
    wait_until(lambda: other.alerts)
    assert other.alert_names == ["usb_in_use"]
    assert hub.connected and driver.session.runtime == Runtime.IDLE

    driver.session.disconnect_hub()
    wait_until(lambda: driver.session.link == Link.DISCONNECTED)
    other.connect()
    other.session.shutdown()


def test_closing_the_app_while_it_connects(bluez, driver):
    hub = bluez.add_hub()
    hub.hang_on_connect = 1
    driver.session.connect_bluetooth(driver.scan()[0])
    wait_until(lambda: not hub.hang_on_connect)
    driver.session.shutdown()
    assert not hub.connected and not is_in_use(hub.address)


def test_turning_off_the_hub_is_not_an_error(bluez, driver):
    hub = bluez.add_hub()
    driver.connect()

    def shut_down():
        hub.flags |= 1 << 8
        hub.send_status()
        bluez.loop.call_later(0.1, hub.disconnect)

    bluez.call(shut_down)
    wait_until(lambda: driver.session.link == Link.DISCONNECTED)
    assert not driver.alerts


def test_losing_the_hub_while_downloading_is_noticed_quickly(bluez, driver):
    hub = bluez.add_hub()
    driver.connect()
    hub.disconnect_after_commands = 3
    driver.run("x = 'some data'\n" * 500)
    wait_until(lambda: driver.session.link == Link.DISCONNECTED, 3)
    wait_until(lambda: driver.alerts, 3)
    assert driver.alert_names == ["disconnected"]


def test_hub_that_stops_responding(bluez, driver, monkeypatch):
    monkeypatch.setattr(ble, "COMMAND_TIMEOUT", 0.5)
    hub = bluez.add_hub()
    driver.connect()
    hub.ignore_commands = True
    driver.run()
    wait_until(lambda: driver.alerts)
    driver.wait_for(Runtime.IDLE)


def test_run_is_available_again_when_status_is_not_sent(bluez, driver):
    """The hub does not tell if a program ends right after it started."""
    hub = bluez.add_hub()
    driver.connect()
    hub.drop_status = True
    driver.run()
    wait_until(lambda: "hello" in driver.output)
    driver.wait_for(Runtime.IDLE)


def test_stop(bluez, driver):
    hub = bluez.add_hub()
    hub.program = forever
    driver.connect()
    driver.run()
    wait_until(lambda: "started" in driver.output)
    driver.wait_for(Runtime.RUNNING)
    driver.session.stop_program()
    driver.wait_for(Runtime.IDLE)
    assert not hub.running


def test_long_input_waits_for_the_program(bluez, driver):
    """The input buffer of the hub is small, but nothing may get lost."""
    hub = bluez.add_hub()
    hub.max_write_size = 21
    hub.program = echo
    driver.connect()
    driver.session.start_repl()
    driver.wait_for(Runtime.RUNNING)
    text = "".join(f"line {i}: žluťoučký kůň\r\n" for i in range(60))
    assert driver.session.send_input(text)
    wait_until(lambda: len(driver.output) >= len(text), 20)
    assert driver.output == text


def test_input_without_program(bluez, driver):
    bluez.add_hub()
    driver.connect()
    assert not driver.session.send_input("x")


def test_program_too_big(bluez, driver):
    hub = bluez.add_hub()
    hub.max_program_size = 50
    driver.connect()
    driver.run("x = 'some data that does not fit'\n" * 10)
    wait_until(lambda: driver.alerts)
    assert driver.alert_names == ["program_size"]
    driver.wait_for(Runtime.IDLE)
    assert not hub.commands


def test_compile_error(bluez, driver):
    hub = bluez.add_hub()
    driver.connect()
    driver.run("import helper", {"helper.py": "x = 1\nx = = 1"})
    # a module with syntax errors still has to be found
    wait_until(lambda: driver.alerts)
    name, values = driver.alerts[0]
    assert name == "compile_error"
    assert values["error"].location == ("helper.py", 2)
    driver.wait_for(Runtime.IDLE)
    assert not hub.commands


def test_firmware_notices(bluez, driver):
    hub = bluez.add_hub()
    hub.firmware = "4.0.0b8"
    hub.profile = "1.8.0"
    driver.connect()
    assert driver.alert_names == ["old_firmware", "new_profile"]


def test_profile_before_1_4(bluez, driver):
    hub = bluez.add_hub()
    hub.profile = "1.3.0"
    driver.connect()
    driver.run()
    wait_until(lambda: "hello" in driver.output)
    assert hub.commands[-1] == bytes([pb.Command.START_USER_PROGRAM])
    assert list(hub.modules()) == ["__main__"]


def test_app_exit_disconnects(bluez, driver):
    hub = bluez.add_hub()
    driver.connect()
    driver.session.shutdown()
    assert not hub.connected


def test_many_connections(bluez, driver):
    hub = bluez.add_hub()
    for i in range(12):
        driver.output = ""
        driver.connect()
        driver.run()
        wait_until(lambda: "hello" in driver.output)
        if i % 2:
            bluez.call(hub.disconnect)
            wait_until(lambda: driver.session.link != Link.CONNECTED)
            # by itself, until it was too often
            wait_until(
                lambda: driver.session.runtime == Runtime.IDLE or driver.session.link == Link.DISCONNECTED
            )
        driver.session.disconnect_hub()
        wait_until(lambda: driver.session.link == Link.DISCONNECTED)
    assert set(driver.alert_names) <= {"connection_lost"}


def test_lots_of_output_arrives_in_order(bluez, driver):
    hub = bluez.add_hub()
    text = "".join(f"{i} ů\r\n" for i in range(5000))

    async def talk(hub):
        hub.print(text)

    hub.program = talk
    driver.connect()
    driver.run()
    wait_until(lambda: len(driver.output) >= len(text), 30)
    assert driver.output == text
