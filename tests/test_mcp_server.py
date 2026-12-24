import asyncio
import json
import os
import subprocess
import sys

import pytest

pytest.importorskip("mcp")

from mcp import Client, StdioServerParameters

from tests.conftest import wait_until
from tests.fake_bluez import forever
from whybricks import rules
from whybricks.mcp_server import Project, make_server
from whybricks.robot import Robot, save_robots
from whybricks.route import find_routes
from whybricks.track import Pose

# without the fonts of a computer. The table at the end is missing, but readers can do without.
PDF = b"""%PDF-1.4
1 0 obj <</Type /Catalog /Pages 2 0 R>> endobj
2 0 obj <</Type /Pages /Kids [3 0 R] /Count 1>> endobj
3 0 obj <</Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Contents 4 0 R
/Resources <</Font <</F <</Type /Font /Subtype /Type1 /BaseFont /Helvetica>> >> >> >> endobj
4 0 obj <</Length 46>> stream
BT /F 20 Tf 20 200 Td (These are rules) Tj ET
endstream endobj
trailer <</Root 1 0 R>>
"""


@pytest.fixture
def ask(app, tmp_path):
    """Calls tools like a client does, and returns if it worked and the text."""
    folder = tmp_path / "robot"
    folder.mkdir()
    (folder / "main.py").write_text("from lib.arm import lift\nlift()\n")
    (folder / "lib").mkdir()
    (folder / "lib" / "arm.py").write_text("def lift():\n    print('up')\n")
    project = Project(folder)

    def ask(tool: str, **values: object) -> tuple[bool, str]:
        async def call():
            async with Client(make_server(project)) as client:
                return await client.call_tool(tool, values)

        result = asyncio.run(call())
        return not result.is_error, result.content[0].text

    ask.folder = folder
    yield ask
    project.close()


def test_check(ask):
    good, text = ask("check_program", file="main.py")
    assert good and "It compiles" in text and "main.py, lib/arm.py" in text

    # changes from outside count right away, also in files that are imported
    (ask.folder / "lib" / "arm.py").write_text("def lift():\n    wiat(1)\n")
    assert "lib/arm.py:2: error:" in ask("check_program", file=str(ask.folder / "main.py"))[1]
    (ask.folder / "main.py").write_text("print(\n")
    good, text = ask("check_program", file="main.py")
    assert good and "does not compile" in text

    for name in ("other.py", "../secret.py", "/etc/passwd"):
        good, text = ask("check_program", file=name)
        assert not good and "main.py" in text


def test_docs(ask):
    good, text = ask("search_docs", name="DriveBase.straight()")
    assert good and "straight(distance, then=Stop.HOLD, wait=True)" in text and "Distance to travel" in text
    # only that one
    assert "curve" not in text
    assert ask("search_docs", name="hub reset")[1].startswith("Which one?")
    for name in ("no such thing", "", "."):
        assert not ask("search_docs", name=name)[0]


def test_rules(ask, tmp_path, monkeypatch):
    monkeypatch.setenv("WHYBRICKS_WRO", str(tmp_path / "wro"))
    good, text = ask("search_rules", words="rules")
    assert not good and "not on this computer" in text
    folder = tmp_path / "wro" / "2026"
    folder.mkdir(parents=True)
    (folder / f"{rules.RULES['tennis']}.pdf").write_bytes(PDF)
    (folder / f"{rules.RULES['mission']}.pdf").write_bytes(b"%PDF broken")
    good, text = ask("search_rules", words="Rules")
    assert good and "Double Tennis rules 2026, page 1" in text
    assert not ask("search_rules", words="rules banana")[0]


