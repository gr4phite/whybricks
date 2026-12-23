"""Turns places on the field into motions as pseudo code, and back.

With compass turns, the robot turns to a direction on the field. Mistakes in one
turn then don't add up in the next ones, unlike with turns by some angle.
"""

import math
import re
from dataclasses import dataclass, replace

from whybricks.track import Pose
from whybricks.wro import Origin, from_field, turn_to

# shorter than this is a click in the same place, in mm
SHORTEST = 5


@dataclass(frozen=True)
class Stop:
    """A place to drive to, in mm on the field."""

    x: float
    y: float
    backwards: bool = False
    # the direction to turn to after it arrived, as the program counts it
    turn: int | None = None


@dataclass(frozen=True)
class Leg:
    # the heading to drive in as the program counts it, and the distance. Backwards is negative.
    heading: int
    distance: int


@dataclass(frozen=True)
class Route:
    stops: tuple[Stop, ...] = ()
    is_compass: bool = True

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


def describe_route(route: Route, frame: Pose, start_heading: float, origin: Origin) -> list[tuple[int, str]]:
    """The steps, each with the number of the stop that it is for.

    The heading at the start only matters for turns by an angle.
    """
    steps = []
    heading = round(start_heading)
    x, y = frame.x, frame.y

    def turn(index: int, wanted: int) -> None:
        nonlocal heading
        angle = round(turn_to(wanted - heading))
        if angle and route.is_compass:
            steps.append((index, f"turn to {wanted}°"))
        elif angle:
            steps.append((index, f"turn {'right' if angle > 0 else 'left'} {abs(angle)}°"))
        heading = wanted

    for i, (stop, leg) in enumerate(zip(route.stops, route.legs(frame))):
        x, y = _drive(x, y, leg, frame)
        if abs(leg.distance) >= SHORTEST:
            turn(i, leg.heading)
            way = "forward" if leg.distance > 0 else "backward"
            place = from_field(x, y, frame, origin)
            # adding 0 turns -0 into 0
            place = f"x {round(place[0]) + 0}, y {round(place[1]) + 0}"
            steps.append((i, f"drive {way} {abs(leg.distance)} mm to {place}"))
        if stop.turn is not None:
            turn(i, stop.turn)
    return steps


HEADER = re.compile(r"([ \t]*)#[ \t]*Route (\S.*?):[ \t]*")
STEP = re.compile(
    r"[ \t]*#[ \t]*(?:drive (?P<way>forward|backward) (?P<distance>\d+) mm\b.*"
    r"|turn (?P<side>to|right|left) (?P<angle>-?\d+)°?[ \t]*)"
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
    x, y, heading = frame.x, frame.y, start_heading
    stops: list[Stop] = []
    is_compass, turned = True, False
    for step in steps:
        if step["way"]:
            distance = int(step["distance"]) * (1 if step["way"] == "forward" else -1)
            x, y = _drive(x, y, Leg(heading, distance), frame)
            stops.append(Stop(x, y, distance < 0))
            turned = False
            continue
        angle = int(step["angle"])
        is_compass = is_compass and step["side"] == "to"
        heading = {"to": angle, "right": heading + angle, "left": heading - angle}[step["side"]]
        turned = True
    if turned:
        # without a place to drive to, it turns where it is
        stops = stops or [Stop(x, y)]
        stops[-1] = replace(stops[-1], turn=round(turn_to(heading)))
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
