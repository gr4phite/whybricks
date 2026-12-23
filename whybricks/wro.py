"""What is specific to the World Robot Olympiad. Lengths are in mm.

Positions on the field count from the top left corner, with y going down. An
angle of 0 points to the right and clockwise is positive.
"""

import csv
import math
import random
import re
import time
from collections.abc import Callable
from dataclasses import astuple, dataclass, fields
from enum import Enum, auto
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from whybricks.track import Pose

FIELD_WIDTH = 2362
FIELD_HEIGHT = 1143

MISSION_TIME = 120
# seconds that a match of Double Tennis can take
MATCH_TIMES = range(60, 121, 5)
# from then on, a match ends if all orange balls are on one side
MARK_TIME = 30


class Game(Enum):
    TENNIS = "tennis"
    ELEMENTARY = "elementary"
    JUNIOR = "junior"
    SENIOR = "senior"
    OTHER = "other"
    EMPTY = "empty"

    @property
    def is_mission(self) -> bool:
        return self is not Game.TENNIS

    @property
    def has_official_mat(self) -> bool:
        return self in (Game.ELEMENTARY, Game.JUNIOR, Game.SENIOR)

    @property
    def robot_size(self) -> int:
        """The largest that a robot may be at the start."""
        return 250 if self.is_mission else 200


# lengths


class Unit(Enum):
    """What a program counts positions in. The field shows lengths in the same unit."""

    MM = "mm"
    CM = "cm"

    @property
    def size(self) -> int:
        """In mm."""
        return 10 if self is Unit.CM else 1

    def write(self, length: float) -> str:
        """Without the unit. The precision is 1 mm in both."""
        length = round(length)
        return f"{length / self.size:g}"


# positions


class Origin(Enum):
    """Where programs count x and y from, and which way y goes."""

    START_RIGHT = "start-right"
    START_LEFT = "start-left"
    BOTTOM_LEFT = "bottom-left"
    TOP_LEFT = "top-left"


def to_field(pose: Pose, start: Pose, origin: Origin) -> Pose:
    """Turns what a program printed into a position on the field."""
    heading = None if pose.heading is None else start.heading + pose.heading
    if origin == Origin.TOP_LEFT:
        return Pose(pose.x, pose.y, heading)
    if origin == Origin.BOTTOM_LEFT:
        return Pose(pose.x, FIELD_HEIGHT - pose.y, heading)
    right = pose.y if origin == Origin.START_RIGHT else -pose.y
    a = math.radians(start.heading)
    return Pose(
        start.x + pose.x * math.cos(a) - right * math.sin(a),
        start.y + pose.x * math.sin(a) + right * math.cos(a),
        heading,
    )


def from_field(x: float, y: float, start: Pose, origin: Origin) -> tuple[float, float]:
    if origin == Origin.TOP_LEFT:
        return x, y
    if origin == Origin.BOTTOM_LEFT:
        return x, FIELD_HEIGHT - y
    a = math.radians(start.heading)
    x, y = x - start.x, y - start.y
    right = y * math.cos(a) - x * math.sin(a)
    return x * math.cos(a) + y * math.sin(a), right if origin == Origin.START_RIGHT else -right


def turn_to(angle: float) -> float:
    """The shortest turn that has the same result, from -180 to 180."""
    return 180 - (180 - angle) % 360


# Double Tennis

START_ZONES = (Pose(100, 220, 0), Pose(100, 782, 0), Pose(2262, 361, 180), Pose(2262, 923, 180))
# on each line of the left half, the ball is on one of two places
BALL_LINES = (220, 460, 782, 1022)
BALL_PLACES = (670, 520)
# between the halves, as left, top, right and bottom
BARRIER = (400, 563, 1962, 580)
ORANGE_BALLS = 9
PURPLE_BALLS = 2


@dataclass(frozen=True)
class Balls:
    orange: tuple[tuple[int, int], ...]
    purple: tuple[tuple[int, int], ...]


