"""Finds out which place on the field a pixel of a camera shows.

The field is flat, so points that are known in both are enough to work out a
projection from one to the other. It can't correct a lens that bends straight lines.
"""

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from whybricks.track import Pose
from whybricks.wro import Origin, Unit, from_field, to_field

# places further away than this are too close to the horizon to be useful, in mm
FAR = 4000
MIN_POINTS = 4
MAX_NUMBER = 100_000

Point = tuple[float, float]


class CalibrationError(ValueError):
    pass


@dataclass(frozen=True)
class Projection:
    """Nine numbers, in rows of three. The last one is 1 if possible."""

    m: tuple[float, ...]
    # which side of the horizon the field is on
    side: int = 1

    def apply(self, x: float, y: float) -> Point | None:
        """Returns nothing for places at or above the horizon."""
        a, b, c, d, e, f, g, h, i = self.m
        w = g * x + h * y + i
        if w * self.side <= 1e-9:
            return None
        return (a * x + b * y + c) / w, (d * x + e * y + f) / w

    def apply_inverse(self, x: float, y: float) -> Point | None:
        """From the target back to the source, if that is on the right side of the horizon."""
        point = self.inverse().apply(x, y)
        back = self.apply(*point) if point else None
        return point if back and math.dist(back, (x, y)) < 1 else None

    def inverse(self) -> "Projection":
        a, b, c, d, e, f, g, h, i = self.m
        adjugate = (
            e * i - f * h, c * h - b * i, b * f - c * e,
            f * g - d * i, a * i - c * g, c * d - a * f,
            d * h - e * g, b * g - a * h, a * e - b * d,
        )  # fmt: skip
        determinant = a * adjugate[0] + b * adjugate[3] + c * adjugate[6]
        # w of the inverse is 1 / w, so it has the same sign
        return Projection(tuple(v / determinant for v in adjugate), self.side)


def _solve(rows: list[list[float]]) -> list[float]:
    """Solves linear equations, with the right side as the last column."""
    size = len(rows)
    for i in range(size):
        pivot = max(range(i, size), key=lambda r: abs(rows[r][i]))
        if abs(rows[pivot][i]) < 1e-9:
            raise CalibrationError
        rows[i], rows[pivot] = rows[pivot], rows[i]
        for r in range(size):
            if r != i:
                factor = rows[r][i] / rows[i][i]
                rows[r] = [a - factor * b for a, b in zip(rows[r], rows[i])]
    return [rows[i][size] / rows[i][i] for i in range(size)]


def _normalize(points: Sequence[Point]) -> tuple[list[Point], float, float, float]:
    """Moves and scales points to around 0, which makes the result more precise."""
    x0, y0 = (sum(p[i] for p in points) / len(points) for i in (0, 1))
    size = sum(math.hypot(x - x0, y - y0) for x, y in points) / len(points)
    if size < 1e-6:
        raise CalibrationError
    return [((x - x0) / size, (y - y0) / size) for x, y in points], x0, y0, size


def _is_almost_straight(points: Sequence[Point]) -> bool:
    """If all but one of the points are on a line, there are many solutions."""
    for skipped in range(len(points)):
        rest = [p for i, p in enumerate(points) if i != skipped]
        far = max(rest, key=lambda p: math.dist(p, rest[0]))
        length = math.dist(far, rest[0])
        if length < 1e-6:
            return True
        areas = (
            abs((far[0] - rest[0][0]) * (p[1] - rest[0][1]) - (far[1] - rest[0][1]) * (p[0] - rest[0][0]))
            for p in rest
        )
        if max(areas) / length < 0.02:
            return True
    return False


