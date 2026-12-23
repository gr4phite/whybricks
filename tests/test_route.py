import math

import pytest

from whybricks.route import Route, Stop, describe_route, find_routes, put_route
from whybricks.track import Pose
from whybricks.wro import Unit

FRAME = Pose(100, 200, 0)
# right, down and then backwards to the left, facing right
ROUTE = Route((Stop(400, 200), Stop(400, 500, turn=0), Stop(300, 500, backwards=True)))


def steps(route, frame=FRAME, heading=0, unit=Unit.MM):
    return [text for _, text in describe_route(route, frame, heading, unit)]


def comments(name, lines):
    return "\n".join(f"# {line}" for line in (f"Route {name}:", *lines))


def test_compass_turns():
    assert steps(ROUTE) == [
        "drive forward 300 mm",
        "turn to 90°",
        "drive forward 300 mm",
        "turn to 0°",
        "drive backward 100 mm",
    ]
    assert [i for i, _ in describe_route(ROUTE, FRAME, 0)] == [0, 1, 1, 1, 2]


def test_turns_by_an_angle():
    lines = steps(Route(ROUTE.stops, False))
    assert [line for line in lines if "turn" in line] == ["turn right 90°", "turn left 90°"]


def test_centimeters():
    route = Route((Stop(400, 200), Stop(400, 456, backwards=True)))
    lines = steps(route, unit=Unit.CM)
    assert lines == ["drive forward 30 cm", "turn to -90°", "drive backward 25.6 cm"]
    # both can be read again, whatever is chosen now
    found = find_routes(comments("a", lines), FRAME, 0)["a"].route
    assert steps(found) == ["drive forward 300 mm", "turn to -90°", "drive backward 256 mm"]


def test_robot_that_starts_backwards():
    # it faces left, and calls that 180, so to the right is 0
    lines = steps(Route((Stop(400, 200),)), heading=180)
    assert lines == ["turn to 0°", "drive forward 300 mm"]
    lines = steps(Route((Stop(400, 200, backwards=True),)), heading=180)
    assert lines == ["drive backward 300 mm"]


@pytest.mark.parametrize("is_compass", [True, False])
@pytest.mark.parametrize("frame, heading", [(FRAME, 0), (Pose(1000, 700, 90), -90)])
def test_pseudo_code_and_back(is_compass, frame, heading):
    route = Route(ROUTE.stops, is_compass)
    lines = steps(route, frame, heading)
    # the rest can have mistakes
    ((name, found),) = find_routes(f"a b(\n{comments('first balls', lines)}\ngo()\n", frame, heading).items()
    assert name == "first balls" and found.route.is_compass == is_compass
    assert (found.first, found.last) == (1, len(lines) + 1)
    assert [s.backwards for s in found.route.stops] == [False, False, True]
    for old, new in zip(route.stops, found.route.stops):
        # rounded to whole degrees and mm
        assert math.dist((old.x, old.y), (new.x, new.y)) < 8
    assert steps(found.route, frame, heading) == lines


def test_other_comments():
    assert find_routes("# Route a:\n# my notes\n# drive forward 5 mm\n# Route\n", FRAME, 0) == {}


def test_put_in_program():
    source = "def go():\n    drive()\n"
    text, line = put_route(source, "a", ["turn to 5°"], None, 1)
    assert text == "def go():\n    # Route a:\n    # turn to 5°\n    drive()\n" and line == 1
    old = find_routes(text, FRAME, 0)["a"]
    text, line = put_route(text, "a", ["turn to 6°"], old, 0)
    assert text == "def go():\n    # Route a:\n    # turn to 6°\n    drive()\n" and line == 1


def test_rounding_does_not_add_up():
    stops = tuple(Stop(100 + 37.7 * i, 200 + 11.3 * i) for i in range(1, 30))
    x, y = FRAME.x, FRAME.y
    for leg in Route(stops).legs(FRAME):
        x += leg.distance * math.cos(math.radians(leg.heading))
        y += leg.distance * math.sin(math.radians(leg.heading))
    assert math.dist((x, y), (stops[-1].x, stops[-1].y)) < 1


def test_only_a_turn():
    lines = steps(Route((Stop(101, 200, turn=90),)))
    assert lines == ["turn to 90°"]
    assert find_routes(comments("a", lines), FRAME, 0)["a"].route.stops[0].turn == 90