def draw_balls() -> Balls:
    places = [random.randrange(2) for _ in BALL_LINES]
    line = random.randrange(len(BALL_LINES))

    def both_halves(balls: list[tuple[int, int]]) -> list[tuple[int, int]]:
        return balls + [(FIELD_WIDTH - x, FIELD_HEIGHT - y) for x, y in balls]

    orange = both_halves([(BALL_PLACES[p], y) for p, y in zip(places, BALL_LINES)])
    # on the free place of a line
    purple = both_halves([(BALL_PLACES[1 - places[line]], BALL_LINES[line])])
    return Balls((*orange, (FIELD_WIDTH // 2, FIELD_HEIGHT // 2)), tuple(purple))


def ball_score(orange: int, purple: int) -> int:
    """The team with the lowest score wins."""
    return orange - 2 * purple


# RoboMission


@dataclass(frozen=True)
class Mission:
    name: str
    points: int
    most: int = 1


@dataclass(frozen=True)
class Sheet:
    """Missions with their points, and things that are placed at random."""

    missions: tuple[Mission, ...] = ()
    groups: tuple[tuple[str, tuple[str, ...]], ...] = ()

    @property
    def shuffled(self) -> list[tuple[str, list[str]]]:
        return [(name, random.sample(items, len(items))) for name, items in self.groups]


class SheetError(ValueError):
    def __init__(self, line: str):
        super().__init__(line)
        self.line = line


def parse_sheet(text: str) -> Sheet:
    missions, groups = [], []
    for line in filter(None, map(str.strip, text.splitlines())):
        name, colon, rest = line.rpartition(":")
        name = name.strip()
        if match := re.fullmatch(r"\s*(-?\d{1,5})(?:\s*[x×*]\s*(\d{1,3}))?\s*", rest):
            missions.append(Mission(name, int(match[1]), int(match[2] or 1)))
        elif len(items := tuple(filter(None, map(str.strip, rest.split(","))))) > 1:
            groups.append((name, items))
        else:
            raise SheetError(line)
        if not name or not colon:
            raise SheetError(line)
    return Sheet(tuple(missions), tuple(groups))


# runs


@dataclass(frozen=True)
class Run:
    date: str
    game: str
    program: str
    score: int
    # what the other team got
    against: int | None
    seconds: int
    note: str


def load_runs(path: Path) -> list[Run]:
    """Reads what it can. The file can be edited in a spreadsheet."""
    runs = []
    try:
        with path.open(newline="", encoding="utf-8-sig") as file:
            for row in csv.DictReader(file):
                try:
                    against = int(row["against"]) if row["against"] else None
                    numbers = int(row["score"]), against, int(row["seconds"])
                    runs.append(Run(row["date"], row["game"], row["program"], *numbers, row["note"] or ""))
                except (KeyError, TypeError, ValueError):
                    continue
    except FileNotFoundError:
        pass
    return runs


def _no_formula(value: object) -> object:
    """Spreadsheets run what starts like this, also if it is only a note."""
    return f"'{value}" if isinstance(value, str) and value[:1] in tuple("=+-@\t\r") and value else value


def add_run(path: Path, run: Run) -> None:
    is_new = not path.exists() or not path.stat().st_size
    ends_well = is_new or path.read_bytes().endswith(b"\n")
    with path.open("a", newline="", encoding="utf-8") as file:
        if not ends_well:
            file.write("\n")
        writer = csv.writer(file, lineterminator="\n")
        if is_new:
            writer.writerow([f.name for f in fields(Run)])
        writer.writerow(["" if v is None else _no_formula(v) for v in astuple(run)])


def delete_run(path: Path, run: Run) -> None:
    """Removes one line and leaves the rest of the file as it is."""
    with path.open(newline="", encoding="utf-8-sig") as file:
        rows = list(csv.reader(file))
    wanted = ["" if v is None else str(v) for v in astuple(run)]
    names = [f.name for f in fields(Run)]
    for i, row in enumerate(rows[1:], 1):
        values = dict(zip(rows[0], row))
        if [values.get(n, "") for n in names] == wanted:
            del rows[i]
            break
    part = path.with_suffix(".part")
    with part.open("w", newline="", encoding="utf-8") as file:
        csv.writer(file, lineterminator="\n").writerows(rows)
    part.replace(path)


def best_run(runs: list[Run]) -> Run | None:
    """With the same points, the faster one is better."""
    return max(runs, key=lambda r: (r.score, -r.seconds), default=None)


# time


class ClockState(Enum):
    READY = auto()
    RUNNING = auto()
    DONE = auto()


class MatchClock(QObject):
    changed = Signal()
    started = Signal()
    marked = Signal()
    # only if the time is up, not if somebody stops it
    expired = Signal()

    def __init__(self, parent: QObject | None = None, now: Callable[[], float] = time.monotonic):
        super().__init__(parent)
        self._now = now
        self._begin = 0.0
        self._elapsed = 0.0
        self._was_marked = False
        self.length = MISSION_TIME
        self.state = ClockState.READY
        self._timer = QTimer(self, interval=50)
        self._timer.timeout.connect(self.tick)

    @property
    def is_running(self) -> bool:
        return self.state == ClockState.RUNNING

    @property
    def elapsed(self) -> float:
        elapsed = self._now() - self._begin if self.is_running else self._elapsed
        return min(elapsed, self.length)

    @property
    def text(self) -> str:
        left = math.ceil(self.length - self.elapsed)
        return f"{left // 60}:{left % 60:02}"

    def reset(self, length: int) -> None:
        self._timer.stop()
        self.length = length
        self._elapsed = 0.0
        self.state = ClockState.READY
        self.changed.emit()

    def start(self) -> None:
        """Also starts over if it was already running."""
        self._begin = self._now()
        self._was_marked = False
        self.state = ClockState.RUNNING
        self._timer.start()
        self.started.emit()
        self.changed.emit()

    def stop(self) -> None:
        if self.is_running:
            self._elapsed = self.elapsed
            self.state = ClockState.DONE
            self._timer.stop()
            self.changed.emit()

    def tick(self) -> None:
        if not self.is_running:
            return
        if self.elapsed >= MARK_TIME and not self._was_marked:
            self._was_marked = True
            self.marked.emit()
        if self.elapsed >= self.length:
            self.stop()
            self.expired.emit()
        else:
            self.changed.emit()
