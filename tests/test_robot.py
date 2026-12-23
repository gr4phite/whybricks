import math

import pytest

from whybricks.robot import Robot, find_hits, keep_at_walls, load_robots, make_new, save_robots
from whybricks.route import Route, Stop
from whybricks.track import Pose
from whybricks.wro import FIELD_HEIGHT, Game

# the wheels are close to the front
ROBOT = Robot("a", 200, 100, 50, 50)


def hits(robot, start, *stops, game=Game.EMPTY):
    moves = Route(stops).moves(start, 0)
    return [moves[i].write() for i in sorted(find_hits(robot, moves, game))]


def test_space_to_turn():
    assert ROBOT.reach == pytest.approx(math.hypot(150, 50))
    # the back needs more space than there is, although the robot fits before and after
    start = Pose(300, 100, 0)
    assert hits(ROBOT, start, Stop(600, 100, turn=-180)) == ["turn 180°"]
    assert hits(ROBOT, start, Stop(600, 100, turn=90)) == ["turn 90°"]
    assert hits(Robot.simple("b", 190, 60), start, Stop(600, 100, turn=90)) == []


def test_space_to_drive():
    start = Pose(500, 300, 0)
    assert hits(ROBOT, start, Stop(2300, 300)) == []
    assert hits(ROBOT, start, Stop(2330, 300)) == ["drive forward 1830 mm"]
    # through the barrier, or next to it
    assert hits(ROBOT, Pose(500, 300, 90), Stop(500, 900), game=Game.TENNIS) == ["drive forward 600 mm"]
    assert hits(ROBOT, Pose(300, 300, 90), Stop(300, 900), game=Game.TENNIS) == []
    # only the turn is to blame, if it is fine again after that
    start = Pose(300, 60, 0)
    assert hits(ROBOT, start, Stop(600, 60), Stop(600, 500)) == ["turn 90°"]


def test_places():
    pose = ROBOT.centered(500, 300, 90)
    assert ROBOT.bounds(pose) == pytest.approx((450, 200, 550, 400))
    assert ROBOT.covers(pose, 500, 210) and not ROBOT.covers(pose, 500, 190)
    corner = ROBOT.centered(100, FIELD_HEIGHT - 50, 0)
    small = Robot("a", 120, 80, 60, 40)
    assert small.bounds(keep_at_walls(ROBOT, small, corner)) == pytest.approx(
        (0, FIELD_HEIGHT - 80, 120, FIELD_HEIGHT)
    )


def test_save(tmp_path):
    path = tmp_path / "robots.json"
    assert load_robots(path) == []
    robots = [ROBOT, make_new([ROBOT], ROBOT, "ț")]
    save_robots(path, robots)
    assert load_robots(path) == robots and robots[1].id == 1
    row = '{"id": 0, "name": "a", "length": %s, "width": 100, "front": 50, "left": 50}'
    for text in (
        "{",
        "5",
        "[1]",
        '{"a": 1}',
        f"[{row % 5}]",
        f"[{row % 'NaN'}]",
        f"[{row % 100}, {row % 100}]",
    ):
        path.write_text(text)
        with pytest.raises(ValueError):
            load_robots(path)
