"""Keeps the app alive when something goes wrong, and remembers what it was."""

import faulthandler
import gc
import logging
import logging.handlers
import sys
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, QStandardPaths, QTimer

from whybricks.constants import APP_ID

logger = logging.getLogger(__name__)

LOG_SIZE = 1_000_000
# the same mistake can happen many times a second, for example while something moves
QUIET_TIME = 30
COLLECT_INTERVAL = 5_000
# generation 0 and 1 are quick, everything takes longer
FULL_COLLECT_EVERY = 24


def log_folder() -> Path:
    state = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericStateLocation)
    return Path(state or Path.home() / ".local" / "state") / APP_ID


def start_log() -> None:
    """Writes warnings to a file, and also where it was if the whole process crashes."""
    folder = log_folder()
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        handler = logging.handlers.RotatingFileHandler(
            folder / "log.txt", maxBytes=LOG_SIZE, backupCount=2, encoding="utf-8"
        )
        handler.setLevel(logging.WARNING)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logging.getLogger().addHandler(handler)
        # it has to stay open for as long as the app runs
        faulthandler.enable((folder / "crash.txt").open("a", encoding="utf-8"))
    except OSError as e:
        logger.warning("no log file: %s", e)


def install_hooks(show: Callable[[BaseException], None]) -> None:
    """Errors that nobody expected are logged and shown, and the app goes on."""
    last: dict[str, float] = {}

    def handle(error: BaseException) -> None:
        if isinstance(error, KeyboardInterrupt | SystemExit):
            return
        # the same place counts as the same mistake
        frames = traceback.extract_tb(error.__traceback__)
        place = f"{type(error).__name__} {frames[-1].filename}:{frames[-1].lineno}" if frames else repr(error)
        now = time.monotonic()
        if now - last.get(place, -QUIET_TIME) < QUIET_TIME:
            return
        if len(last) > 100:
            last.clear()
        last[place] = now
        logger.error("unexpected error", exc_info=error)
        try:
            show(error)
        except Exception as e:
            logger.error("could not show the error", exc_info=e)

    sys.excepthook = lambda kind, error, trace: handle(error)
    threading.excepthook = lambda values: logger.error(
        "error in thread %s", values.thread, exc_info=values.exc_value
    )
    sys.unraisablehook = lambda values: logger.error("unraisable error", exc_info=values.exc_value)


class GarbageCollector(QObject):
    """Frees memory only on the thread of the user interface.

    Python does this on whatever thread is running at the time. Widgets that are
    deleted on the Bluetooth thread crash the app, but only sometimes.
    """

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        gc.disable()
        self._count = 0
        self._timer = QTimer(self, interval=COLLECT_INTERVAL)
        self._timer.timeout.connect(self._collect)
        self._timer.start()

    def _collect(self) -> None:
        self._count += 1
        gc.collect(2 if self._count % FULL_COLLECT_EVERY == 0 else 1)
