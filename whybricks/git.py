"""Runs the git that is installed on this computer.

That way, credentials, keys, commit signing and hooks work as they do in a terminal.
"""

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

LOCAL_TIMEOUT = 60
# signing a commit or logging in can wait for the user
SLOW_TIMEOUT = 600


class GitError(Exception):
    pass


class ConflictError(GitError):
    """The same lines were changed here and on the server."""


@dataclass
class Status:
    # empty if no commit is checked out by name
    branch: str = ""
    has_commits: bool = True
    has_remote: bool = False
    upstream: str = ""
    ahead: int = 0
    behind: int = 0
    # path in the project -> letter as shown by git, or U if it is new
    changes: dict[str, str] = field(default_factory=dict)


def is_installed() -> bool:
    return shutil.which("git") is not None


def run(folder: Path, *arguments: str, timeout: float = LOCAL_TIMEOUT) -> str:
    environment = {
        **os.environ,
        # nobody can answer a question in a terminal that is not there
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_EDITOR": "true",
        "LC_ALL": "C.UTF-8",
    }
    try:
        process = subprocess.run(
            ["git", *arguments],
            cwd=folder,
            env=environment,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            start_new_session=True,
        )
    except subprocess.TimeoutExpired as e:
        raise GitError("git took too long") from e
    if process.returncode:
        output = process.stderr or process.stdout
        raise GitError(output.decode(errors="replace").strip() or f"git {arguments[0]} failed")
    return process.stdout.decode(errors="surrogateescape")


def is_repository(folder: Path) -> bool:
    try:
        return run(folder, "rev-parse", "--is-inside-work-tree").strip() == "true"
    except GitError:
        return False


def status(folder: Path) -> Status | None:
    """Returns None if the project is not in a repository."""
    if not is_repository(folder):
        return None
    prefix = run(folder, "rev-parse", "--show-prefix").rstrip("\n")
    result = Status(has_remote=bool(run(folder, "remote").strip()))
    arguments = ("--porcelain=v2", "--branch", "-z", "--no-renames", "--untracked-files=all", "--", ".")
    for line in run(folder, "status", *arguments).split("\0"):
        if line.startswith("# branch.oid"):
            result.has_commits = "(initial)" not in line
        elif line.startswith("# branch.head "):
            name = line.removeprefix("# branch.head ")
            result.branch = "" if name == "(detached)" else name
        elif line.startswith("# branch.upstream "):
            result.upstream = line.removeprefix("# branch.upstream ")
        elif match := re.match(r"# branch\.ab \+(\d+) -(\d+)", line):
            result.ahead, result.behind = map(int, match.groups())
        elif line.startswith("? "):
            result.changes[line[2:].removeprefix(prefix)] = "U"
        elif line.startswith("1 "):
            _, letters, *_, path = line.split(" ", 8)
            result.changes[path.removeprefix(prefix)] = letters.replace(".", "")[-1]
        elif line.startswith("u "):
            result.changes[line.split(" ", 10)[-1].removeprefix(prefix)] = "!"
    return result


def init(folder: Path) -> None:
    run(folder, "init")


def commit(folder: Path, message: str, paths: list[str]) -> None:
    """Commits only these files, whatever else is staged."""
    paths = [f":(literal){p}" for p in paths]
    run(folder, "add", "--all", "--", *paths)
    run(folder, "commit", "--message", message, "--", *paths, timeout=SLOW_TIMEOUT)


def branches(folder: Path) -> list[str]:
    """Local branches, followed by those that are only on a server."""
    output = run(folder, "for-each-ref", "--format=%(refname)%09%(symref)", "refs/heads", "refs/remotes")
    local, remote = [], []
    for line in output.splitlines():
        name, symbolic = line.split("\t")
        if name.startswith("refs/heads/"):
            local.append(name.removeprefix("refs/heads/"))
        elif not symbolic:
            remote.append(name.removeprefix("refs/remotes/").split("/", 1)[1])
    return list(dict.fromkeys(local + remote))


def is_valid_branch(name: str) -> bool:
    return subprocess.run(
        ["git", "check-ref-format", "--branch", name], capture_output=True
    ).returncode == 0 and not name.startswith("-")


def switch(folder: Path, branch: str) -> None:
    run(folder, "switch", branch)


def create_branch(folder: Path, branch: str) -> None:
    run(folder, "switch", "--create", branch)


def add_remote(folder: Path, url: str) -> None:
    run(folder, "remote", "add", "--", "origin", url)


def push(folder: Path) -> None:
    current = status(folder)
    if current.upstream:
        run(folder, "push", timeout=SLOW_TIMEOUT)
    else:
        remotes = run(folder, "remote").split()
        remote = "origin" if "origin" in remotes else remotes[0]
        run(folder, "push", "--set-upstream", remote, current.branch, timeout=SLOW_TIMEOUT)


def pull(folder: Path) -> None:
    try:
        run(folder, "pull", "--no-rebase", "--no-edit", timeout=SLOW_TIMEOUT)
    except GitError as e:
        try:
            run(folder, "rev-parse", "--verify", "--quiet", "MERGE_HEAD")
        except GitError:
            raise e from None
        # leave everything as it was
        run(folder, "merge", "--abort")
        raise ConflictError(str(e)) from e


def clone_name(url: str) -> str:
    """The name of the folder for a repository, or nothing if the URL makes no sense."""
    match = re.search(r"([^/:\\]+?)(?:\.git)?/*$", url.strip())
    name = match[1] if match else ""
    return "" if url.startswith("-") or name.startswith(".") or not re.search(r"[/:]", url) else name


def clone(url: str, folder: Path) -> None:
    folder.parent.mkdir(parents=True, exist_ok=True)
    run(folder.parent, "clone", "--", url, folder.name, timeout=SLOW_TIMEOUT)
