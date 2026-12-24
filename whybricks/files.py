"""The programs in a project, which is a folder with normal files."""

import hashlib
import logging
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QLockFile, QObject, QSaveFile, QStandardPaths, QTimer, Signal

from whybricks.constants import APP_ID, APP_NAME
from whybricks.python.modules import EXTENSION

logger = logging.getLogger(__name__)


# opening a very large folder by accident should not freeze the app
MAX_FILES = 2000
# Windows doesn't replace a file while something else reads it, such as a virus scanner. In seconds.
SAVE_AGAIN = (0.02, 0.05, 0.1, 0.2, 0.3) if sys.platform == "win32" else ()
SKIPPED_FOLDERS = {"__pycache__", "node_modules", "site-packages"}


def projects_folder() -> Path:
    """Where new projects go."""
    if folder := os.environ.get("WHYBRICKS_FILES"):
        return Path(folder)
    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    return Path(documents) / APP_NAME


def default_project() -> Path:
    return projects_folder() / "My programs"


class FileStorage(QObject):
    """Files are named by their path in the project, for example lib/motors.py."""

    # files were added, removed or renamed
    list_changed = Signal()
    # another program changed the contents of a file
    changed_externally = Signal(str)
    renamed = Signal(str, str)
    # this app wrote a file
    saved = Signal()

    def __init__(self, folder: Path, parent: QObject | None = None):
        super().__init__(parent)
        self._watcher = QFileSystemWatcher(self)
        # editors often write files in several steps
        self._timer = QTimer(self, singleShot=True, interval=200)
        self._timer.timeout.connect(self._check)
        self._watcher.directoryChanged.connect(self._timer.start)
        self._watcher.fileChanged.connect(self._timer.start)
        self._locks: dict[str, QLockFile] = {}
        self.open_folder(folder)

    def open_folder(self, folder: Path) -> None:
        """Switches to another project. Close its files first."""
        folder.mkdir(parents=True, exist_ok=True)
        if watched := self._watcher.files() + self._watcher.directories():
            self._watcher.removePaths(watched)
        self.folder = folder.resolve()
        self._known: dict[str, str] = {}
        self._names = self._scan()
        self.list_changed.emit()

    @property
    def key(self) -> str:
        """Identifies the project in the settings."""
        return _digest(str(self.folder).encode())[:12]

    def _scan(self) -> list[str]:
        names: list[str] = []
        folders = []
        for root, subfolders, files in os.walk(self.folder):
            subfolders[:] = [
                f
                for f in subfolders
                if not f.startswith(".")
                and f not in SKIPPED_FOLDERS
                and not os.path.exists(os.path.join(root, f, "pyvenv.cfg"))
            ]
            folders.append(root)
            relative = Path(root).relative_to(self.folder)
            names += [
                (relative / f).as_posix()
                for f in files
                if f.endswith(EXTENSION) and self._is_inside(Path(root) / f)
            ]
            if len(names) > MAX_FILES or len(folders) > MAX_FILES:
                logger.warning("too many files, only showing some of them")
                break
        if new := set(folders) - set(self._watcher.directories()):
            self._watcher.addPaths(list(new))
        # files come before folders
        return sorted(names, key=lambda n: (n.count("/") > 0, n.lower()))

    def names(self) -> list[str]:
        return list(self._names)

    def exists(self, name: str) -> bool:
        return name in self._names

    def path(self, name: str) -> Path:
        # names come from dialogs that validate them, but also from imports
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError(f"invalid file name: {name!r}")
        return self.own_path(name)

    def own_path(self, name: str) -> Path:
        """A file in the project. Links could make us write anywhere, so they have to stay inside."""
        path = self.folder / name
        if not self._is_inside(path):
            raise PermissionError(f"{name} is a link to something outside of the project")
        return path

    def _is_inside(self, path: Path) -> bool:
        try:
            return path.resolve().is_relative_to(self.folder)
        except (OSError, RuntimeError, ValueError):
            return False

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
        path = self.path(name)
        for wait in (*SAVE_AGAIN, None):
            file = QSaveFile(str(path))
            if (
                file.open(QSaveFile.OpenModeFlag.WriteOnly)
                and file.write(data) == len(data)
                and file.commit()
            ):
                break
            if wait is None:
                raise OSError(file.errorString())
            time.sleep(wait)
        self._known[name] = digest
        self._refresh()
        self.saved.emit()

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
        # other users can write to the folder for temporary files, but not to this one
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation)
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