def find_projection(sources: Sequence[Point], targets: Sequence[Point]) -> Projection:
    """The projection that fits best. More points than needed make up for small mistakes."""
    if len(sources) < MIN_POINTS:
        raise CalibrationError
    a, ax, ay, a_size = _normalize(sources)
    b, bx, by, b_size = _normalize(targets)
    if _is_almost_straight(a) or _is_almost_straight(b):
        raise CalibrationError
    equations = []
    for (x, y), (u, v) in zip(a, b, strict=True):
        equations.append([x, y, 1, 0, 0, 0, -u * x, -u * y, u])
        equations.append([0, 0, 0, x, y, 1, -v * x, -v * y, v])
    squares = [[sum(e[r] * e[c] for e in equations) for c in range(9)] for r in range(8)]
    h = [*_solve(squares), 1.0]

    # undo the normalization on both sides
    rows = [h[0:3], h[3:6], h[6:9]]
    rows[0] = [b_size * p + bx * q for p, q in zip(rows[0], rows[2])]
    rows[1] = [b_size * p + by * q for p, q in zip(rows[1], rows[2])]
    m = [v for p, q, r in rows for v in (p / a_size, q / a_size, r - (p * ax + q * ay) / a_size)]
    if abs(m[8]) > 1e-9:
        m = [v / m[8] for v in m]
    sides = {(m[6] * x + m[7] * y + m[8] > 0) for x, y in sources}
    if len(sides) > 1:
        # some points would be behind the camera
        raise CalibrationError
    return Projection(tuple(m), 1 if sides.pop() else -1)


@dataclass(frozen=True)
class Camera:
    """A picture of the field, with points that are known in both."""

    width: int
    height: int
    # in pixels, and on the field
    pixels: tuple[Point, ...] = ()
    places: tuple[Point, ...] = ()
    # x of the lines between columns, in pixels
    lines: tuple[float, ...] = ()
    # if it moves with the robot, and where that was
    on_robot: bool = True
    robot: Pose = Pose(0, 0, 0)

    def projection(self, origin: Origin | None = None) -> Projection:
        """From pixels to the field, or to what the program counts from the origin.

        For a camera on the robot, that is always in front of the robot.
        """
        places = self.places
        if self.on_robot:
            places = [from_field(*p, self.robot, self.robot_origin(origin)) for p in places]
        elif origin:
            places = [from_field(*p, self.robot, origin) for p in places]
        return find_projection(self.pixels, places)

    @property
    def is_sane(self) -> bool:
        """If the numbers can be from a real picture and a real field."""
        numbers = [*self.lines, *(v for p in (*self.pixels, *self.places) for v in p)]
        numbers += [self.robot.x, self.robot.y, self.robot.heading or 0]
        sizes_fit = 0 < self.width <= MAX_NUMBER and 0 < self.height <= MAX_NUMBER
        return sizes_fit and len(numbers) < 1000 and all(abs(v) <= MAX_NUMBER for v in numbers)

    @staticmethod
    def robot_origin(origin: Origin | None) -> Origin:
        return Origin.START_LEFT if origin == Origin.START_LEFT else Origin.START_RIGHT

    def to_field(self, place: Point, robot: Pose) -> Point:
        """Where a place that comes from the projection is, with the robot where it is now."""
        if not self.on_robot:
            return place
        pose = to_field(Pose(*place), robot, Origin.START_RIGHT)
        return pose.x, pose.y

    def average_error(self) -> float:
        """How far the points are from where they should be, in mm."""
        projection = self.projection()
        errors = [
            math.dist(self.to_field(projection.apply(*pixel), self.robot), place)
            for pixel, place in zip(self.pixels, self.places)
        ]
        return sum(errors) / len(errors)

    @property
    def edges(self) -> tuple[float, ...]:
        return 0, *sorted(self.lines), self.width

    def columns(self, projection: Projection, robot: Pose) -> list[list[Point]]:
        """The part of the field in each column, as polygons."""
        edges = [self._line_on_field(projection, x) for x in self.edges]
        result = []
        for left, right in zip(edges, edges[1:]):
            polygon = [*left, *reversed(right)] if left and right else []
            result.append([self.to_field(p, robot) for p in polygon])
        return result

    def _line_on_field(self, projection: Projection, x: float) -> list[Point]:
        """The nearest and the furthest place on a line from the bottom to the top of the picture."""
        near = projection.apply(x, self.height)
        if not near:
            return []

        def is_visible(y: float) -> bool:
            place = projection.apply(x, y)
            return bool(place) and math.dist(place, near) <= FAR

        low, high = 0.0, float(self.height)
        if is_visible(low):
            return [near, projection.apply(x, low)]
        # the horizon is somewhere in between
        for _ in range(30):
            middle = (low + high) / 2
            low, high = (low, middle) if is_visible(middle) else (middle, high)
        return [near, projection.apply(x, high)]


