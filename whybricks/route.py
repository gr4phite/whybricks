"""Turns places on the field into motions as pseudo code, and back.

With compass turns, the robot turns to a direction on the field. Mistakes in one
turn then don't add up in the next ones, unlike with turns by some angle.
"""

import json
import math
import re
from dataclasses import dataclass, replace

from whybricks.track import Pose
from whybricks.wro import Unit, turn_to

# shorter than this is a click in the same place, in mm
SHORTEST = 5


@dataclass(frozen=True)
class Stop:
    """A place to drive to, in mm on the field."""

    x: float
    y: float
    backwards: bool = False
    # how far to turn after it arrived, or with compass turns, the direction to turn to
    turn: int | None = None


@dataclass(frozen=True)
class Leg:
    # the heading to drive in as the program counts it, and the distance. Backwards is negative.
    heading: int
    distance: int


@dataclass(frozen=True)
class Route:
    stops: tuple[Stop, ...] = ()
    # turns to a direction instead of by an angle
    is_compass: bool = False

    def save(self) -> str:
        return json.dumps(
            {"compass": self.is_compass, "stops": [[s.x, s.y, s.backwards, s.turn] for s in self.stops]}
        )

    @classmethod
    def load(cls, text: str) -> "Route | None":
        """Returns nothing if the text is not a route."""
        try:
            data = json.loads(text)
            stops = [
                Stop(float(x), float(y), bool(backwards), None if turn is None else int(turn))
                for x, y, backwards, turn in data["stops"]
            ]
            if not all(abs(s.x) < 10_000 and abs(s.y) < 10_000 for s in stops):
                return None
            return cls(tuple(stops), bool(data["compass"]))
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            return None

    def legs(self, frame: Pose) -> list[Leg]:
        """What to drive from the start. The heading of the frame is what the program calls 0."""
        result = []
        x, y = frame.x, frame.y
        for stop in self.stops:
            direction = math.degrees(math.atan2(stop.y - y, stop.x - x)) - frame.heading
            distance = math.hypot(stop.x - x, stop.y - y)
            if stop.backwards:
                direction, distance = direction + 180, -distance
            leg = Leg(round(turn_to(direction)), round(distance))
            result.append(leg)
            # go on from where the rounded numbers lead, so that mistakes don't add up
            x, y = _drive(x, y, leg, frame)
        return result

    def headings(self, frame: Pose, start_heading: float) -> list[tuple[int, int]]:
        """The heading at each stop: on arrival and after the last turn there."""
        result = []
        heading = round(turn_to(start_heading))
        for stop, leg in zip(self.stops, self.legs(frame)):
            arrival = leg.heading if abs(leg.distance) >= SHORTEST else heading
            heading = arrival
            if stop.turn is not None:
                heading = round(turn_to(stop.turn if self.is_compass else arrival + stop.turn))
            result.append((arrival, heading))
        return result

    def with_compass(self, is_compass: bool, frame: Pose, start_heading: float) -> "Route":
        """The same motions, written in the other way."""
        if is_compass == self.is_compass:
            return self
        stops = []
        for stop, (arrival, last) in zip(self.stops, self.headings(frame, start_heading)):
            if stop.turn is not None:
                stop = replace(stop, turn=last if is_compass else round(turn_to(last - arrival)))
            stops.append(stop)
        return Route(tuple(stops), is_compass)

    def change(self, index: int, **values: object) -> "Route":
        stops = list(self.stops)
        stops[index] = replace(stops[index], **values)
        return replace(self, stops=tuple(stops))

    def remove(self, index: int) -> "Route":
        return replace(self, stops=self.stops[:index] + self.stops[index + 1 :])

    def insert(self, index: int, stop: Stop) -> "Route":
        return replace(self, stops=(*self.stops[:index], stop, *self.stops[index:]))


def _drive(x: float, y: float, leg: Leg, frame: Pose) -> tuple[float, float]:
    direction = math.radians(frame.heading + leg.heading)
    return x + leg.distance * math.cos(direction), y + leg.distance * math.sin(direction)


