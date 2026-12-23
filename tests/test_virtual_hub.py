"""Runs programs with the real Pybricks firmware, built for this computer with simulated motors.

Skipped unless PYBRICKS_VIRTUALHUB is the path of pybricks-virtualhub. To build it, in a clone of
https://github.com/pybricks/pybricks-micropython:
make -C bricks/virtualhub CI_MODE=1
"""

import math
import os
import re
import subprocess
import threading
import time

import pytest

from whybricks.constants import RESOURCES
from whybricks.creations import Picture, example_tune, write_code
from whybricks.python.modules import compile_multi_mpy
from whybricks.python.parameters import prepare
from whybricks.route import Names, Route, Stop, find_names, write_route, write_turn
from whybricks.telemetry import Telemetry
from whybricks.track import ROBOT, Pose, Track
from whybricks.wro import Origin, to_field

FIRMWARE = os.environ.get("PYBRICKS_VIRTUALHUB", "")

pytestmark = pytest.mark.skipif(not FIRMWARE, reason="PYBRICKS_VIRTUALHUB is not set")


@pytest.fixture
def run(tmp_path):
    def run(files: dict[str, str], text: str = "", timeout: float = 20) -> str:
        """Compiles like the app does. The firmware asks pybricksdev for the program, so it gets another one."""
        (tmp_path / "program").write_bytes(compile_multi_mpy("main.py", files["main.py"], files.get))
        tool = tmp_path / "pybricksdev"
        tool.write_text(f'#!/bin/sh\nexec cat "{tmp_path / "program"}"\n')
        tool.chmod(0o755)
        environment = os.environ | {"PATH": f"{tmp_path}:{os.environ['PATH']}"}
        process = subprocess.Popen(
            [FIRMWARE, "main.py"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=environment,
            cwd=tmp_path,
        )
        timer = threading.Timer(timeout, process.kill)
        timer.start()
        output = b""
        if text:
            # what comes in before the program runs is thrown away
            output = process.stdout.readline()
            # the virtual hub has only space for 21 bytes
            for i in range(0, len(text), 16):
                process.stdin.write(text[i : i + 16].encode())
                process.stdin.flush()
                time.sleep(0.02)
        output += process.stdout.read()
        process.wait()
        timer.cancel()
        return output.decode(errors="replace").replace("\r\n", "\n")

    return run


ROBOT_CODE = """\
from pybricks.parameters import Direction, Port
from pybricks.pupdevices import Motor
from pybricks.robotics import DriveBase
from pybricks.tools import multitask, run_task, wait

robot = DriveBase(Motor(Port.A, Direction.COUNTERCLOCKWISE), Motor(Port.B), 56, 112)


class Gyro:
    def heading(self):
        return START + robot.angle()


class Hub:
    imu = Gyro()


hub = Hub()
"""


def test_modules(run):
    files = {
        "main.py": "from lib.arm import x\nfrom settings import KP\nprint(x, KP)\n",
        "settings.py": "KP = 2.5\n",
    }
    assert run(files | {"lib/arm.py": "x = 1\n"}) == "1 2.5\n"


def test_parameters(run):
    """The time is simulated and goes fast, so the program goes on until something changes."""
    main = """\
from pybricks.tools import wait
from settings import KP
#@param SPEED, ON
SPEED = 100
ON = True

def step():
    wait(1)
    return KP, SPEED, ON

print(*step())
for i in range(3000000):
    if step()[0] != 2.5 and not ON:
        break
print(*step())
"""
    files = {"main.py": main, "settings.py": "KP = 2.5\n#@param KP\n"}
    prepared = prepare(files, "main.py", {("main.py", "SPEED"): 150})
    # bad input does no harm
    messages = "nonsense\n9 X 1\n"
    messages += prepared.message(("settings.py", "KP"), 7.25) + prepared.message(("main.py", "ON"), False)
    assert run(prepared.files, messages) == "2.5 150 True\n7.25 150 False\n"


def test_parameters_with_multitasking(run):
    main = """\
from pybricks.tools import multitask, run_task, wait
SPEED = 1
async def show():
    print(SPEED)
    for i in range(3000000):
        await wait(1)
        if SPEED != 1:
            break
    print(SPEED)
async def other():
    await wait(5)
async def main():
    await multitask(show(), other())
run_task(main())
"""
    prepared = prepare({"main.py": main}, "main.py", {})
    assert run(prepared.files, prepared.message(("main.py", "SPEED"), 2)) == "1\n2\n"


def test_line_numbers_of_errors(run):
    main = "from pybricks.tools import wait\nSPEED = 1\nwait(1)\nprint(1 / 0)\n"
    assert 'File "main.py", line 4' in run(prepare({"main.py": main}, "main.py", {}).files)


@pytest.mark.parametrize("is_compass", [True, False])
@pytest.mark.parametrize("facing, heading", [(0, 0), (180, 180), (90, 0)])
def test_route(run, app, is_compass, facing, heading):
    """The simulated robot ends up where the route on the field does, and the field shows it there."""
    start = Pose(500, 500, facing)
    frame = Pose(500, 500, facing - heading)
    route = Route((Stop(900, 500), Stop(900, 800), Stop(700, 600, backwards=True, turn=45)), is_compass)
    code = f"START = {heading}\n{ROBOT_CODE}"
    names = find_names("robot = DriveBase()\n") if is_compass else Names("robot")
    code += f"\n{write_turn(names)}\n\n{write_route('drive', route, frame, heading, names)}\n"
    # straight() and turn() run in pieces, to print the position on the way
    code += """
async def show():
    while True:
        print("distance:", robot.distance(), "heading:", hub.imu.heading())
        await wait(20)

for name in ("straight", "turn"):
    pass

class Printing:
    def __getattr__(self, name):
        def call(*values):
            result = getattr(real, name)(*values, wait=False) if name != "angle" else real.angle()
            while name != "angle" and not real.done():
                print("distance:", real.distance(), "heading:", START + real.angle())
                wait(20)
            return result
        return call

real = robot
robot = Printing()
Gyro.heading = lambda self: START + real.angle()
drive()
print("distance:", real.distance(), "heading:", START + real.angle())
"""
    output = run({"main.py": code})
    telemetry, track = Telemetry(), Track()
    telemetry.added.connect(track.add)
    telemetry.write(output, 0)
    assert track.is_calculated, output
    end = to_field(track.paths[ROBOT].poses[-1], frame, Origin.START_RIGHT)
    assert math.dist((end.x, end.y), (700, 600)) < 15
    assert (end.heading - frame.heading) % 360 == pytest.approx(45, abs=3)
    assert start.heading == facing


def test_melody_is_valid(run):
    # there is no speaker, but the lists have to be right
    code = write_code("TUNE", example_tune("done")) + "\n" + write_code("PICTURE", Picture()) + "\n"
    assert run({"main.py": f"{code}print(len(TUNE), len(PICTURE))\n"}) == "4 5\n"


def test_motor_program(run):
    text = (RESOURCES / "programs" / "motor.py").read_text()
    # it goes on forever, so it stops after it reached the speed
    text = text.replace("while True:", "while not motor or motor.speed() < 280:")
    output = run({"main.py": text}, "zbaawww")
    assert output.count("Motor on port A") == 3 and "Motor on port B" in output
    assert "target: 300" in output and "no motor" not in output
    assert "Traceback" not in output


def test_ports_program(run):
    """The virtual hub can't look at devices, but the rest is real."""
    text = (RESOURCES / "programs" / "ports.py").read_text()
    text = text.replace("from pybricks.iodevices import PUPDevice", "")
    fake = "class PUPDevice:\n    def __init__(self, port):\n        pass\n    def info(self):\n        return {'id': 48}\n"
    output = run({"main.py": fake + text.replace("while True:", "for _ in range(3):")})
    assert re.search(r"Port A: SPIKE medium motor: angle \d+ deg\n", output) and "nothing" not in output


def test_wheels_program(run):
    text = (RESOURCES / "programs" / "wheels.py").read_text()
    # the simulated robot is perfect, but its wheels are said to be too small
    text = text.replace("hub = ThisHub()", "").replace("hub.imu.heading()", "robot.angle() * 0.8")
    text = text.replace("    robot.use_gyro(False)\n", "").replace("robot.use_gyro(False)\n", "")
    text = text.replace('return float(input(question + " "))', "return 1100")
    output = run({"main.py": text})
    assert "DriveBase(left, right, 61.6, 156.8)" in output, output
