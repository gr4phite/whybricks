"""Talks to the code completion process."""

import json
import logging
import sys
from collections.abc import Callable
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from whybricks.constants import VENDOR

logger = logging.getLogger(__name__)


# with the ones that somebody waits for first
KINDS = ("complete", "signature", "definition", "usages", "describe", "check", "hints")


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
        self._restarts = 0
        self._busy: tuple[int, str, Callable] | None = None
        # only the latest request of each kind matters
        self._waiting: dict[str, tuple[dict, Callable]] = {}

        self._process = QProcess(self)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONIOENCODING", "utf-8")
        environment.remove("PYTHONPATH")
        self._process.setProcessEnvironment(environment)
        self._process.readyReadStandardOutput.connect(self._read)
        self._process.readyReadStandardError.connect(self._log)
        self._process.finished.connect(self._finished)
        self._process.errorOccurred.connect(self._error)

    def start(self) -> None:
        self._set_status(CompletionStatus.LOADING)
        script = str(Path(__file__).with_name("completion_worker.py"))
        self._process.start(sys.executable, ["-P", script, str(VENDOR / "jedi")])

    def stop(self) -> None:
        self._process.finished.disconnect(self._finished)
        self._process.errorOccurred.disconnect(self._error)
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
        self._busy = (request["id"], kind, callback)
        self._process.write(json.dumps(request).encode() + b"\n")

    def _read(self) -> None:
        while self._process.canReadLine():
            message = json.loads(bytes(self._process.readLine()))
            if message.get("ready"):
                self._set_status(CompletionStatus.READY)
            elif self._busy and message["id"] == self._busy[0]:
                _, kind, callback = self._busy
                self._busy = None
                # something newer is on its way
                if kind not in self._waiting:
                    callback(message["result"])
            self._send_next()

    def _log(self) -> None:
        text = bytes(self._process.readAllStandardError()).decode(errors="replace").strip()
        logger.warning("completion: %s", text)

    def _error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._set_status(CompletionStatus.FAILED)

    def _finished(self) -> None:
        self._busy = None
        if self.status == CompletionStatus.READY and self._restarts < 3:
            self._restarts += 1
            self.start()
        else:
            self._set_status(CompletionStatus.FAILED)

    def _set_status(self, status: CompletionStatus) -> None:
        self.status = status
        self.status_changed.emit()
