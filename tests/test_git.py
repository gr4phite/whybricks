import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from tests.conftest import wait_until
from tests.test_app import in_dialog, window  # noqa: F401
from whybricks import git
from whybricks.constants import VENDOR
from whybricks.ui.dialogs import TextDialog
from whybricks.ui.git_panel import CommitDialog

pytestmark = pytest.mark.skipif(not VENDOR.exists() or not git.is_installed(), reason="needs assets and git")


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    """Keeps the user's own configuration out of the tests, such as signing."""
    file = tmp_path / "gitconfig"
    file.write_text("[user]\nname = Test\nemail = test@example.com\n[init]\ndefaultBranch = main\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(file))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def server(tmp_path):
    path = tmp_path / "server" / "rover.git"
    path.mkdir(parents=True)
    git.run(path, "init", "--bare")
    return path


def make_project(path, files):
    path.mkdir(parents=True)
    git.init(path)
    for name, text in files.items():
        (path / name).parent.mkdir(exist_ok=True)
        (path / name).write_text(text)
    git.commit(path, "first", list(files))
    return path


def test_status(tmp_path):
    assert git.status(tmp_path) is None
    project = make_project(tmp_path / "a", {"main.py": "1", "old.py": "", "sub/lib.py": ""})
    assert git.status(project) == git.Status("main")
    (project / "main.py").write_text("2")
    (project / "old.py").unlink()
    (project / "with space ž.py").write_text("")
    (project / "sub" / "lib.py").write_text("x")
    assert git.status(project).changes == {
        "main.py": "M",
        "old.py": "D",
        "with space ž.py": "U",
        "sub/lib.py": "M",
    }
    # a project can be a part of a repository
    assert git.status(project / "sub").changes == {"lib.py": "M"}


def test_commit_only_chosen_files(tmp_path):
    # to git, the last one could also mean the first one
    project = make_project(tmp_path / "a", {"one.py": "", "two.py": "", "[o]ne.py": ""})
    for name in ("one.py", "two.py", "[o]ne.py"):
        (project / name).write_text("x")
    git.run(project, "add", "two.py")
    git.commit(project, "-m looks like an option", ["[o]ne.py"])
    assert git.status(project).changes == {"one.py": "M", "two.py": "M"}
    assert git.run(project, "log", "-1", "--format=%s").strip() == "-m looks like an option"


def test_push_and_pull(tmp_path, server):
    project = make_project(tmp_path / "a", {"main.py": "1\n"})
    git.add_remote(project, str(server))
    git.push(project)
    other = tmp_path / "b"
    git.clone(str(server), other)

    (other / "main.py").write_text("2\n")
    git.commit(other, "second", ["main.py"])
    assert git.status(other).ahead == 1
    git.push(other)
    git.pull(project)
    assert (project / "main.py").read_text() == "2\n"

    # different changes to the same line
    for path, text in ((other, "3\n"), (project, "4\n")):
        (path / "main.py").write_text(text)
        git.commit(path, "third", ["main.py"])
    git.push(other)
    with pytest.raises(git.ConflictError):
        git.pull(project)
    assert (project / "main.py").read_text() == "4\n"
    status = git.status(project)
    assert (status.changes, status.ahead, status.behind) == ({}, 1, 1)
    with pytest.raises(git.GitError, match="rejected"):
        git.push(project)


def test_branches(tmp_path, server):
    project = make_project(tmp_path / "a", {"main.py": ""})
    git.add_remote(project, str(server))
    git.create_branch(project, "claw/v2")
    git.push(project)
    git.switch(project, "main")
    git.push(project)
    git.clone(str(server), tmp_path / "b")
    assert sorted(git.branches(tmp_path / "b")) == ["claw/v2", "main"]
    git.switch(tmp_path / "b", "claw/v2")
    assert git.status(tmp_path / "b").upstream == "origin/claw/v2"
    assert git.is_valid_branch("a/b") and not git.is_valid_branch("a b") and not git.is_valid_branch("-f")


@pytest.mark.parametrize(
    "url, name",
    [
        ("https://codeberg.org/alex/rover.git", "rover"),
        ("git@github.com:alex/rover", "rover"),
        ("https://example.com/rover/", "rover"),
        ("rover", ""),
        ("--upload-pack=x/y", ""),
        ("https://example.com/..", ""),
        ("", ""),
    ],
)
def test_clone_name(url, name):
    assert git.clone_name(url) == name


def test_from_new_repository_to_server_and_back(window, server, monkeypatch):  # noqa: F811
    panel = window.git
    window.show_sidebar("explorer")
    window._storage.write("main.py", "")
    window._storage.write("notes.py", "")
    wait_until(lambda: not panel._timer.isActive())
    panel.init_button.click()
    wait_until(lambda: panel.status and len(panel.status.changes) == 2 and not panel.busy)
    assert panel.branch_button.text() == "main"
    assert window.explorer.changes["main.py"] == "U"

    window.editor_panel.open("main.py")
    QTest.keyClicks(window.editor_panel.editor, "x = 1")

    def commit(dialog: CommitDialog):
        dialog.boxes["notes.py"].setChecked(False)
        assert not dialog._accept.isEnabled()
        QTest.keyClicks(dialog.message, "Add a program")
        QTest.keyClick(dialog.message, Qt.Key.Key_Return)

    in_dialog(window, CommitDialog, commit)
    panel.commit_button.click()
    wait_until(lambda: panel.status.has_commits and not panel.busy)
    folder = window._storage.folder
    assert git.run(folder, "show", "HEAD:main.py") == "x = 1"
    assert panel.status.changes == {"notes.py": "U"}

    def enter_url(dialog: TextDialog):
        dialog.input.setText("nonsense")
        assert not dialog._accept.isEnabled()
        dialog.input.setText(str(server))
        dialog._finish()

    in_dialog(window, TextDialog, enter_url)
    panel.push_button.click()
    wait_until(lambda: panel.status.upstream == "origin/main" and not panel.busy)
    assert not panel.push_button.isEnabled()

    # a branch without the file
    git.run(folder, "branch", "empty")
    git.run(folder, "switch", "empty")
    git.run(folder, "rm", "main.py")
    git.run(folder, "commit", "-m", "remove")
    wait_until(lambda: window.editor_panel.active is None)
    panel.refresh()
    wait_until(lambda: panel.status.branch == "empty")
    menu = panel.make_branch_menu()
    next(a for a in menu.actions() if a.text() == "main").trigger()
    wait_until(lambda: panel.status.branch == "main" and not panel.busy)
    wait_until(lambda: window._storage.exists("main.py"))

    # and the same project from the server
    in_dialog(window, TextDialog, lambda d: d.input.setText(str(server)) or d._finish() or True)
    window.projects.clone_wanted.emit()
    wait_until(lambda: window._storage.folder.name == "rover")
    assert window._storage.names() == ["main.py"]
    assert not [t for t in window.toaster.toasts if t._intent == "danger"]


def test_errors_are_shown(window, tmp_path):  # noqa: F811
    window.git.init()
    wait_until(lambda: window.git.status and not window.git.busy)
    in_dialog(window, TextDialog, lambda d: d.input.setText(str(tmp_path / "nothing")) or d._finish() or True)
    window.git.clone()
    wait_until(lambda: window.toaster.get("git"))
    assert not (tmp_path / "projects" / "nothing").exists()
