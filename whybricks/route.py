"""Turns places on the field into motions for a drive base, and back.

With compass turns, the robot turns to a direction on the field. Mistakes in one
turn then don't add up in the next ones, unlike with turns by some angle.
"""

import ast
import math
from dataclasses import dataclass, replace

from whybricks.track import Pose
from whybricks.wro import turn_to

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


# in programs


@dataclass(frozen=True)
class Names:
    """What the program calls its robot."""

    robot: str = "drive_base"
    hub: str = "hub"


def find_names(source: str) -> Names:
    """Looks for the drive base and the hub. Raises SyntaxError."""
    names = Names()
    for node in ast.parse(source).body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call)
        ):
            kind = ast.unparse(node.value.func).split(".")[-1]
            if kind == "DriveBase":
                names = replace(names, robot=node.targets[0].id)
            elif kind.endswith(("Hub", "Brick")):
                names = replace(names, hub=node.targets[0].id)
    return names


TURN_NAME = "turn_to"


def write_turn(names: Names) -> str:
    return "\n".join(
        [
            f"def {TURN_NAME}(heading):",
            '    """Turns to a direction on the field, on the shortest way."""',
            f"    {names.robot}.turn((heading - {names.hub}.imu.heading() + 180) % 360 - 180)",
        ]
    )


def write_route(name: str, route: Route, frame: Pose, start_heading: float, names: Names) -> str:
    """A function that drives the route. The heading at the start only matters for turns by an angle."""
    lines = [f"def {name}():"]
    heading = round(start_heading)

    def turn(wanted: int) -> None:
        nonlocal heading
        angle = round(turn_to(wanted - heading))
        if angle:
            lines.append(
                f"    {TURN_NAME}({wanted})" if route.is_compass else f"    {names.robot}.turn({angle})"
            )
        heading = wanted

    for stop, leg in zip(route.stops, route.legs(frame)):
        if abs(leg.distance) >= SHORTEST:
            turn(leg.heading)
            lines.append(f"    {names.robot}.straight({leg.distance})")
        if stop.turn is not None:
            turn(stop.turn)
    return "\n".join(lines if len(lines) > 1 else [*lines, "    pass"])


def find_routes(source: str, frame: Pose, start_heading: float) -> dict[str, Route]:
    """Functions that only turn and drive, so that they can be shown on the field."""
    result = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef) and not node.args.args and node.name != TURN_NAME:
            route = _read_route(node, frame, start_heading)
            if route and route.stops:
                result[node.name] = route
    return result


def _read_route(function: ast.FunctionDef, frame: Pose, start_heading: float) -> Route | None:
    x, y, heading = frame.x, frame.y, start_heading
    stops: list[Stop] = []
    is_compass = False
    turned = False
    for node in function.body:
        call = node.value if isinstance(node, ast.Expr) else None
        if isinstance(call, ast.Constant):
            continue
        if not isinstance(call, ast.Call) or len(call.args) != 1 or call.keywords:
            return None
        try:
            number = ast.literal_eval(call.args[0])
        except (ValueError, TypeError, SyntaxError):
            return None
        if not isinstance(number, int | float):
            return None
        kind = ast.unparse(call.func).split(".")[-1]
        if kind == "straight":
            x, y = _drive(x, y, Leg(heading, number), frame)
            stops.append(Stop(x, y, number < 0))
            turned = False
        elif kind in ("turn", TURN_NAME):
            is_compass = is_compass or kind == TURN_NAME
            heading = number if kind == TURN_NAME else heading + number
            turned = True
        else:
            return None
    if turned and stops:
        stops[-1] = replace(stops[-1], turn=round(turn_to(heading)))
    return Route(tuple(stops), is_compass)
