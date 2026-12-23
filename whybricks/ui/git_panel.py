"""The row below the file list with the branch, commit, pull and push."""

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSettings, QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QMenu, QVBoxLayout, QWidget

from whybricks import git
from whybricks.files import FileStorage, projects_folder
from whybricks.hub.runner import AsyncRunner, UiCaller
from whybricks.i18n import tr
from whybricks.settings import read_json
from whybricks.ui.dialogs import TextDialog
from whybricks.ui.theme import icon
from whybricks.ui.widgets import (
    Dialog,
    Divider,
    DropButton,
    IconButton,
    MenuButton,
    Spinner,
    Toast,
    Toaster,
    button,
    label,
    new_menu,
    scrollable,
)

logger = logging.getLogger(__name__)

LETTERS = {"U": "git.new", "A": "git.new", "D": "git.deleted", "!": "git.conflict"}


class CommitDialog(Dialog):
    """Returns the message and the files to commit."""

    def __init__(self, window: QWidget, changes: dict[str, str]):
        super().__init__(window, tr("git.commit"))
        self.body.addWidget(label(tr("git.message"), "heading"))
        self.message = QLineEdit()
        self.message.setAccessibleName(tr("git.message"))
        self.message.textChanged.connect(self._update)
        self.message.returnPressed.connect(self._finish)
        self.body.addWidget(self.message)
        self.body.addSpacing(8)
        self.body.addWidget(label(tr("git.files"), "heading"))
        content = QWidget()
        rows = QVBoxLayout(content)
        rows.setContentsMargins(0, 0, 0, 0)
        self.boxes: dict[str, QCheckBox] = {}
        for path, letter in sorted(changes.items()):
            box = QCheckBox(f"{path}  ({tr(LETTERS.get(letter, 'git.changed'))})".replace("&", "&&"))
            box.setChecked(True)
            box.toggled.connect(self._update)
            rows.addWidget(box)
            self.boxes[path] = box
        rows.addStretch()
        area = scrollable(content)
        area.setFixedHeight(min(260, 28 * len(changes) + 8))
        self.body.addWidget(area)
        self._accept = button(tr("git.commit"), self._finish, "primary")
        self.add_buttons(self._accept)
        self._update()

    @property
    def paths(self) -> list[str]:
        return [path for path, box in self.boxes.items() if box.isChecked()]

    def _update(self) -> None:
        self._accept.setEnabled(bool(self.message.text().strip() and self.paths))

    def _finish(self) -> None:
        if self._accept.isEnabled():
            self.accept((self.message.text().strip(), self.paths))


class TrustDialog(Dialog):
    """Asks if a repository from somebody else may run its commands."""

    def __init__(self, window: QWidget, commands: git.Commands):
        super().__init__(window, tr("git.trust.title"), "warning-sign", 480)
        self.body.addWidget(label(tr("git.trust.text")))
        names = [n if len(n) < 80 else f"{n[:80]}…" for n in commands.names[:12]]
        self.body.addWidget(label("\n".join(names), "callout"))
        self.body.addWidget(label(tr("git.trust.help"), "help"))
        self._keep = button(tr("git.trust.keep"), self.reject, "primary")
        self.add_buttons(button(tr("git.trust.allow"), self.accept, "danger"), self._keep)

    def focus_first(self) -> None:
        self._keep.setFocus()


