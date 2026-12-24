"""Lets AI assistants check and run the programs of a project, with the Model Context Protocol.

It is its own process and talks over stdin and stdout, so nothing else may print there. Qt
and asyncio share the main thread. That is why all tools are async.
"""

import argparse
import asyncio
import logging
import math
import os
import signal
import sys
import warnings
from collections.abc import Callable
from pathlib import Path

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from PySide6.QtCore import QCoreApplication, QEvent, QObject

from whybricks import __version__, rules
from whybricks.constants import APP_NAME, VENDOR
from whybricks.crash import GarbageCollector
from whybricks.files import FileStorage
from whybricks.hub import ble, usb
from whybricks.hub import protocol as pb
from whybricks.hub.guard import is_in_use
from whybricks.hub.runner import AsyncRunner
from whybricks.hub.session import HubSession, Link, Runtime
from whybricks.i18n import tr
from whybricks.python.completion import CompletionEngine, CompletionStatus
from whybricks.python.docs import find_names, read_docs
from whybricks.python.modules import CompileError, compile_multi_mpy, find_modules
from whybricks.robot import Robot, find_hits, load_robots
from whybricks.route import Route, Stop
from whybricks.track import Pose
from whybricks.wro import Game, Unit

INSTRUCTIONS = f"""\
Tools for a project with Pybricks programs, for LEGO robots at the World Robot Olympiad. The person
probably has the project open in {APP_NAME}, a desktop editor. Edit the files with your own tools.

- Programs run on a hub with MicroPython. There is no time, threading or typing module. Use
  pybricks.tools. For a file in a folder, write "from lib.arm import lift", not "import lib.arm".
- Look things up with search_docs instead of guessing. Use check_program after every change.
- print("x:", x, "y:", y, "heading:", heading) shows the robot on the field in {APP_NAME}, and any other
  line with only names and numbers becomes a graph.
- A comment like #@param SPEED, KP lists the numbers that people can change while the program runs.
- Teams have their own functions for driving. Look for them before you write new ones.
- run_program moves a real robot. Ask first if it's safe to start."""

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
MAX_SECONDS = 300
# what a program printed, in characters. The end is the interesting part.
MAX_OUTPUT = 20_000
MAX_NAMES = 60
MAX_PAGES = 5
SCAN_TIME = 12
# after the first hub, to see if there are others
MORE_HUBS_TIME = 2

ALERTS = {
    "no_bluetooth": "ble/alerts.bluetoothNotAvailable.message",
    "bluetooth_off": "ble/alerts.bluetoothOff.message",
    "connect_failed": "ble/alerts.connectFailed.message",
    "disconnected": "ble/alerts.disconnected.message",
    "usb_access_denied": "usb/alerts.accessDenied.message",
    "usb_in_use": "usb/alerts.alreadyInUse.message",
    "usb_not_pybricks": "usb/alerts.notPybricks.message",
}


async def wait_for(condition: Callable[[], object], timeout: float) -> bool:
    """Lets Qt work until something is true. Returns False if that takes too long."""
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        QCoreApplication.processEvents()
        if condition():
            return True
        if asyncio.get_running_loop().time() > deadline:
            return False
        await asyncio.sleep(0.01)


def delete_now(*objects: QObject) -> None:
    """Python could do it later on another thread, and Qt crashes if something in them is still active."""
    for thing in objects:
        thing.deleteLater()
        QCoreApplication.sendPostedEvents(thing, QEvent.Type.DeferredDelete)


def describe_alert(name: str, values: dict) -> str:
    match name:
        case "unexpected_error" | "compile_error":
            return str(values["error"]) or repr(values["error"])
        case "program_size":
            return tr("hub/alerts.userProgramSize.message", **values)
        case "connection_lost":
            return tr("ble/alerts.connectionLost.message", hubName=values["hub"])
        case "missing_service":
            return tr("ble/alerts.missingService.message", serviceName=values["service"])
    return tr(ALERTS[name])