def even_lines(width: int, columns: int) -> tuple[float, ...]:
    return tuple(round(width * i / columns, 1) for i in range(1, columns))


def write_camera_code(camera: Camera, origin: Origin, unit: Unit = Unit.MM) -> str:
    """Functions for a program that gets pixels from the camera."""
    m = camera.projection(origin).m
    # the first two rows are lengths
    m = [v / unit.size if i < 6 else v for i, v in enumerate(m)]
    # what is left of rounding is 0
    numbers = [f"{0 if abs(v) < 1e-12 else v:.7g}" for v in m]
    if camera.on_robot:
        side = "left" if camera.robot_origin(origin) == Origin.START_LEFT else "right"
        help_text = f"x is forward and y is to the {side} of the robot"
    else:
        help_text = "x and y are on the field"
    lines = [
        f"{CODE_MARK}{camera.width} x {camera.height} pixels.",
        "CAMERA = (",
        *(f"    {', '.join(numbers[i : i + 3])}," for i in (0, 3, 6)),
        ")",
        "",
        "",
        "def camera_to_field(u, v):",
        f'    """Where a pixel is on the ground, in {unit.value}: {help_text}."""',
        "    a, b, c, d, e, f, g, h, i = CAMERA",
        "    w = g * u + h * v + i",
        f"    if w {'<=' if camera.projection(origin).side > 0 else '>='} 0:",
        "        # above the horizon",
        "        return None",
        "    return (a * u + b * v + c) / w, (d * u + e * v + f) / w",
    ]
    if camera.lines:
        lines += [
            "",
            "",
            f"CAMERA_LINES = ({', '.join(f'{x:g}' for x in sorted(camera.lines))},)",
            "",
            "",
            "def camera_column(u):",
            '    """The column of a pixel. The first one is 0."""',
            "    return sum(1 for x in CAMERA_LINES if u >= x)",
        ]
    return "\n".join(lines)


# the first line of what is added to programs
CODE_MARK = "# For pictures of "
CODE_NAMES = ("CAMERA", "CAMERA_LINES", "camera_to_field", "camera_column")


# files


def save_camera(path: Path, camera: Camera) -> None:
    data = {
        "size": [camera.width, camera.height],
        "points": [{"pixel": p, "field": f} for p, f in zip(camera.pixels, camera.places)],
        "lines": camera.lines,
        "onRobot": camera.on_robot,
        "robot": [camera.robot.x, camera.robot.y, camera.robot.heading],
    }
    path.write_text(json.dumps(data, indent=2) + "\n", "utf-8")


def _not_a_number(text: str) -> float:
    raise ValueError(f"{text} is not a number")


def load_camera(path: Path) -> Camera | None:
    """Raises ValueError if the file is not right."""
    try:
        # json also has NaN and Infinity, which are no places
        data = json.loads(path.read_text("utf-8"), parse_constant=_not_a_number)
    except FileNotFoundError:
        return None
    try:
        camera = Camera(
            *map(int, data["size"]),
            tuple((float(p["pixel"][0]), float(p["pixel"][1])) for p in data["points"]),
            tuple((float(p["field"][0]), float(p["field"][1])) for p in data["points"]),
            tuple(map(float, data["lines"])),
            bool(data["onRobot"]),
            Pose(*map(float, data["robot"])),
        )
        if not camera.is_sane:
            raise ValueError(path.name)
        return camera
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as e:
        raise ValueError(path.name) from e
