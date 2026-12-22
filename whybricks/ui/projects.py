"""Switching between projects and making new ones."""

import json
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import QFileDialog, QMenu, QWidget

from whybricks import git
from whybricks.files import default_project, projects_folder
from whybricks.i18n import tr
from whybricks.ui.dialogs import TextDialog
from whybricks.ui.theme import icon

MAX_RECENT = 10


def recent_projects(settings: QSettings) -> list[Path]:
    """Projects that still exist, the last one first."""
    try:
        paths = json.loads(settings.value("projects/recent", "[]"))
    except ValueError:
        paths = []
    return [Path(p) for p in paths if Path(p).is_dir()]


def last_project(settings: QSettings) -> Path:
    return next(iter(recent_projects(settings)), default_project())


def remember_project(settings: QSettings, folder: Path) -> None:
    others = [p for p in recent_projects(settings) if p != folder]
    settings.setValue("projects/recent", json.dumps([str(p) for p in [folder, *others]][:MAX_RECENT]))


def check_project_name(name: str) -> str:
    if not name:
        return tr("projects.nameEmpty")
    if name.startswith(".") or "/" in name or "\\" in name:
        return tr("projects.nameInvalid")
    if (projects_folder() / name).exists():
        return tr("projects.nameTaken")
    return ""


class ProjectMenu(QObject):
    chosen = Signal(Path)
    clone_wanted = Signal()

    def __init__(self, window: QWidget, settings: QSettings):
        super().__init__(window)
        self._window = window
        self._settings = settings

    def make(self, current: Path) -> QMenu:
        menu = QMenu(self._window)
        menu.setToolTipsVisible(True)
        for folder in recent_projects(self._settings):
            name = "tick" if folder == current else "blank"
            action = menu.addAction(icon(name), folder.name.replace("&", "&&"))
            action.setToolTip(str(folder))
            action.triggered.connect(lambda _, folder=folder: self.chosen.emit(folder))
        menu.addSeparator()
        menu.addAction(icon("folder-new"), tr("projects.new")).triggered.connect(lambda: self.create())
        menu.addAction(icon("folder-open"), tr("projects.open")).triggered.connect(lambda: self.open())
        if git.is_installed():
            clone = menu.addAction(icon("cloud-download"), tr("projects.clone"))
            clone.triggered.connect(lambda: self.clone_wanted.emit())
        return menu

    def create(self) -> None:
        name = TextDialog(
            self._window,
            tr("projects.new.title"),
            tr("projects.new.label"),
            tr("projects.new.action"),
            check_project_name,
            tr("projects.new.help", folder=projects_folder()),
        ).exec()
        if name:
            self.chosen.emit(projects_folder() / name)

    def open(self) -> None:
        folder = QFileDialog.getExistingDirectory(self._window, "", str(projects_folder()))
        if folder:
            self.chosen.emit(Path(folder))