class Project:
    """What the tools need, for one folder."""

    def __init__(self, folder: Path):
        self.storage = FileStorage(folder)
        self.runner = AsyncRunner()
        self._engine = CompletionEngine()
        # there is only one hub, and the engine forgets a question if there is a newer one
        self.hub_lock = asyncio.Lock()
        self._engine_lock = asyncio.Lock()

    def close(self) -> None:
        if self._engine.status != CompletionStatus.UNKNOWN:
            self._engine.stop()
        self.runner.stop()
        delete_now(self._engine, self.storage)

    def read_program(self, name: str) -> tuple[str, dict[str, str]]:
        """The name as the project has it, and all files."""
        QCoreApplication.processEvents()
        self.storage.open_folder(self.storage.folder)
        path = Path(name)
        if path.is_absolute() and path.is_relative_to(self.storage.folder):
            path = path.relative_to(self.storage.folder)
        files = self.storage.read_all()
        if path.as_posix() not in files:
            names = ", ".join(list(files)[:MAX_NAMES]) or "none"
            raise ToolError(f"There is no program {name} in {self.storage.folder}. Programs: {names}")
        files = {n: text.replace("\r\n", "\n").replace("\r", "\n") for n, text in files.items()}
        return path.as_posix(), files

    async def find_problems(self, name: str, text: str) -> list[dict]:
        async with self._engine_lock:
            if self._engine.status in (CompletionStatus.UNKNOWN, CompletionStatus.FAILED):
                self._engine.start()
            folder = self.storage.folder
            self._engine.folders = [str(f) for f in dict.fromkeys([(folder / name).parent, folder])]
            answers = []
            self._engine.request("check", text, 1, 1, answers.append)
            is_done = await wait_for(
                lambda: answers or self._engine.status == CompletionStatus.FAILED, timeout=90
            )
            self._engine.cancel("check")
        if not is_done or not answers or answers[0] is None:
            raise ToolError(f"Could not check {name}.")
        return answers[0]


# hub


async def find_hub(runner: AsyncRunner, name: str) -> ble.FoundHub:
    found: list[ble.FoundHub] = []

    def matches() -> list[ble.FoundHub]:
        return [h for h in found if not name or h.name.lower() == name.lower()]

    def on_change(hubs: list[ble.FoundHub]) -> None:
        found[:] = hubs

    scanner = ble.HubScanner(pb.PYBRICKS_SERVICE, on_change)
    try:
        await asyncio.wrap_future(runner.submit(scanner.start()))
        await wait_for(lambda: any(not is_in_use(h.address) for h in matches()), SCAN_TIME)
        if not name:
            await wait_for(lambda: False, MORE_HUBS_TIME)
    except ble.BluetoothUnavailableError as e:
        raise ToolError(describe_alert("bluetooth_off" if e.powered_off else "no_bluetooth", {})) from e
    finally:
        runner.submit(scanner.stop())
    names = ", ".join(h.name for h in found)
    free = [h for h in matches() if not is_in_use(h.address)]
    if len(free) == 1:
        return free[0]
    if free:
        raise ToolError(f"There are several hubs. Say which one to use: {names}")
    if matches():
        raise ToolError(
            f"{matches()[0].name} is already connected, probably in {APP_NAME}. Disconnect it first."
        )
    raise ToolError(
        f"No hub called {name}. Found: {names}"
        if names
        else f"No hub found. It has to be on, with Pybricks installed, and not connected in {APP_NAME}."
    )


async def run_on_hub(runner: AsyncRunner, name: str, files: dict[str, str], hub: str, seconds: float) -> str:
    """Connects for only one program. Whatever happens, the robot doesn't go on alone after it."""
    session = HubSession(runner)
    problems: list[str] = []
    output = ""
    is_started = False

    def add_problem(alert: str, values: dict) -> None:
        # these don't stop anything
        if alert not in ("old_firmware", "new_profile"):
            problems.append(describe_alert(alert, values))

    def add_output(text: str) -> None:
        nonlocal output
        output = (output + text)[-MAX_OUTPUT:]

    session.alert.connect(add_problem)
    session.output.connect(add_output)
    try:
        hubs = [] if hub else usb.find_hubs()
        if len(hubs) > 1:
            raise ToolError("There are several hubs on USB. Unplug the others.")
        if hubs:
            session.connect_usb(hubs[0])
        else:
            session.connect_bluetooth(await find_hub(runner, hub))
        ready = (Runtime.IDLE, Runtime.RUNNING)
        if not await wait_for(lambda: problems or session.runtime in ready, 90):
            raise ToolError(tr(ALERTS["connect_failed"]))
        if problems:
            raise ToolError("\n".join(problems))
        if session.runtime == Runtime.RUNNING:
            raise ToolError("The hub is running a program already. Stop it with the button on the hub first.")
        if not session.can_run:
            raise ToolError("The firmware on this hub is too old. Update it in the app.")

        # what a program before this one printed
        output = ""
        session.run_program(name, files[name], files)
        is_started = True

        def is_over() -> bool:
            # a lost connection can come back
            return bool(problems) or session.runtime == Runtime.IDLE or session.link == Link.DISCONNECTED

        if not await wait_for(lambda: is_over() or session.runtime == Runtime.RUNNING, 120):
            raise ToolError("Could not download the program to the hub.")
        has_ended = await wait_for(is_over, seconds)
        # the last lines can come a bit later
        await wait_for(lambda: False, 0.3)
        end = "The program ended." if has_ended else f"Stopped it after {seconds:g} s."
        return "\n".join(filter(None, [output.replace("\r\n", "\n").rstrip(), *(problems or [f"[{end}]"])]))
    finally:
        # also if the client cancels it or goes away
        with anyio.CancelScope(shield=True):
            await wait_for(lambda: session.link != Link.CONNECTING, 30)
            if is_started:
                busy = (Runtime.LOADING, Runtime.UNKNOWN)
                await wait_for(lambda: session.runtime not in busy, 15)
                session.stop_program()
                await wait_for(lambda: session.runtime in (Runtime.IDLE, Runtime.DISCONNECTED), 5)
            session.shutdown()
            delete_now(session)


