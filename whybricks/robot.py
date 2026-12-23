"""The shapes of a team's robots, and how much space they need to drive and turn."""

import json
import math
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from whybricks.route import Move
from whybricks.track import Pose
from whybricks.wro import BARRIER, FIELD_HEIGHT, FIELD_WIDTH, Game

SMALLEST, LARGEST = 10, 1000
MAX_ROBOTS = 20
# touching a wall is fine, and nobody measures better than this, in mm
TOLERANCE = 3
# between two outlines of a robot that turns, in degrees
TURN_STEP = 5

Polygon = list[tuple[float, float]]


@dataclass(frozen=True)
class Robot:
    """In mm. The robot turns around the point in the middle between its wheels."""

    name: str
    length: float
    width: float
    # from the turning point to the edges
    front: float
    left: float
    # to remember where it starts, also with another name
    id: int = 0

    @classmethod
    def simple(cls, name: str, length: float, width: float) -> "Robot":
        """Turns around its center."""
        return cls(name, length, width, length / 2, width / 2)

    @property
    def is_sane(self) -> bool:
        return (
            all(SMALLEST <= v <= LARGEST for v in (self.length, self.width))
            and 0 <= self.front <= self.length
            and 0 <= self.left <= self.width
            and self.id >= 0
        )

    @property
    def reach(self) -> float:
        """From the turning point to the corner that is the farthest away."""
        return math.hypot(max(self.front, self.length - self.front), max(self.left, self.width - self.left))

    def outline(self, pose: Pose, distance: float = 0) -> Polygon:
        """The corners on the field, also of all that it covers while it drives straight."""
        front, back = self.front + max(0, distance), self.front - self.length + min(0, distance)
        left, right = -self.left, self.width - self.left
        a = math.radians(pose.heading or 0)
        cos, sin = math.cos(a), math.sin(a)
        corners = ((front, left), (front, right), (back, right), (back, left))
        return [(pose.x + x * cos - y * sin, pose.y + x * sin + y * cos) for x, y in corners]

    def covers(self, pose: Pose, x: float, y: float) -> bool:
        a = math.radians(pose.heading or 0)
        x, y = x - pose.x, y - pose.y
        ahead, right = x * math.cos(a) + y * math.sin(a), y * math.cos(a) - x * math.sin(a)
        return (
            self.front - self.length <= ahead <= self.front and -self.left <= right <= self.width - self.left
        )

    def centered(self, x: float, y: float, heading: float) -> Pose:
        """The pose that has the middle of the robot at a place."""
        (x1, y1), _, (x2, y2), _ = self.outline(Pose(0, 0, heading))
        return Pose(round(x - (x1 + x2) / 2), round(y - (y1 + y2) / 2), heading)

    def bounds(self, pose: Pose) -> tuple[float, float, float, float]:
        """Left, top, right and bottom."""
        corners = self.outline(pose)
        xs, ys = [x for x, _ in corners], [y for _, y in corners]
        return min(xs), min(ys), max(xs), max(ys)

    def sweep(self, move: Move) -> list[Polygon]:
        """Everything that the robot covers in a motion."""
        if move.is_drive:
            return [self.outline(move.start, move.amount)]
        count = max(1, math.ceil(abs(move.amount) / TURN_STEP))
        start = move.start
        return [
            self.outline(Pose(start.x, start.y, start.heading + move.amount * i / count))
            for i in range(count + 1)
        ]


# walls


def keep_at_walls(old: Robot, new: Robot, start: Pose) -> Pose:
    """After its size changed, a robot that stood against a wall still does."""
    before, after = old.bounds(start), new.bounds(start)
    x, y = start.x, start.y
    if abs(before[0]) <= TOLERANCE:
        x -= after[0]
    elif abs(before[2] - FIELD_WIDTH) <= TOLERANCE:
        x += FIELD_WIDTH - after[2]
    if abs(before[1]) <= TOLERANCE:
        y -= after[1]
    elif abs(before[3] - FIELD_HEIGHT) <= TOLERANCE:
        y += FIELD_HEIGHT - after[3]
    return Pose(round(x), round(y), start.heading)


def get_walls(game: Game) -> list[tuple[float, float, float, float]]:
    """What is on the field besides the border, as left, top, right and bottom."""
    return [BARRIER] if game == Game.TENNIS else []


def _touches(polygon: Polygon, wall: tuple[float, float, float, float]) -> bool:
    """If two shapes without dents overlap: then there is no line between them."""
    left, top, right, bottom = wall
    other = [(left, top), (right, top), (right, bottom), (left, bottom)]
    for i, (x1, y1) in enumerate(polygon[:2]):
        x2, y2 = polygon[i + 1]
        length = math.hypot(x2 - x1, y2 - y1)
        for ax, ay in (((x2 - x1) / length, (y2 - y1) / length), (1, 0), (0, 1)):
            mine = [x * ax + y * ay for x, y in polygon]
            theirs = [x * ax + y * ay for x, y in other]
            if max(mine) <= min(theirs) + TOLERANCE or max(theirs) <= min(mine) + TOLERANCE:
                return False
    return True


def find_hits(robot: Robot, moves: list[Move], game: Game) -> set[int]:
    """The numbers of the motions that don't have enough space."""
    walls = get_walls(game)

    def is_free(polygon: Polygon) -> bool:
        return not _is_outside(polygon) and not any(_touches(polygon, wall) for wall in walls)

    result = set()
    for i, move in enumerate(moves):
        polygons = robot.sweep(move)
        if move.is_drive and not is_free(robot.outline(move.start)):
            # it was the motion before that brought it there
            a = math.radians(move.start.heading)
            x, y = move.start.x + move.amount * math.cos(a), move.start.y + move.amount * math.sin(a)
            polygons = [robot.outline(Pose(x, y, move.start.heading))]
        if not all(map(is_free, polygons)):
            result.add(i)
    return result


def _is_outside(polygon: Polygon) -> bool:
    return not all(
        -TOLERANCE <= x <= FIELD_WIDTH + TOLERANCE and -TOLERANCE <= y <= FIELD_HEIGHT + TOLERANCE
        for x, y in polygon
    )


# the file is in the project, so that a team can share it with git


def load_robots(path: Path) -> list[Robot]:
    """Raises ValueError if the file is not right. No file means no robots."""
    try:
        data = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return []
    try:
        robots = [
            Robot(
                str(r["name"])[:40],
                *(float(r[k]) for k in ("length", "width", "front", "left")),
                int(r["id"]),
            )
            for r in data[:MAX_ROBOTS]
        ]
    except (KeyError, TypeError, OverflowError) as e:
        raise ValueError(path.name) from e
    if not all(r.is_sane for r in robots) or len({r.id for r in robots}) < len(robots):
        raise ValueError(path.name)
    return robots


def save_robots(path: Path, robots: Iterable[Robot]) -> None:
    names = ("id", "name", "length", "width", "front", "left")
    rows = [{name: getattr(r, name) for name in names} for r in robots]
    path.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", "utf-8")


def with_robot(robots: list[Robot], robot: Robot) -> list[Robot]:
    """Replaces the one with the same id, or adds it at the end."""
    if any(r.id == robot.id for r in robots):
        return [robot if r.id == robot.id else r for r in robots]
    return [*robots, robot]


def make_new(robots: list[Robot], like: Robot, name: str) -> Robot:
    return replace(like, name=name, id=max(r.id for r in robots) + 1)
