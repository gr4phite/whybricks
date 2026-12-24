"""Keeps track of the connected hub and what it is doing."""

import asyncio
import codecs
import logging
import struct
import time
from enum import Enum, auto
from functools import reduce
from operator import xor

from PySide6.QtCore import QObject, QTimer, Signal

from whybricks.constants import FIRMWARE_VERSION
from whybricks.hub import ble, usb
from whybricks.hub import protocol as pb
from whybricks.hub.guard import guard
from whybricks.hub.runner import AsyncRunner, UiCaller
from whybricks.hub.transport import HubConnection, HubInUseError
from whybricks.python.modules import CompileError, compile_mpy, compile_multi_mpy

logger = logging.getLogger(__name__)

NEWEST_FIRMWARE = pb.parse_firmware_version(FIRMWARE_VERSION)

SHUTDOWN_FLAGS = 1 << 7 | 1 << 8


class Link(Enum):
    DISCONNECTED = auto()
    CONNECTING = auto()
    CONNECTED = auto()
    DISCONNECTING = auto()


class Transport(Enum):
    BLUETOOTH = auto()
    USB = auto()


class Runtime(Enum):
    DISCONNECTED = auto()
    UNKNOWN = auto()
    IDLE = auto()
    LOADING = auto()
    RUNNING = auto()
    STARTING_REPL = auto()
    STOPPING = auto()


# in seconds
CHECK_INTERVAL = 5
# without an answer, this many times in a row
MAX_SILENT_CHECKS = 2
# a frozen app should not keep the hub from everybody else
MAX_FREEZE = 45
# After this many losses in this many seconds, it is up to the user to try again.
MAX_LOSSES = 3
LOSS_TIME = 60
FIND_AGAIN_TIME = 15

# states that only end when the app is done, whatever status the hub reports
APP_STATES = (Runtime.LOADING, Runtime.STARTING_REPL, Runtime.STOPPING)


async def send(connection: HubConnection, data: bytes, patience: float = 1) -> None:
    """Sends a command, giving a busy hub some time to catch up."""
    deadline = time.monotonic() + patience
    while True:
        try:
            await connection.write_command(data)
            return
        except pb.CommandError as e:
            if e.code != pb.ErrorCode.BUSY or time.monotonic() > deadline:
                raise
        await asyncio.sleep(0.05)