# tools


def make_server(project: Project) -> MCPServer:
    server = MCPServer(
        "whybricks", title=APP_NAME, instructions=INSTRUCTIONS, version=__version__, log_level=None
    )

    @server.tool(title="Check a program", annotations=READ_ONLY)
    async def check_program(file: str) -> str:
        """Finds mistakes in a program and the project files that it imports, and compiles it for the hub.

        Args:
            file: The path in the project, for example main.py.
        """
        name, files = project.read_program(file)
        used = [path for path, _ in find_modules(name, files[name], files.get).values()]
        lines = []
        for path in used:
            for problem in await project.find_problems(path, files[path]):
                kind = "note" if problem["kind"] == "unused" else problem["kind"]
                lines.append(f"{path}:{problem['line']}: {kind}: {problem['text']}")
        try:
            size = len(await asyncio.to_thread(compile_multi_mpy, name, files[name], files.get))
            lines.append(f"It compiles, to {size:,} bytes with {len(used)} files: {', '.join(used)}")
        except CompileError as e:
            lines.append(f"It does not compile:\n{e}")
        return "\n".join(lines)

    @server.tool(
        title="Run a program on the hub",
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True),
    )
    async def run_program(file: str, seconds: float = 30, hub: str = "") -> str:
        """Runs a program on the real hub, over USB or Bluetooth, and returns what it printed.

        The robot can drive off a table, so ask first. The program is stopped when the time is up.

        Args:
            file: The path in the project, for example main.py.
            seconds: How long it may run, at most 300.
            hub: The name of the hub. Only needed if there are several.
        """
        if not 1 <= seconds <= MAX_SECONDS:
            raise ToolError(f"The time has to be from 1 to {MAX_SECONDS} seconds.")
        name, files = project.read_program(file)
        try:
            # before anybody waits for the hub
            await asyncio.to_thread(compile_multi_mpy, name, files[name], files.get)
        except CompileError as e:
            raise ToolError(f"It does not compile:\n{e}") from e
        async with project.hub_lock:
            return await run_on_hub(project.runner, name, files, hub.strip(), seconds)

    @server.tool(title="Search the Pybricks documentation", annotations=READ_ONLY)
    async def search_docs(name: str) -> str:
        """Returns the official documentation of a class, method, constant or module of Pybricks.

        Args:
            name: For example DriveBase.straight, ColorSensor, pybricks.tools, or a part of a name.
        """
        names = find_names(name)
        if not names:
            raise ToolError(f"Nothing in the documentation is called {name}. Try a shorter part of the name.")
        if len(names) > 3:
            more = f"\nand {len(names) - MAX_NAMES} more" if len(names) > MAX_NAMES else ""
            return "Which one?\n" + "\n".join(names[:MAX_NAMES]) + more
        return "\n\n".join(f"{n}\n{read_docs(n)}" for n in names)

    @server.tool(title="Search the WRO rules", annotations=READ_ONLY)
    async def search_rules(words: str) -> str:
        """Returns the pages of the official WRO rules that have all of these words.

        Args:
            words: For example "robot size" or "ball score".
        """
        season = rules.season()
        pages = await asyncio.to_thread(read_rules)
        if not pages:
            raise ToolError(
                f"The rules are not on this computer. Open them once in {APP_NAME} to download them."
            )
        wanted = words.lower().split()
        found = [page for page in pages if wanted and all(word in page[2].lower() for word in wanted)]
        # the ones that are mostly about it come first
        found.sort(key=lambda page: -sum(page[2].lower().count(word) for word in wanted))
        if not found:
            raise ToolError("No page has all of these words. Try fewer or other ones.")
        more = f"\n\n{len(found) - MAX_PAGES} more pages have these words." if len(found) > MAX_PAGES else ""
        return "\n\n".join(f"{name} {season}, page {n}\n{text}" for name, n, text in found[:MAX_PAGES]) + more

    @server.tool(title="Plan a route", annotations=READ_ONLY)
    async def plan_route(
        game: Game,
        x: float,
        y: float,
        heading: float,
        stops: list[Stop],
        robot: str = "",
        unit: Unit = Unit.MM,
    ) -> str:
        """Turns places on the field into motions, and says where the robot would hit something.

        Lengths are in mm. The field is 2362 wide and 1143 high, and counts from the top left corner
        with y going down. An angle of 0 points to the right and clockwise is positive. The result is
        a comment for a program, that people can open on the field in the app. Only the walls count, and
        the barrier in tennis, but not what is on the mat.

        Args:
            game: What is on the field.
            x: Where the robot starts. Its position is the middle between its driven wheels.
            y: The same, from the top.
            heading: Where its front points at the start. The program calls this direction 0.
            stops: Where to drive to, in straight lines. With turn, it turns that many degrees after it
                arrived. If compass is set, the turn before the drive is to a direction and not by an
                angle. turn_compass is the same for the turn after it.
            robot: The name of one of the robots of the project. The first one if empty.
            unit: What to write lengths in.
        """
        numbers = [x, y, heading, *(n for s in stops for n in (s.x, s.y, s.turn or 0))]
        if not stops or not all(math.isfinite(n) and abs(n) < 10_000 for n in numbers):
            raise ToolError("Every place has to be on the field, and there has to be at least one stop.")
        chosen = choose_robot(project.storage.own_path("robots.json"), robot, game)
        start = Pose(x, y, heading)
        moves = Route(tuple(stops)).moves(start, 0)
        hits = find_hits(chosen, moves, game)
        lines = ["# Route name:", *(f"# {move.write(unit)}" for move in moves), ""]
        lines += [f"Step {i + 1} hits something: {moves[i].write(unit)}" for i in sorted(hits)]
        size = f"{chosen.length:g} x {chosen.width:g} mm"
        lines.append(
            f"{'' if hits else 'It has enough space. '}Robot: {chosen.name or 'the largest allowed'}, {size}"
        )
        return "\n".join(lines)

    return server