# as pseudo code. Teams have their own functions to drive, so this only says what to do.


def describe_route(
    route: Route, frame: Pose, start_heading: float, unit: Unit = Unit.MM
) -> list[tuple[int, str]]:
    """The steps, each with the number of the stop that it is for.

    The heading at the start only matters for turns by an angle.
    """
    steps = []
    heading = round(start_heading)

    def turn(index: int, wanted: int) -> None:
        nonlocal heading
        angle = round(turn_to(wanted - heading))
        if angle and route.is_compass:
            steps.append((index, f"turn to {wanted}°"))
        elif angle:
            # to the right is positive, as in Pybricks
            steps.append((index, f"turn {angle}°"))
        heading = wanted

    headings = route.headings(frame, start_heading)
    for i, (leg, (arrival, last)) in enumerate(zip(route.legs(frame), headings)):
        if abs(leg.distance) >= SHORTEST:
            turn(i, arrival)
            way = "forward" if leg.distance > 0 else "backward"
            steps.append((i, f"drive {way} {unit.write(abs(leg.distance))} {unit.value}"))
        turn(i, last)
    return steps


HEADER = re.compile(r"([ \t]*)#[ \t]*Route (\S.*?):[ \t]*")
STEP = re.compile(
    r"[ \t]*#[ \t]*(?:drive (?P<way>forward|backward) (?P<distance>\d+(?:\.\d+)?) (?P<unit>mm|cm)[ \t]*"
    r"|turn (?P<to>to )?(?P<angle>-?\d+)°?[ \t]*)"
)


@dataclass(frozen=True)
class Written:
    """A route in the comments of a program, and which lines it takes."""

    route: Route
    first: int
    last: int
    indent: str


def find_routes(source: str, frame: Pose, start_heading: float) -> dict[str, Written]:
    """This also works while the rest of the program has mistakes."""
    lines = source.split("\n")
    result = {}
    for first, line in enumerate(lines):
        header = HEADER.fullmatch(line)
        if not header:
            continue
        steps = []
        for text in lines[first + 1 :]:
            if not (step := STEP.fullmatch(text)):
                break
            steps.append(step)
        if steps:
            route = _read_steps(steps, frame, start_heading)
            result[header[2]] = Written(route, first, first + len(steps), header[1])
    return result


def _read_steps(steps: list[re.Match], frame: Pose, start_heading: float) -> Route:
    is_compass = any(step["to"] for step in steps)
    x, y, heading = frame.x, frame.y, round(start_heading)
    stops: list[Stop] = []
    # what the last turn was, until it is clear if it belongs to a stop
    pending: int | None = None

    def add_turn(angle: int) -> None:
        # without a place to drive to, it turns where it is
        if not stops:
            stops.append(Stop(x, y))
        stops[-1] = replace(stops[-1], turn=angle)

    for step in steps:
        if step["way"]:
            distance = round(float(step["distance"]) * (10 if step["unit"] == "cm" else 1))
            distance = distance if step["way"] == "forward" else -distance
            x, y = _drive(x, y, Leg(heading, distance), frame)
            stops.append(Stop(x, y, distance < 0))
            pending = None
            continue
        if pending is not None:
            add_turn(pending)
        pending = int(step["angle"])
        heading = pending if step["to"] else heading + pending
    if pending is not None:
        add_turn(pending)
    return Route(tuple(stops), is_compass)


def put_route(source: str, name: str, steps: list[str], old: Written | None, line: int) -> tuple[str, int]:
    """Replaces the comments of a route, or puts them above a line. Returns the line where they are."""
    program = source.split("\n")
    if old:
        first, last, indent = old.first, old.last + 1, old.indent
    else:
        first = last = min(line, len(program) - 1)
        indent = re.match(r"[ \t]*", program[first])[0]
    program[first:last] = [f"{indent}# {text}" for text in (f"Route {name}:", *steps)]
    return "\n".join(program), first
