import os
import shutil
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tests.fake_bluez import FakeBlueZ
from whybricks.hub import ble
from whybricks.hub import protocol as pb
from whybricks.hub.runner import AsyncRunner
from whybricks.hub.session import HubSession, Runtime
from whybricks.ui.main_window import MainWindow

# The app ends with its window. Here, Python would delete old windows in the middle of other tests,
# and Qt can crash if something in them is still busy.
windows: list[MainWindow] = []
create_window = MainWindow.__init__


def create_and_keep(self: MainWindow, *args: object) -> None:
    windows.append(self)
    create_window(self, *args)


MainWindow.__init__ = create_and_keep


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


def wait_until(condition, timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out waiting"
        QApplication.processEvents()
        time.sleep(0.005)


@pytest.fixture
def bluez(tmp_path, monkeypatch):
    if not shutil.which("dbus-daemon"):
        pytest.skip("needs dbus-daemon")
    # hubs have the same address in each test, and tests can run at the same time
    locks = tmp_path / "run"
    locks.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(locks))
    fake = FakeBlueZ()
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", fake.start(tmp_path))
    yield fake
    fake.stop()


class SessionDriver:
    """Uses the session in the way that the user interface does."""

    def __init__(self, session: HubSession):
        self.session = session
        self.output = ""
        self.alerts: list[tuple[str, dict]] = []
        self.runtimes: list[Runtime] = []
        session.output.connect(self._add_output)
        session.alert.connect(lambda name, values: self.alerts.append((name, values)))
        session.changed.connect(lambda: self.runtimes.append(session.runtime))

    def _add_output(self, text: str) -> None:
        self.output += text

    @property
    def alert_names(self) -> list[str]:
        return [name for name, _ in self.alerts]

    def scan(self, count: int = 1, service: str = pb.PYBRICKS_SERVICE) -> list[ble.FoundHub]:
        found: list[ble.FoundHub] = []

        def on_change(hubs: list[ble.FoundHub]) -> None:
            found[:] = hubs

        scanner = ble.HubScanner(service, on_change)
        self.session.runner.submit(scanner.start()).result(10)
        try:
            wait_until(lambda: len(found) >= count)
        finally:
            self.session.runner.submit(scanner.stop()).result(10)
        return list(found)

    def connect(self) -> None:
        self.session.connect_bluetooth(self.scan()[0])
        wait_until(lambda: self.session.runtime == Runtime.IDLE)

    def run(self, script: str = "print('hi')", files: dict[str, str] | None = None) -> None:
        self.session.run_program("main_program.py", script, files or {})

    def wait_for(self, runtime: Runtime, timeout: float = 10) -> None:
        wait_until(lambda: self.session.runtime == runtime, timeout)


@pytest.fixture
def driver(app):
    runner = AsyncRunner()
    session = HubSession(runner)
    yield SessionDriver(session)
    session.shutdown()
    runner.stop()
