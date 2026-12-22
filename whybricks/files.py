"""The user's programs, stored as normal files in one folder."""

import hashlib
import logging
import os
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QLockFile, QObject, QSaveFile, QStandardPaths, QTimer, Signal

from whybricks.constants import APP_ID, APP_NAME
from whybricks.python.modules import EXTENSION

logger = logging.getLogger(__name__)


def default_folder() -> Path:
    if folder := os.environ.get("WHYBRICKS_FILES"):
        return Path(folder)
    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    return Path(documents) / APP_NAME


class FileStorage(QObject):
    # files were added, removed or renamed
    list_changed = Signal()
    # another program changed the contents of a file
    changed_externally = Signal(str)
    renamed = Signal(str, str)

    def __init__(self, folder: Path, parent: QObject | None = None):
        super().__init__(parent)
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self._known: dict[str, str] = {}
        self._locks: dict[str, QLockFile] = {}
        self._names = self._scan()

        self._watcher = QFileSystemWatcher(self)
        self._watcher.addPath(str(folder))
        # editors often write files in several steps
        self._timer = QTimer(self, singleShot=True, interval=200)
        self._timer.timeout.connect(self._check)
        self._watcher.directoryChanged.connect(self._timer.start)
        self._watcher.fileChanged.connect(self._timer.start)

    def _scan(self) -> list[str]:
        try:
            names = [p.name for p in self.folder.glob(f"*{EXTENSION}") if p.is_file()]
        except OSError as e:
            logger.error("could not list files: %s", e)
            return []
        return sorted(names, key=str.lower)

    def names(self) -> list[str]:
        return list(self._names)

    def exists(self, name: str) -> bool:
        return name in self._names

    def path(self, name: str) -> Path:
        # names come from dialogs that validate them, but also from imports
        if Path(name).name != name:
            raise ValueError(f"invalid file name: {name!r}")
        return self.folder / name

    def read(self, name: str) -> str:
        data = self.path(name).read_bytes()
        self._known[name] = _digest(data)
        # keep the text as is, but work with one kind of line ending
        return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")

    def write(self, name: str, text: str) -> None:
        """Replaces the file in one go, so that a crash can't leave half of it."""
        data = text.encode()
        digest = _digest(data)
        if self._known.get(name) == digest and self.path(name).exists():
            return
        file = QSaveFile(str(self.path(name)))
        if not file.open(QSaveFile.OpenModeFlag.WriteOnly):
            raise OSError(file.errorString())
        file.write(data)
        self._known[name] = digest
        if not file.commit():
            raise OSError(file.errorString())
        self._refresh()

    def delete(self, name: str) -> None:
        self.path(name).unlink()
        self._known.pop(name, None)
        self._refresh()

    def rename(self, old: str, new: str) -> None:
        if self.path(new).exists():
            raise FileExistsError(new)
        self.path(old).rename(self.path(new))
        if old in self._known:
            self._known[new] = self._known.pop(old)
        if old in self._locks:
            self.unlock(old)
            self.lock(new)
        self._names = self._scan()
        self.renamed.emit(old, new)
        self.list_changed.emit()

    def copy(self, source: str, target: str) -> None:
        self.write(target, self.read(source))

    def read_all(self) -> dict[str, str]:
        files = {}
        for name in self._names:
            try:
                files[name] = self.path(name).read_bytes().decode("utf-8-sig")
            except (OSError, UnicodeDecodeError) as e:
                logger.warning("skipping %s: %s", name, e)
        return files

    # a file can only be open in one window

    def lock(self, name: str) -> bool:
        if name in self._locks:
            return True
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.TempLocation)
        key = hashlib.sha256(str(self.path(name).resolve()).encode()).hexdigest()[:16]
        lock = QLockFile(f"{folder}/{APP_ID}-{key}.lock")
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            return False
        self._locks[name] = lock
        return True

    def unlock(self, name: str) -> None:
        if lock := self._locks.pop(name, None):
            lock.unlock()

    # changes from outside

    def watch(self, name: str) -> None:
        self._watcher.addPath(str(self.path(name)))

    def _refresh(self) -> None:
        names = self._scan()
        if names != self._names:
            self._names = names
            self.list_changed.emit()

    def _check(self) -> None:
        self._refresh()
        for name, digest in list(self._known.items()):
            try:
                current = _digest(self.path(name).read_bytes())
            except OSError:
                continue
            # replaced files are no longer watched
            if str(self.path(name)) not in self._watcher.files():
                self.watch(name)
            if current != digest:
                self._known[name] = current
                self.changed_externally.emit(name)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
