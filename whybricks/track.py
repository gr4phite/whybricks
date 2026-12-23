"""Works out where the robot thinks it is, from the numbers that it prints.

Programs that keep track of their own position print x, y and heading. For
others, the distance of the drive base and the heading are enough.
"""

import math
from bisect import bisect_right
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from whybricks.telemetry import MAX_ROWS

ROBOT = ""
# the trail does not need more detail than this, in mm
TRAIL_STEP = 5
# nothing made of LEGO drives this fast, in mm/s
MAX_SPEED = 1500


@dataclass(frozen=True)
class Pose:
    """In mm or cm, and degrees, in the way that the program counts them. Clockwise is positive."""

    x: float
    y: float
    heading: float | None = None


class Path:
    def __init__(self, step: float = TRAIL_STEP) -> None:
        self._step = step
        self.times: list[float] = []
        self.poses: list[Pose] = []
        self.trail: list[Pose] = []

    def add(self, time: float, pose: Pose) -> None:
        self.times.append(time)
        self.poses.append(pose)
        if len(self.poses) > MAX_ROWS:
            del self.times[: MAX_ROWS // 10], self.poses[: MAX_ROWS // 10]
        last = self.trail[-1] if self.trail else None
        if not last or math.hypot(pose.x - last.x, pose.y - last.y) >= self._step:
            self.trail.append(pose)
            if len(self.trail) > MAX_ROWS:
                del self.trail[: MAX_ROWS // 10]

    def at(self, time: float | None) -> Pose:
        """The newest pose, or the one at some time."""
        return self.poses[-1 if time is None else max(0, bisect_right(self.times, time) - 1)]


class Track(QObject):
    changed = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        # between points of the trail, in what the program counts in
        self.step = float(TRAIL_STEP)
        self.clear()

    def clear(self) -> None:
        # by name, for example "ball" for "ball x" and "ball y"
        self.paths: dict[str, Path] = {}
        # x is forward and y is to the right of where the robot started
        self.is_calculated = False
        self._distance = 0.0
        self._heading: float | None = None
        self._time: float | None = None
        self.changed.emit()

    def add(self, time: float, values: dict[str, float]) -> None:
        values = {name.lower(): value for name, value in values.items()}
        self._heading = values.get("heading", self._heading)
        found = False
        for name in values:
            thing = name[:-1].rstrip()
            y = f"{name[:-1]}y"
            if (name == "x" or name.endswith(" x")) and y in values:
                heading = self._heading if thing == ROBOT else values.get(f"{thing} heading")
                if thing == ROBOT and self.is_calculated:
                    # the program knows better
                    del self.paths[ROBOT]
                    self.is_calculated = False
                self._add(thing, time, Pose(values[name], values[y], heading))
                found = True
        if "distance" in values and "heading" in values and (ROBOT not in self.paths or self.is_calculated):
            self._drive(time, values["distance"], values["heading"])
            found = True
        if found:
            self.changed.emit()

    def _add(self, name: str, time: float, pose: Pose) -> None:
        self.paths.setdefault(name, Path(self.step)).add(time, pose)

    def _drive(self, time: float, distance: float, heading: float) -> None:
        last = self.paths[ROBOT].poses[-1] if self.is_calculated else Pose(0, 0, heading)
        moved = distance - self._distance
        if self._was_reset(distance, time):
            moved = 0
        # in between, the robot turned from the last heading to this one
        turned = math.radians(heading - last.heading)
        direction = math.radians((heading + last.heading) / 2)
        if abs(turned) > 0.001:
            moved *= math.sin(turned / 2) / (turned / 2)
        self.is_calculated = True
        self._distance, self._time = distance, time
        self._add(
            ROBOT,
            time,
            Pose(last.x + moved * math.cos(direction), last.y + moved * math.sin(direction), heading),
        )

    def _was_reset(self, distance: float, time: float) -> bool:
        """Programs can set the distance back to 0 while they run."""
        if self._time is None:
            return False
        moved = abs(distance - self._distance)
        # several lines can arrive at the same time
        elapsed = max(time - self._time, 0.02)
        return abs(distance) < 0.2 * abs(self._distance) and moved > max(20, MAX_SPEED * elapsed)
