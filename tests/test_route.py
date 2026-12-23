import math

import pytest

from whybricks.python.modules import compile_mpy
from whybricks.route import Names, Route, Stop, find_names, find_routes, write_route, write_turn
from whybricks.track import Pose

FRAME = Pose(100, 200, 0)
# right, down and then backwards to the left, facing right
ROUTE = Route((Stop(400, 200), Stop(400, 500, turn=0), Stop(300, 500, backwards=True)))


def test_compass_turns():
    code = write_route("grab", ROUTE, FRAME, 0, Names("robot", "hub"))
    assert code.split("\n") == [
        "def grab():",
        "    robot.straight(300)",
        "    turn_to(90)",
        "    robot.straight(300)",
        "    turn_to(0)",
        "    robot.straight(-100)",
    ]


def test_turns_by_an_angle():
    code = write_route("grab", Route(ROUTE.stops, False), FRAME, 0, Names("robot"))
    assert [line for line in code.split("\n") if "turn" in line] == [
        "    robot.turn(90)",
        "    robot.turn(-90)",
    ]


def test_robot_that_starts_backwards():
    # it faces left, and calls that 180, so to the right is 0
    code = write_route("go", Route((Stop(400, 200),)), FRAME, 180, Names())
    assert "turn_to(0)" in code and "straight(300)" in code
    code = write_route("go", Route((Stop(400, 200, backwards=True),)), FRAME, 180, Names())
    assert "turn" not in code and "straight(-300)" in code


@pytest.mark.parametrize("is_compass", [True, False])
@pytest.mark.parametrize("frame, heading", [(FRAME, 0), (Pose(1000, 700, 90), -90)])
def test_code_and_back(is_compass, frame, heading):
    route = Route(ROUTE.stops, is_compass)
    code = write_route("grab", route, frame, heading, Names())
    ((name, found),) = find_routes(f"{write_turn(Names())}\n\n{code}\n", frame, heading).items()
    assert name == "grab" and found.is_compass == is_compass
    assert [s.backwards for s in found.stops] == [False, False, True]
    for old, new in zip(route.stops, found.stops):
        # rounded to whole degrees and mm
        assert math.dist((old.x, old.y), (new.x, new.y)) < 8
    assert write_route("grab", found, frame, heading, Names()) == code


def test_functions_that_are_not_routes():
    source = "def a():\n    robot.straight(x)\ndef b():\n    print(1)\ndef c(d):\n    robot.straight(1)\ndef e(): pass\n"
    assert find_routes(source, FRAME, 0) == {}


def test_rounding_does_not_add_up():
    stops = tuple(Stop(100 + 37.7 * i, 200 + 11.3 * i) for i in range(1, 30))
    x, y = FRAME.x, FRAME.y
    for leg in Route(stops).legs(FRAME):
        x += leg.distance * math.cos(math.radians(leg.heading))
        y += leg.distance * math.sin(math.radians(leg.heading))
    assert math.dist((x, y), (stops[-1].x, stops[-1].y)) < 1


def test_names():
    source = "from x import *\nmy_hub = PrimeHub()\nrobot = DriveBase(a, b, 1, 2)\n"
    names = find_names(source)
    assert names == Names("robot", "my_hub")
    assert find_names("a = 1\n") == Names()
    assert compile_mpy("a.py", write_turn(names))


def test_short_and_empty_routes():
    assert write_route("go", Route(), FRAME, 0, Names()) == "def go():\n    pass"
    assert write_route("go", Route((Stop(101, 200),)), FRAME, 0, Names()) == "def go():\n    pass"