class HubSession(QObject):
    # something about the connection or hub state is different now
    changed = Signal()
    # text for the terminal
    output = Signal(str)
    # name and values of a message for the user
    alert = Signal(str, dict)
    repl_started = Signal()

    def __init__(self, runner: AsyncRunner, parent: QObject | None = None):
        super().__init__(parent)
        self.runner = runner
        self._ui = UiCaller(self)

        self.link = Link.DISCONNECTED
        self.transport: Transport | None = None
        self.runtime = Runtime.DISCONNECTED
        self.info = pb.HubInfo()
        self.low_battery = False
        self.progress: float | None = None
        self.slot = 0

        self._connection: HubConnection | None = None
        self._last_flags = 0
        self._last_hub: ble.FoundHub | None = None
        self._user_disconnected = False
        # when it was lost lately, and the name if it is about to come back
        self._losses: list[float] = []
        self._lost = ""

        # shows that the user interface still works
        self._alive = time.monotonic()
        self._alive_timer = QTimer(self, interval=1000)
        self._alive_timer.timeout.connect(self._is_alive)
        self._alive_timer.start()

        # used on the asyncio thread only
        self._stdin: asyncio.Queue[str] = asyncio.Queue()
        self._checksums: asyncio.Queue[int] | None = None
        self._stdin_task: asyncio.Task | None = None
        self._check_task: asyncio.Task | None = None
        self._open_task: asyncio.Task | None = None
        self._heard = 0.0

        # A program can be over before the hub gets to tell us that it started.
        # The hub does not repeat an unchanged status, so stop waiting for it.
        self._settle_timer = QTimer(self, singleShot=True, interval=1000)
        self._settle_timer.timeout.connect(self._settle)

    # connecting

    def connect_bluetooth(self, hub: ble.FoundHub) -> None:
        if self.link != Link.DISCONNECTED:
            return
        self._last_hub = hub
        self._set_link(Link.CONNECTING, Transport.BLUETOOTH)
        self.runner.submit(self._open(ble.connect(hub)))

    def reconnect_bluetooth(self) -> None:
        if self.link != Link.DISCONNECTED or not self._last_hub:
            return
        self._set_link(Link.CONNECTING, Transport.BLUETOOTH)
        self.runner.submit(self._open(self._find_and_connect(self._last_hub)))

    async def _find_and_connect(self, hub: ble.FoundHub) -> HubConnection:
        found = asyncio.get_running_loop().create_future()

        def on_change(hubs: list[ble.FoundHub]) -> None:
            match = next((h for h in hubs if h.address == hub.address), None)
            if match and not found.done():
                found.set_result(match)

        scanner = ble.HubScanner(pb.PYBRICKS_SERVICE, on_change)
        try:
            await scanner.start()
            hub = await asyncio.wait_for(found, FIND_AGAIN_TIME)
        except TimeoutError as e:
            raise ble.ConnectFailedError("hub not found") from e
        finally:
            await scanner.stop()
        return await ble.connect(hub)

    def connect_usb(self, hub: usb.UsbHub, quiet: bool = False) -> None:
        """A quiet connection was not asked for, so don't bother the user."""
        if self.link != Link.DISCONNECTED:
            return
        self._set_link(Link.CONNECTING, Transport.USB)
        self.runner.submit(self._open(usb.connect(hub), quiet))

    async def _open(self, connecting, quiet: bool = False) -> None:
        connection = None
        self._open_task = asyncio.current_task()
        try:
            connection = await connecting
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            connection.on_event = lambda data: self._handle_event(data, decoder)
            connection.on_uart = lambda data: self._handle_uart(data, decoder)
            connection.on_disconnect = lambda: self._handle_disconnect(connection)
            self._stdin = asyncio.Queue()
            self._ui(lambda: self._did_connect(connection))
            await connection.start()
            self._stdin_task = asyncio.create_task(self._pump_stdin(connection))
            self._check_task = asyncio.create_task(self._keep_checking(connection))
        except asyncio.CancelledError:
            # the app closes
            if connection:
                connection.on_disconnect = lambda: None
                await connection.disconnect()
            raise
        except Exception as e:
            logger.warning("could not connect", exc_info=e)
            if connection:
                connection.on_disconnect = lambda: None
                await connection.disconnect()
            self._ui(lambda err=e: self._did_fail_to_connect(err, quiet))
        finally:
            self._open_task = None

    async def _keep_checking(self, connection: HubConnection) -> None:
        """Ends connections that only exist on one side.

        The system doesn't always tell that a hub is gone, for example after the computer slept.
        """
        silent = 0
        while connection.is_connected:
            await asyncio.sleep(CHECK_INTERVAL)
            guard.ping()
            if time.monotonic() - self._alive > MAX_FREEZE:
                logger.error("the app does not respond, so it lets go of the hub")
                break
            # downloads and other commands notice it themselves
            if self.runtime in APP_STATES or time.monotonic() - self._heard < CHECK_INTERVAL:
                silent = 0
                continue
            try:
                await connection.check()
                silent = 0
            except pb.DisconnectedError:
                break
            except Exception as e:
                silent += 1
                logger.warning("the hub does not answer: %r", e)
                if silent >= MAX_SILENT_CHECKS:
                    break
        # not in this task, because that one ends together with the connection
        self.runner.submit(connection.disconnect())

    def _is_alive(self) -> None:
        self._alive = time.monotonic()

    def _did_connect(self, connection: HubConnection) -> None:
        self._connection = connection
        self._user_disconnected = False
        self._lost = ""
        self.info = info = connection.info
        self._last_flags = 0
        self.runtime = Runtime.UNKNOWN
        self._settle_timer.start()
        self._set_link(Link.CONNECTED, self.transport)

        try:
            is_old = pb.parse_firmware_version(info.firmware) < NEWEST_FIRMWARE
        except ValueError:
            # somebody runs their own build and knows what they are doing
            is_old = False
        if is_old:
            self.alert.emit("old_firmware", {})
        if info.is_newer_than_app:
            self.alert.emit("new_profile", {"version": ".".join(map(str, info.profile))})

    def _did_fail_to_connect(self, err: Exception, quiet: bool) -> None:
        self._reset()
        lost, self._lost = self._lost, ""
        if lost:
            self.alert.emit("connection_lost", {"hub": lost})
            return
        if quiet:
            return
        match err:
            case ble.BluetoothUnavailableError():
                self.alert.emit("bluetooth_off" if err.powered_off else "no_bluetooth", {})
            case ble.MissingServiceError():
                self.alert.emit("missing_service", {"service": err.service, "hub": err.hub_name})
            case ble.ConnectFailedError() | pb.DisconnectedError() | TimeoutError():
                self.alert.emit("connect_failed", {})
            case usb.AccessDeniedError():
                self.alert.emit("usb_access_denied", {})
            case HubInUseError():
                self.alert.emit("usb_in_use", {})
            case usb.NotPybricksError():
                self.alert.emit("usb_not_pybricks", {})
            case _:
                self.alert.emit("unexpected_error", {"error": err})

    def disconnect_hub(self) -> None:
        if self.link != Link.CONNECTED:
            return
        self._user_disconnected = True
        self.runtime = Runtime.UNKNOWN
        self._settle_timer.stop()
        self._set_link(Link.DISCONNECTING, self.transport)
        self.runner.submit(self._connection.disconnect())

    def _handle_disconnect(self, connection: HubConnection) -> None:
        for task in (self._stdin_task, self._check_task):
            if task:
                task.cancel()
        self._stdin_task = self._check_task = None
        self._ui(lambda: self._did_disconnect(connection))

    def _did_disconnect(self, connection: HubConnection) -> None:
        if connection is not self._connection:
            return
        expected = self._user_disconnected or self._last_flags & SHUTDOWN_FLAGS
        busy = self.runtime in APP_STATES
        name, transport = self.info.name, self.transport
        self._reset()
        # a command that was in progress shows its own message
        if not expected and not busy and transport == Transport.BLUETOOTH:
            self._get_back(name)

    def _get_back(self, name: str) -> None:
        """Robots drive out of reach and come back. Only tells the user if that doesn't work."""
        now = time.monotonic()
        self._losses = [t for t in self._losses if now - t < LOSS_TIME] + [now]
        if len(self._losses) > MAX_LOSSES:
            self._losses.clear()
            self.alert.emit("connection_lost", {"hub": name})
            return
        self._lost = name
        self.reconnect_bluetooth()

    def _reset(self) -> None:
        self._connection = None
        self.runtime = Runtime.DISCONNECTED
        self.info = pb.HubInfo()
        self.low_battery = False
        self.progress = None
        self._settle_timer.stop()
        self._set_link(Link.DISCONNECTED, None)

    def _set_link(self, link: Link, transport: Transport | None) -> None:
        self.link = link
        self.transport = transport
        self.changed.emit()

    def shutdown(self) -> None:
        """Hubs stay connected and can't be found again unless we disconnect."""
        self._user_disconnected = True
        # Python can delete this on another thread, and Qt crashes if a timer still runs then
        self._alive_timer.stop()
        self._settle_timer.stop()
        if self.link == Link.CONNECTING:
            try:
                self.runner.submit(self._stop_opening()).result(12)
            except Exception as e:
                logger.warning("could not stop connecting: %s", e)
        if self._connection:
            connection, self._connection = self._connection, None
            try:
                self.runner.submit(connection.disconnect()).result(12)
            except Exception as e:
                logger.warning("could not disconnect: %s", e)

    async def _stop_opening(self) -> None:
        if task := self._open_task:
            task.cancel()
            await asyncio.wait({task})

    # events from the hub, on the asyncio thread

    def _handle_event(self, data: bytes, decoder: codecs.IncrementalDecoder) -> None:
        if not data:
            return
        self._heard = time.monotonic()
        match data[0]:
            case pb.Event.STATUS_REPORT if len(data) >= 5:
                flags, slot = pb.parse_status_report(data)
                self._ui(lambda: self._did_receive_status(flags, slot))
            case pb.Event.WRITE_STDOUT:
                self._emit_output(decoder.decode(data[1:]))
            case pb.Event.WRITE_APP_DATA | pb.Event.WRITE_TELEMETRY:
                pass
            case _:
                logger.warning("unknown event: %s", data.hex())

    def _handle_uart(self, data: bytes, decoder: codecs.IncrementalDecoder) -> None:
        if self._checksums is not None and len(data) == 1:
            self._checksums.put_nowait(data[0])
        elif self.info.legacy_stdio:
            self._emit_output(decoder.decode(data))

    def _emit_output(self, text: str) -> None:
        if text:
            self._ui(lambda: self.output.emit(text))

    def _did_receive_status(self, flags: int, slot: int) -> None:
        if self.link != Link.CONNECTED:
            return
        self._last_flags = flags
        self.slot = slot
        self.low_battery = bool(flags & pb.Status.BATTERY_LOW_VOLTAGE_WARNING)
        if self.runtime not in APP_STATES:
            self._apply_flags()
        self.changed.emit()

    def _apply_flags(self) -> None:
        running = self._last_flags & pb.Status.USER_PROGRAM_RUNNING
        self.runtime = Runtime.RUNNING if running else Runtime.IDLE

    def _settle(self) -> None:
        if self.runtime == Runtime.UNKNOWN and self.link == Link.CONNECTED:
            self._apply_flags()
            self.changed.emit()

    # commands

    def _begin(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.changed.emit()

    def _finish(self, connection: HubConnection, runtime: Runtime = Runtime.UNKNOWN) -> None:
        def finish() -> None:
            if connection is not self._connection or self.link != Link.CONNECTED:
                return
            self.progress = None
            self.runtime = runtime
            if runtime == Runtime.UNKNOWN:
                self._settle_timer.start()
            self.changed.emit()

        self._ui(finish)

    def _show_error(self, err: Exception) -> None:
        if isinstance(err, pb.DisconnectedError):
            self._ui(self._show_disconnected)
        else:
            logger.error("command failed", exc_info=err)
            self._ui(lambda: self.alert.emit("unexpected_error", {"error": err}))

    def _show_disconnected(self) -> None:
        if not self._user_disconnected:
            self.alert.emit("disconnected", {})

    @property
    def can_run(self) -> bool:
        return self.runtime == Runtime.IDLE and self.info.file_format is not None

    @property
    def can_start_repl(self) -> bool:
        return self.runtime == Runtime.IDLE and self.info.has_repl

    def run_program(self, path: str, script: str, files: dict[str, str]) -> None:
        """Compiles, downloads and starts a program.

        Args:
            path: The file name of the program.
            script: The contents of the program.
            files: All files that the program can import from.
        """
        if not self.can_run:
            return
        self._begin(Runtime.LOADING)
        self.runner.submit(self._run_program(self._connection, path, script, files, self.slot))

    async def _run_program(
        self, connection: HubConnection, path: str, script: str, files: dict[str, str], slot: int
    ) -> None:
        info = connection.info
        runtime = Runtime.UNKNOWN
        try:
            if info.file_format != pb.FileFormat.MULTI_MPY6:
                abi = 5 if info.file_format == pb.FileFormat.MPY5 else 6
                data = await asyncio.to_thread(compile_mpy, path, script, abi)
                await self._download_legacy(connection, data)
                return

            data = await asyncio.to_thread(
                compile_multi_mpy, path, script, files.get, info.legacy_main_module
            )
            if len(data) > info.max_program_size:
                values = {"actual": len(data), "max": info.max_program_size}
                self._ui(lambda: self.alert.emit("program_size", values))
                return

            # a size of 0 invalidates the program that is on the hub now
            await send(connection, pb.write_user_program_meta(0))
            chunk = info.max_write_size - 5
            for i in range(0, len(data), chunk):
                self._report_progress(i / len(data))
                await send(connection, pb.write_user_ram(i, data[i : i + chunk]))
            self._report_progress(1)
            await send(connection, pb.write_user_program_meta(len(data)))
            await send(connection, pb.start_user_program(None if info.legacy_start else slot))
        except CompileError as err:
            self._ui(lambda err=err: self.alert.emit("compile_error", {"error": err}))
        except Exception as err:
            self._show_error(err)
        finally:
            self._finish(connection, runtime)

    async def _download_legacy(self, connection: HubConnection, data: bytes) -> None:
        """Before profile v1.2.0, programs are sent over the UART service."""
        self._checksums = asyncio.Queue()

        async def write(payload: bytes, offset: int) -> None:
            for i in range(0, len(payload), pb.NUS_CHUNK):
                self._report_progress((offset + i) / len(data))
                await connection.write_uart(payload[i : i + pb.NUS_CHUNK])
            checksum = await asyncio.wait_for(self._checksums.get(), 1)
            if checksum != reduce(xor, payload, 0xFF):
                raise ValueError("the hub received the wrong data")

        try:
            await write(struct.pack("<I", len(data)), 0)
            for i in range(0, len(data), 100):
                await write(data[i : i + 100], i)
        finally:
            self._checksums = None

    def _report_progress(self, progress: float) -> None:
        def report() -> None:
            if self.runtime == Runtime.LOADING:
                self.progress = progress
                self.changed.emit()

        self._ui(report)

    def start_repl(self) -> None:
        if self.can_start_repl:
            self._begin(Runtime.STARTING_REPL)
            self.runner.submit(self._start_repl(self._connection))

    async def _start_repl(self, connection: HubConnection) -> None:
        info = connection.info
        try:
            if info.legacy_download:
                await connection.write_uart(b"    ")
            else:
                await send(connection, pb.start_repl(info.legacy_start))
            self._ui(self.repl_started.emit)
        except Exception as e:
            self._show_error(e)
        finally:
            self._finish(connection)

    def stop_program(self) -> None:
        if self.runtime == Runtime.RUNNING:
            self._begin(Runtime.STOPPING)
            self.runner.submit(self._stop_program(self._connection))

    async def _stop_program(self, connection: HubConnection) -> None:
        # don't make the user wait for input that the program will never read
        while not self._stdin.empty():
            self._stdin.get_nowait()
        try:
            await send(connection, pb.stop_user_program())
        except Exception as e:
            self._show_error(e)
        finally:
            self._finish(connection)

    async def reset_in_update_mode(self) -> None:
        """Restarts the hub, which disconnects it."""
        self._user_disconnected = True
        if self._connection:
            await self._connection.write_command_without_reply(pb.reset_in_update_mode())

    # input

    def send_input(self, text: str) -> bool:
        """Sends text to the program. Returns False if there is none."""
        if self.runtime != Runtime.RUNNING:
            return False
        self.runner.call(lambda: self._stdin.put_nowait(text))
        return True

    async def _pump_stdin(self, connection: HubConnection) -> None:
        queue, info = self._stdin, connection.info
        while True:
            text = await queue.get()
            # collect a bit more so that we don't send one byte at a time
            try:
                async with asyncio.timeout(0.02):
                    while len(text) < pb.NUS_CHUNK:
                        text += await queue.get()
            except TimeoutError:
                pass

            data = text.encode()
            try:
                if info.legacy_stdio:
                    for i in range(0, len(data), pb.NUS_CHUNK):
                        await connection.write_uart(data[i : i + pb.NUS_CHUNK])
                        # there is no flow control, so don't overrun the hub
                        await asyncio.sleep(0.1)
                else:
                    # the command itself takes one byte
                    size = info.max_write_size - 1
                    for i in range(0, len(data), size):
                        await self._write_stdin(connection, data[i : i + size])
            except pb.DisconnectedError:
                return
            except Exception as e:
                logger.warning("could not send input: %r", e)

    async def _write_stdin(self, connection: HubConnection, data: bytes) -> None:
        """The hub is busy for as long as the program has not read earlier input."""
        while True:
            try:
                await connection.write_command(pb.write_stdin(data))
                return
            except pb.CommandError as e:
                if e.code != pb.ErrorCode.BUSY or self.runtime != Runtime.RUNNING:
                    raise
            await asyncio.sleep(0.05)
