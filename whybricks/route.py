"""Turns places on the field into motions as pseudo code, and back.

With a compass turn, the robot turns to a direction on the field. Mistakes in one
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
    # how far to turn after it arrived, or with a compass turn, the direction to turn to
    turn: int | None = None
    # if the turns before and after the way to here are compass turns
    compass: bool = False
    turn_compass: bool = False


@dataclass(frozen=True)
class Move:
    """A single motion."""

    # the stop that it belongs to
    index: int
    is_drive: bool
    # on the field
    start: Pose
    # in mm, or how far to turn. Backwards and to the left are negative.
    amount: int
    # what the program calls the direction after it
    heading: int
    is_compass: bool = False
    # if it turns at the stop, instead of towards it
    is_last: bool = False

    def write(self, unit: Unit = Unit.MM) -> str:
        """As pseudo code. Teams have their own functions to drive, so this only says what to do."""
        if self.is_drive:
            way = "forward" if self.amount > 0 else "backward"
            return f"drive {way} {unit.write(abs(self.amount))} {unit.value}"
        # to the right is positive, as in Pybricks
        return f"turn to {self.heading}°" if self.is_compass else f"turn {self.amount}°"


@dataclass(frozen=True)
class Leg:
    # the heading to drive in as the program counts it, and the distance. Backwards is negative.
    heading: int
    distance: int


@dataclass(frozen=True)
class Route:
    stops: tuple[Stop, ...] = ()

    def save(self) -> str:
        rows = [[s.x, s.y, s.backwards, s.turn, s.compass, s.turn_compass] for s in self.stops]
        return json.dumps({"stops": rows})

    @classmethod
    def load(cls, text: str) -> "Route | None":
        """Returns nothing if the text is not a route."""
        try:
            data = json.loads(text)
            stops = []
            for x, y, backwards, turn, *kinds in data["stops"]:
                # it used to be the same for the whole route
                compass, turn_compass = kinds or [data["compass"]] * 2
                turn = None if turn is None else round(turn_to(int(turn)))
                stops.append(
                    Stop(float(x), float(y), bool(backwards), turn, bool(compass), bool(turn_compass))
                )
            if not all(abs(s.x) < 10_000 and abs(s.y) < 10_000 for s in stops):
                return None
            return cls(tuple(stops))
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
                heading = round(turn_to(stop.turn if stop.turn_compass else arrival + stop.turn))
            result.append((arrival, heading))
        return result

    def moves(self, frame: Pose, start_heading: float) -> list[Move]:
        """What the robot does. The heading at the start only matters for the first turn."""
        result = []
        x, y, heading = frame.x, frame.y, round(start_heading)

        def add(index: int, is_drive: bool, amount: int, wanted: int, *kind: bool) -> None:
            nonlocal heading
            if amount:
                start = Pose(x, y, frame.heading + heading)
                result.append(Move(index, is_drive, start, amount, wanted, *kind))
            heading = wanted

        headings = self.headings(frame, start_heading)
        for i, (stop, leg, (arrival, last)) in enumerate(zip(self.stops, self.legs(frame), headings)):
            if abs(leg.distance) >= SHORTEST:
                add(i, False, round(turn_to(arrival - heading)), arrival, stop.compass)
                add(i, True, leg.distance, arrival)
            x, y = _drive(x, y, leg, frame)
            add(i, False, round(turn_to(last - heading)), last, stop.turn_compass, True)
        return result

    def with_move(self, move: Move, value: float, frame: Pose) -> "Route":
        """Changes the number of a motion, in the way that it is written. The other stops stay."""
        if move.is_last:
            return self.change(move.index, turn=round(turn_to(value)))
        distance, heading = move.amount, move.heading
        if move.is_drive:
            distance = value if move.amount > 0 else -value
        else:
            leg = self.legs(frame)[move.index]
            heading = value if move.is_compass else move.heading - move.amount + value
            distance = leg.distance
        x, y = _drive(move.start.x, move.start.y, Leg(heading, distance), frame)
        return self.change(move.index, x=x, y=y, backwards=distance < 0)

    def with_compass(
        self, is_compass: bool, frame: Pose, start_heading: float, index: int | None = None
    ) -> "Route":
        """The same motions, written in the other way. For one stop, or all of them."""
        stops = []
        for i, (stop, (arrival, last)) in enumerate(zip(self.stops, self.headings(frame, start_heading))):
            if index in (None, i):
                turn = stop.turn
                if turn is not None:
                    turn = last if is_compass else round(turn_to(last - arrival))
                stop = replace(stop, turn=turn, compass=is_compass, turn_compass=is_compass)
            stops.append(stop)
        return Route(tuple(stops))

    def change(self, index: int, **values: object) -> "Route":
        stops = list(self.stops)
        stops[index] = replace(stops[index], **values)
        return Route(tuple(stops))

    def remove(self, index: int) -> "Route":
        return Route(self.stops[:index] + self.stops[index + 1 :])

    def insert(self, index: int, stop: Stop) -> "Route":
        return Route((*self.stops[:index], stop, *self.stops[index:]))


def _drive(x: float, y: float, leg: Leg, frame: Pose) -> tuple[float, float]:
    direction = math.radians(frame.heading + leg.heading)
    return x + leg.distance * math.cos(direction), y + leg.distance * math.sin(direction)


def describe_route(
    route: Route, frame: Pose, start_heading: float, unit: Unit = Unit.MM
) -> list[tuple[int, str]]:
    """The steps, each with the number of the stop that it is for."""
    return [(move.index, move.write(unit)) for move in route.moves(frame, start_heading)]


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
    x, y, heading = frame.x, frame.y, round(start_heading)
    stops: list[Stop] = []
    # without a turn, it is the same kind as the one before
    is_compass = next((bool(step["to"]) for step in steps if not step["way"]), False)
    # what the last turn was, until it is clear if it belongs to a stop
    pending: int | None = None

    def add_turn(angle: int) -> None:
        # without a place to drive to, it turns where it is
        if not stops:
            stops.append(Stop(x, y, compass=is_compass))
        stops[-1] = replace(stops[-1], turn=angle, turn_compass=is_compass)

    for step in steps:
        if step["way"]:
            distance = round(float(step["distance"]) * (10 if step["unit"] == "cm" else 1))
            distance = distance if step["way"] == "forward" else -distance
            x, y = _drive(x, y, Leg(heading, distance), frame)
            stops.append(Stop(x, y, distance < 0, compass=is_compass, turn_compass=is_compass))
            pending = None
            continue
        if pending is not None:
            add_turn(pending)
        is_compass = bool(step["to"])
        pending = int(step["angle"])
        heading = pending if is_compass else heading + pending
    if pending is not None:
        add_turn(pending)
    return Route(tuple(stops))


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
