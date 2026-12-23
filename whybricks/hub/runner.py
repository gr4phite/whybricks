"""Runs asyncio on its own thread.

The user interface can be busy for a while, for example when painting lots of
output or loading the docs. Bluetooth must not have to wait for that.
"""

import asyncio
import logging
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import Future

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)


class AsyncRunner:
    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self._is_stopped = False
        self._thread = threading.Thread(target=self._run, name="hub-io", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, coro: Coroutine) -> Future:
        if self._is_stopped:
            # the app closes, and nobody waits for this any more
            coro.close()
            future = Future()
            future.cancel()
            return future
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        future.add_done_callback(_log_error)
        return future

    def in_thread(self, fn: Callable) -> Future:
        """For work that would block everything else."""
        return self.submit(asyncio.to_thread(fn))

    def call(self, fn: Callable, *args: object) -> None:
        self.loop.call_soon_threadsafe(fn, *args)

    def stop(self) -> None:
        self._is_stopped = True
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(2)


def _log_error(future: Future) -> None:
    if not future.cancelled() and future.exception():
        logger.error("background task failed", exc_info=future.exception())


class UiCaller(QObject):
    """Calls functions on the thread that created this object."""

    _called = Signal(object)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._called.connect(self._run)

    def __call__(self, fn: Callable[[], None]) -> None:
        self._called.emit(fn)

    def _run(self, fn: Callable[[], None]) -> None:
        fn()
