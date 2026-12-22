import pytest

from tests.conftest import wait_until
from tests.fake_bluez import echo, forever
from whybricks.hub import ble
from whybricks.hub import protocol as pb
from whybricks.hub.session import Link, Runtime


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
    wait_until(lambda: driver.session.link == Link.DISCONNECTED)
    assert driver.alert_names == ["connection_lost"]

    driver.session.reconnect_bluetooth()
    # the program kept running without us
    driver.wait_for(Runtime.RUNNING)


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
            driver.session.disconnect_hub()
        else:
            bluez.call(hub.disconnect)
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