class GitPanel(QWidget):
    changes_updated = Signal(dict)
    # files have to be on disk before git looks at them
    save_wanted = Signal()
    cloned = Signal(Path)

    def __init__(
        self,
        window: QWidget,
        storage: FileStorage,
        runner: AsyncRunner,
        toaster: Toaster,
        settings: QSettings,
    ):
        super().__init__()
        self._window = window
        self._storage = storage
        self._runner = runner
        self._toaster = toaster
        self._settings = settings
        # what the repository would run, if the user did not allow it yet
        self.blocked: git.Commands | None = None
        self._ui = UiCaller(self)
        self.status: git.Status | None = None
        self.busy = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 6)
        layout.setSpacing(5)
        layout.addWidget(Divider())
        row = QHBoxLayout()
        row.setSpacing(0)
        self.init_button = MenuButton("git-repo", tr("git.init"), self.init)
        self.branch_button = DropButton("git-branch", tr("git.switch"), self._show_branches)
        self.trust_button = MenuButton("warning-sign", tr("git.blocked"), self.ask_trust)
        self._spinner = Spinner(16)
        self.commit_button = IconButton("git-commit", tr("git.commit"), self.commit)
        self.pull_button = IconButton("arrow-down", tr("git.pull"), self.pull)
        self.push_button = IconButton("arrow-up", tr("git.push"), self.push)
        row.addWidget(self.init_button)
        row.addWidget(self.trust_button)
        row.addWidget(self.branch_button, 1)
        row.addWidget(self._spinner)
        for b in (self.commit_button, self.pull_button, self.push_button):
            row.addWidget(b)
        layout.addLayout(row)

        # files are often written in quick succession
        self._timer = QTimer(self, singleShot=True, interval=400)
        self._timer.timeout.connect(self._refresh)
        self.setVisible(git.is_installed())
        if git.is_installed():
            for signal in (storage.saved, storage.list_changed, storage.changed_externally):
                signal.connect(self.refresh)
        self._update()

    # status

    def refresh(self, *_: object) -> None:
        if git.is_installed() and not self.busy:
            self._timer.start()

    def _refresh(self) -> None:
        folder = self._storage.folder

        def done(result: object, error: Exception | None) -> None:
            if folder != self._storage.folder:
                return
            if error:
                logger.warning("no git status: %s", error)
            self.status, self.blocked = result or (None, None)
            self._update()

        trusted = self._trusted()

        def look() -> tuple[git.Status | None, git.Commands | None]:
            # even asking for the status can run something
            commands = git.find_commands(folder)
            if commands and trusted.get(str(folder)) != commands.digest:
                return None, commands
            return git.status(folder), None

        self._run(look, done)

    def _trusted(self) -> dict[str, str]:
        return read_json(self._settings, "git/trusted", {})

    def ask_trust(self) -> None:
        """Lets the user decide about a repository that can run commands."""
        if self.blocked and TrustDialog(self._window, self.blocked).exec():
            trusted = self._trusted() | {str(self._storage.folder): self.blocked.digest}
            self._settings.setValue("git/trusted", json.dumps(trusted))
            self._refresh()

    def _run(self, function: Callable[[], object], done: Callable[[object, Exception | None], None]) -> None:
        async def run() -> None:
            result = error = None
            try:
                result = await asyncio.to_thread(function)
            except Exception as e:
                error = e
            self._ui(lambda: done(result, error))

        self._runner.submit(run())

    def _update(self) -> None:
        status = self.status
        self.init_button.setVisible(status is None and not self.blocked)
        self.trust_button.setVisible(self.blocked is not None)
        self.init_button.setEnabled(not self.busy)
        self._spinner.setVisible(self.busy)
        for b in (self.branch_button, self.commit_button, self.pull_button, self.push_button):
            b.setVisible(status is not None)
        if status:
            self.branch_button.setText(status.branch or tr("git.noBranch"))
            self.branch_button.setEnabled(not self.busy)
            self.commit_button.set_state(not self.busy and bool(status.changes), len(status.changes))
            self.pull_button.set_state(not self.busy and bool(status.upstream), status.behind)
            can_push = status.has_commits and status.branch and (status.ahead or not status.upstream)
            self.push_button.set_state(not self.busy and bool(can_push), status.ahead)
        self.changes_updated.emit(status.changes if status else {})

    # actions

    def _start(self, function: Callable[..., None], *arguments: object, done: str = "") -> None:
        """Runs something in the project and tells the user if it fails."""
        if self.busy:
            return
        self.save_wanted.emit()
        self.busy = True
        self._update()
        folder = self._storage.folder

        def finish(_: object, error: Exception | None) -> None:
            self.busy = False
            self._refresh()
            if error:
                self._show_error(error)
            elif done:
                self._show(tr(done))

        self._run(lambda: function(folder, *arguments), finish)

    def _show(self, text: str) -> None:
        toast = Toast(self._toaster, "primary")
        toast.add_text(text)
        self._toaster.show_toast(toast, "git")

    def _show_error(self, error: Exception) -> None:
        logger.warning("git failed: %s", error)
        toast = Toast(self._toaster, "danger")
        if isinstance(error, git.ConflictError):
            toast.add_text(tr("git.conflictMessage"))
        else:
            toast.add_text(tr("git.failed"))
            toast.add_code(str(error))
        self._toaster.show_toast(toast, "git", 0)

    def init(self) -> None:
        self._start(git.init)

    def commit(self) -> None:
        self.save_wanted.emit()
        if self.status and self.status.changes:
            if result := CommitDialog(self._window, self.status.changes).exec():
                self._start(git.commit, *result)

    def pull(self) -> None:
        self._start(git.pull, done="git.pulled")

    def push(self) -> None:
        if self.status.has_remote:
            self._start(git.push, done="git.pushed")
            return
        url = self._ask_url(tr("git.publish"), tr("git.push"), tr("git.publishHelp"), self._check_url)
        if url:

            def publish(folder: Path) -> None:
                git.add_remote(folder, url)
                git.push(folder)

            self._start(publish, done="git.pushed")

    def _check_url(self, url: str) -> str:
        return "" if git.clone_name(url) else tr("git.badUrl")

    def _ask_url(self, title: str, action: str, help_text: str, check: Callable[[str], str]) -> str | None:
        placeholder = "https://codeberg.org/name/project.git"
        return TextDialog(self._window, title, tr("git.url"), action, check, help_text, placeholder).exec()

    # branches

    def _show_branches(self) -> None:
        self.make_branch_menu().exec(self.branch_button.mapToGlobal(self.branch_button.rect().topLeft()))

    def make_branch_menu(self) -> QMenu:
        menu = new_menu(self._window)
        try:
            names = git.branches(self._storage.folder)
        except git.GitError as e:
            self._show_error(e)
            names = []
        for name in names:
            action = menu.addAction(icon("tick" if name == self.status.branch else "blank"), name)
            action.triggered.connect(lambda _, name=name: self.switch(name))
        menu.addSeparator()
        menu.addAction(icon("git-new-branch"), tr("git.newBranch")).triggered.connect(
            lambda: self.create_branch(names)
        )
        return menu

    def switch(self, name: str) -> None:
        if name != self.status.branch:
            self._start(git.switch, name)

    def create_branch(self, existing: list[str]) -> None:
        def check(name: str) -> str:
            if name in existing:
                return tr("git.branchTaken")
            return "" if name and git.is_valid_branch(name) else tr("git.badBranch")

        title, action = tr("git.newBranch.title"), tr("projects.new.action")
        if name := TextDialog(self._window, title, tr("projects.new.label"), action, check).exec():
            self._start(git.create_branch, name)

    # cloning

    def clone(self) -> None:
        def check(url: str) -> str:
            if not (name := git.clone_name(url)):
                return tr("git.badUrl")
            return tr("projects.nameTaken") if (projects_folder() / name).exists() else ""

        help_text = tr("projects.new.help", folder=projects_folder())
        url = self._ask_url(tr("git.clone.title"), tr("git.clone.action"), help_text, check)
        if not url:
            return
        folder = projects_folder() / git.clone_name(url)
        toast = Toast(self._toaster, "primary", "cloud-download")
        toast.add_text(tr("git.cloning", name=folder.name))
        self._toaster.show_toast(toast, "clone", 0)

        def done(_: object, error: Exception | None) -> None:
            self._toaster.dismiss("clone")
            if error:
                self._show_error(error)
            else:
                self.cloned.emit(folder)

        self._run(lambda: git.clone(url, folder), done)