def choose_robot(path: Path, name: str, game: Game) -> Robot:
    try:
        robots = load_robots(path)
    except (OSError, ValueError, RecursionError) as e:
        raise ToolError(f"Could not read {path.name}.") from e
    if not name:
        return robots[0] if robots else Robot.simple("", game.robot_size, game.robot_size)
    for robot in robots:
        if robot.name.lower() == name.lower():
            return robot
    names = ", ".join(r.name for r in robots) or "none yet, they are added in the app"
    raise ToolError(f"There is no robot called {name}. Robots: {names}")


def read_rules() -> list[tuple[str, int, str]]:
    """All pages of the newest season, as the document, page number and text."""
    from PySide6.QtPdf import QPdfDocument

    pages = []
    for name, file_name in rules.RULES.items():
        if path := rules.find(file_name):
            document = QPdfDocument()
            if document.load(str(path)) == QPdfDocument.Error.None_:
                for i in range(document.pageCount()):
                    text = document.getAllText(i).text().replace("\r\n", "\n")
                    pages.append((tr(f"docs.wro.{name}"), i + 1, text))
            document.close()
    return pages


async def serve(project: Project) -> None:
    server = asyncio.create_task(make_server(project).run_stdio_async())
    try:
        await asyncio.wait({server})
    except asyncio.CancelledError:
        server.cancel()
        # whoever has it stops the robot first
        async with project.hub_lock:
            project.close()
        # a thread still waits for stdin, and nothing can wake it up
        os._exit(0)
    server.result()


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="whybricks-mcp", description="Lets AI assistants check and run the programs of a project."
    )
    parser.add_argument("folder", nargs="?", default=".", help="the project (default: the current folder)")
    folder = Path(parser.parse_args().folder).expanduser().resolve()
    if not folder.is_dir():
        parser.error(f"{folder} is not a folder")
    if not (VENDOR / "docs").exists():
        parser.error("some files are missing. Run this first: python scripts/fetch_assets.py")
    # stdout is for the protocol
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    warnings.filterwarnings("ignore", category=SyntaxWarning)
    # stops the robot before it ends, like Ctrl+C does
    signal.signal(signal.SIGTERM, lambda *_: signal.raise_signal(signal.SIGINT))
    app = QCoreApplication(sys.argv[:1])
    collector = GarbageCollector()
    project = Project(folder)
    asyncio.run(serve(project))
    project.close()
    del collector, app


if __name__ == "__main__":
    main()
