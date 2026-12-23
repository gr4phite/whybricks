"""Talks to the code completion process."""

import json
import logging
import sys
import time
from collections.abc import Callable
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from whybricks.constants import IS_PACKAGED, VENDOR

logger = logging.getLogger(__name__)


# with the ones that somebody waits for first
KINDS = ("complete", "signature", "definition", "usages", "describe", "check", "hints")


# next to the packaged app
WORKER = "whybricks-worker"
# ms for one answer
MAX_TIME = 20_000
# this many crashes in this many seconds mean that it will not get better
MAX_CRASHES = 3
CRASH_TIME = 120


class CompletionStatus(Enum):
    UNKNOWN = auto()
    LOADING = auto()
    READY = auto()
    FAILED = auto()


class CompletionEngine(QObject):
    status_changed = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.status = CompletionStatus.UNKNOWN
        # where the modules of the user are
        self.folders: list[str] = []
        self._count = 0
        # when it crashed lately
        self._crashes: list[float] = []
        self._busy: tuple[dict, str, Callable] | None = None
        # only the latest request of each kind matters
        self._waiting: dict[str, tuple[dict, Callable]] = {}

        # some code can keep it busy forever
        self._watchdog = QTimer(self, singleShot=True, interval=MAX_TIME)
        self._watchdog.timeout.connect(self._process_hangs)
        self._process = QProcess(self)
        environment = QProcessEnvironment.systemEnvironment()
        self._process.setProcessEnvironment(environment)
        self._process.readyReadStandardOutput.connect(self._read)
        self._process.readyReadStandardError.connect(self._log)
        self._process.finished.connect(self._finished)
        self._process.errorOccurred.connect(self._error)

    def start(self) -> None:
        self._set_status(CompletionStatus.LOADING)
        if IS_PACKAGED:
            program = Path(sys.executable)
            program, options = program.with_name(f"{WORKER}{program.suffix}"), []
        else:
            script = str(Path(__file__).with_name("completion_worker.py"))
            program, options = sys.executable, ["-I", "-X", "utf8", script]
        self._process.start(str(program), [*options, str(VENDOR / "jedi")])

    def stop(self) -> None:
        self._process.finished.disconnect(self._finished)
        self._process.errorOccurred.disconnect(self._error)
        self._watchdog.stop()
        self._process.kill()
        self._process.waitForFinished(1000)

    def request(
        self,
        kind: str,
        code: str,
        line: int,
        column: int,
        callback: Callable[[object], None],
        **values: object,
    ) -> None:
        """Asks for one of the KINDS. Line and column start at 1.

        The callback is not called if another request replaces this one.
        """
        self._count += 1
        request = {"id": self._count, "kind": kind, "code": code, "line": line, "column": column}
        request |= {"folders": self.folders, **values}
        self._waiting[kind] = (request, callback)
        self._send_next()

    def cancel(self, kind: str) -> None:
        self._waiting.pop(kind, None)
        if self._busy and self._busy[1] == kind:
            self._busy = (*self._busy[:2], lambda result: None)

    def _send_next(self) -> None:
        if self.status != CompletionStatus.READY or self._busy or not self._waiting:
            return
        kind = min(self._waiting, key=KINDS.index)
        request, callback = self._waiting.pop(kind)
        self._busy = (request, kind, callback)
        self._watchdog.start()
        self._process.write(json.dumps(request).encode() + b"\n")

    def _read(self) -> None:
        while self._process.canReadLine():
            try:
                message = json.loads(bytes(self._process.readLine().data()))
            except ValueError:
                continue
            if message.get("ready"):
                self._set_status(CompletionStatus.READY)
            elif self._busy and message["id"] == self._busy[0]["id"]:
                _, kind, callback = self._busy
                self._busy = None
                self._watchdog.stop()
                # something newer is on its way
                if kind not in self._waiting:
                    callback(message["result"])
            self._send_next()

    def _log(self) -> None:
        text = bytes(self._process.readAllStandardError()).decode(errors="replace").strip()
        logger.warning("completion: %s", text)

    def _process_hangs(self) -> None:
        logger.warning("completion takes too long: %s", self._busy and self._busy[1])
        self._process.kill()

    def _error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._set_status(CompletionStatus.FAILED)

    def _finished(self) -> None:
        busy, self._busy = self._busy, None
        self._watchdog.stop()
        now = time.monotonic()
        self._crashes = [t for t in self._crashes if now - t < CRASH_TIME]
        # it leaves by itself, without an error, to start over with less memory
        if self._process.exitCode() or self._process.exitStatus() == QProcess.ExitStatus.CrashExit:
            self._crashes.append(now)
        elif busy:
            # it was already leaving when this was sent
            request, kind, callback = busy
            self._waiting.setdefault(kind, (request, callback))
        if self.status == CompletionStatus.READY and len(self._crashes) <= MAX_CRASHES:
            self.start()
        else:
            self._set_status(CompletionStatus.FAILED)

    def _set_status(self, status: CompletionStatus) -> None:
        self.status = status
        self.status_changed.emit()