def test_route(ask):
    start = {"game": "junior", "x": 200, "y": 900, "heading": 0}
    good, text = ask("plan_route", **start, stops=[{"x": 700, "y": 900, "turn": 90}, {"x": 700, "y": 1100}])
    assert good and "# drive forward 500 mm\n# turn 90°\n# drive forward 200 mm" in text
    assert "Step 3 hits something" in text and "Step 1" not in text
    # the app can read it
    assert len(find_routes(text, Pose(200, 900, 0), 0)["name"].route.stops) == 2

    save_robots(ask.folder / "robots.json", [Robot("Pusher", 100, 100, 50, 50, 0)])
    good, text = ask("plan_route", **start, stops=[{"x": 700, "y": 900}], robot="pusher", unit="cm")
    assert good and "drive forward 50 cm" in text and "enough space" in text and "Pusher" in text
    good, text = ask("plan_route", **start, stops=[{"x": 700, "y": 900}], robot="Lifter")
    assert not good and "Pusher" in text
    assert not ask("plan_route", **start, stops=[])[0]
    assert not ask("plan_route", **start, stops=[{"x": 1e300, "y": 0}])[0]


def test_run(ask, bluez):
    hub = bluez.add_hub()
    good, text = ask("run_program", file="main.py", seconds=20)
    assert good and text == "hello\n[The program ended.]"
    assert list(hub.modules()) == ["main", "lib.arm"]
    assert not hub.connected

    # it doesn't go on when nobody looks
    hub.program = forever
    good, text = ask("run_program", file="main.py", seconds=1, hub="rover")
    assert good and "Stopped it after 1 s" in text
    assert not hub.running and not hub.connected

    (ask.folder / "main.py").write_text("print(\n")
    assert "does not compile" in ask("run_program", file="main.py")[1]
    assert not ask("run_program", file="lib/arm.py", seconds=1e9)[0]


def test_run_with_other_hubs(ask, bluez, monkeypatch):
    monkeypatch.setattr("whybricks.mcp_server.SCAN_TIME", 1)
    assert "No hub found" in ask("run_program", file="main.py")[1]
    first = bluez.add_hub()
    second = bluez.add_hub(address="AA:BB:CC:DD:EE:02", name="Pusher")
    good, text = ask("run_program", file="main.py")
    assert not good and "Rover" in text and "Pusher" in text
    assert ask("run_program", file="main.py", hub="Pusher")[0]
    assert second.modules() and not first.modules()
    assert "Found: " in ask("run_program", file="main.py", hub="Lifter")[1]


def test_hub_in_use(ask, bluez, driver, monkeypatch):
    """The app keeps its connection."""
    monkeypatch.setattr("whybricks.mcp_server.SCAN_TIME", 1)
    hub = bluez.add_hub()
    driver.connect()
    good, text = ask("run_program", file="main.py")
    assert not good and "already connected" in text
    assert hub.connected and not hub.modules()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such signals")
def test_robot_stops_before_the_server_ends(ask, bluez):
    hub = bluez.add_hub()
    hub.program = forever
    process = subprocess.Popen(
        [sys.executable, "-m", "whybricks.mcp_server", str(ask.folder)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )

    def send(method: str, **values: object) -> None:
        process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, **values}) + "\n")
        process.stdin.flush()

    client = {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "x", "version": "1"},
    }
    try:
        send("initialize", id=1, params=client)
        assert "run_program" in process.stdout.readline()
        send("notifications/initialized")
        send("tools/call", id=2, params={"name": "run_program", "arguments": {"file": "main.py"}})
        wait_until(lambda: hub.running, 20)
        process.terminate()
        assert process.wait(15) == 0
    finally:
        process.kill()
        process.communicate()
    assert not hub.running and not hub.connected


@pytest.mark.parametrize("how", ["cancel", "leave"])
def test_robot_stops_without_client(ask, bluez, how):
    """The real server, with a client that goes away while the robot drives."""
    hub = bluez.add_hub()
    hub.program = forever
    command = ["-m", "whybricks.mcp_server", str(ask.folder)]
    server = StdioServerParameters(command=sys.executable, args=command, env=dict(os.environ))

    async def use():
        async with Client(server) as client:
            assert len((await client.list_tools()).tools) == 5
            call = asyncio.create_task(client.call_tool("run_program", {"file": "main.py", "seconds": 60}))
            while not hub.running:
                assert not call.done(), call.result()
                await asyncio.sleep(0.05)
            if how == "cancel":
                call.cancel()
                while hub.running:
                    await asyncio.sleep(0.05)

    async def limited():
        async with asyncio.timeout(40):
            await use()

    try:
        asyncio.run(limited())
    except asyncio.CancelledError:
        pass
    wait_until(lambda: not hub.running and not hub.connected)
