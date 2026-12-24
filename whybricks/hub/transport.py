"""Things that Bluetooth and USB connections have in common."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from whybricks.hub.protocol import DisconnectedError, HubInfo

T = TypeVar("T")


class HubInUseError(Exception):
    """Another app is connected to this hub."""


class HubConnection:
    """A connected hub.

    The callbacks run on the asyncio thread. on_disconnect is called exactly
    once, no matter which side closed the connection.
    """

    def __init__(self) -> None:
        self.info = HubInfo()
        self.on_event: Callable[[bytes], None] = lambda data: None
        self.on_uart: Callable[[bytes], None] = lambda data: None
        self.on_disconnect: Callable[[], None] = lambda: None
        self._closed = asyncio.Event()
        self._write_lock = asyncio.Lock()

    @property
    def is_connected(self) -> bool:
        return not self._closed.is_set()

    async def start(self) -> None:
        """Starts events. Set the callbacks first so that nothing is missed."""
        raise NotImplementedError

    async def write_command(self, data: bytes) -> None:
        """Sends a command and waits for the hub to accept it."""
        raise NotImplementedError

    async def write_command_without_reply(self, data: bytes) -> None:
        raise NotImplementedError

    async def write_uart(self, data: bytes) -> None:
        raise NotImplementedError

    async def check(self) -> None:
        """Asks the hub something, to see if it is still there. Raises an error if not."""
        raise NotImplementedError

    async def disconnect(self) -> None:
        raise NotImplementedError

    def _handle_closed(self) -> None:
        if not self._closed.is_set():
            self._closed.set()
            self.on_disconnect()

    async def _guard(self, operation: Awaitable[T], timeout: float) -> T:
        """Gives up on an operation as soon as the hub disconnects.

        Operating systems can take up to 30 seconds to report that a write
        failed because the hub is gone.
        """
        task = asyncio.ensure_future(operation)
        closed = asyncio.ensure_future(self._closed.wait())
        try:
            await asyncio.wait({task, closed}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                return task.result()
            if closed.done():
                raise DisconnectedError
            raise TimeoutError("the hub took too long to respond")
        finally:
            for t in (task, closed):
                if not t.done():
                    t.cancel()
