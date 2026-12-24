"""Lets go of the hub if the app can't do that any more.

On Linux, the Bluetooth service keeps a hub connected after the app that wanted it crashed. No
other computer can find the hub then. Other systems close the connection with the app.

This is also a small program, that waits next to the app. It reads the address of the hub from
stdin, or an empty line if there is none. When the app ends without saying that, or is silent for
too long, it disconnects the hub.
"""

import asyncio
import hashlib
import logging
import os
import select
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from whybricks.constants import APP_ID, IS_PACKAGED

if TYPE_CHECKING:
    from PySide6.QtCore import QLockFile

logger = logging.getLogger(__name__)

# in seconds. The app says something every few seconds while it is connected.
SILENCE = 60
OPTION = "--guard"
# next to the packaged app
WORKER = "whybricks-worker"


def make_lock(address: str) -> "QLockFile":
    """Only one app can use a hub. If an app crashed, its lock doesn't count."""
    # the small program doesn't need this
    from PySide6.QtCore import QLockFile, QStandardPaths

    folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation)
    key = hashlib.sha256(address.lower().encode()).hexdigest()[:16]
    lock = QLockFile(f"{folder}/{APP_ID}-hub-{key}.lock")
    lock.setStaleLockTime(0)
    return lock


def is_in_use(address: str) -> bool:
    lock = make_lock(address)
    if lock.tryLock(0):
        lock.unlock()
        return False
    return True


class Guard:
    """The side of the app. Only used on the asyncio thread."""

    def __init__(self) -> None:
        self._process: subprocess.Popen | None = None
        self._address = ""

    def watch(self, address: str) -> None:
        self._address = address
        self.ping()

    def forget(self) -> None:
        self._address = ""
        self.ping()

    def ping(self) -> None:
        if sys.platform != "linux":
            return
        try:
            if self._address and (not self._process or self._process.poll() is not None):
                self._process = self._start()
            if self._process:
                self._process.stdin.write(f"{self._address}\n".encode())
        except OSError as e:
            # the connection works without it
            logger.warning("nobody guards the hub: %s", e)
            self._process = None

    def _start(self) -> subprocess.Popen:
        if IS_PACKAGED:
            command = [str(Path(sys.executable).with_name(WORKER)), OPTION]
        else:
            command = [sys.executable, "-I", "-m", "whybricks.hub.guard"]
        # signals for the app, such as Ctrl+C, are not for this one
        return subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, bufsize=0, start_new_session=True
        )


guard = Guard()


def main(silence: float = SILENCE) -> None:
    from whybricks.hub import bluez

    address = ""

    def disconnect() -> None:
        try:
            asyncio.run(asyncio.wait_for(bluez.disconnect_device(address), 20))
        except Exception as e:
            print(f"could not disconnect the hub: {e!r}", file=sys.stderr)

    stdin = sys.stdin.fileno()
    while True:
        # this clock stands still while the computer sleeps
        ready, _, _ = select.select([stdin], [], [], silence if address else None)
        data = os.read(stdin, 4096) if ready else b""
        if data:
            # pipes keep such short lines in one piece
            address = data.decode().split("\n")[-2]
            continue
        if address:
            disconnect()
        if ready:
            return
        # the app hangs, but it could come back
        address = ""


if __name__ == "__main__":
    main(*map(float, sys.argv[1:]))
