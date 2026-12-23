import math

import pytest

from whybricks import camera as cam
from whybricks.camera import CalibrationError, Camera, even_lines, find_projection, write_camera_code
from whybricks.track import Pose
from whybricks.wro import Origin, Unit, to_field

HEIGHT, TILT, FOCAL = 150, math.radians(25), 300


def see(x: float, y: float) -> tuple[float, float]:
    """A camera on the robot that is 150 mm high and looks down a bit. Not made with the code under test."""
    depth = x * math.cos(TILT) + HEIGHT * math.sin(TILT)
    down = HEIGHT * math.cos(TILT) - x * math.sin(TILT)
    return 160 + FOCAL * y / depth, 120 + FOCAL * down / depth


ROBOT = Pose(500, 400, 30)
SEEN = [(200, -80), (200, 80), (600, 250), (600, -250), (350, 20)]


def make_camera(**changes) -> Camera:
    places = [to_field(Pose(*p), ROBOT, Origin.START_RIGHT) for p in SEEN]
    values = {
        "pixels": tuple(see(*p) for p in SEEN),
        "places": tuple((p.x, p.y) for p in places),
        "lines": even_lines(320, 4),
        "robot": ROBOT,
    } | changes
    return Camera(320, 240, **values)


def test_pixels_to_places():
    camera = make_camera()
    projection = camera.projection()
    assert camera.average_error() < 0.01
    for place in ((300, 0), (450, -100), (900, 300)):
        assert projection.apply(*see(*place)) == pytest.approx(place, abs=0.01)
        assert projection.inverse().apply(*place) == pytest.approx(see(*place), abs=0.01)
    # the horizon is where the camera looks straight ahead
    horizon = 120 - FOCAL * math.tan(TILT)
    assert projection.apply(160, horizon - 5) is None


def test_points_that_say_nothing():
    square = [(0, 0), (1, 0), (1, 1), (0, 1)]
    for bad in ([(0, 0), (1, 1), (2, 2), (0, 5)], [(0, 0)] * 4):
        with pytest.raises(CalibrationError):
            find_projection(square, bad)
        with pytest.raises(CalibrationError):
            find_projection(bad, square)
    with pytest.raises(CalibrationError):
        find_projection(square[:3], square[:3])


def test_small_mistakes_average_out():
    camera = make_camera()
    pixels = [(x + (-1) ** i, y - (-1) ** i) for i, (x, y) in enumerate(camera.pixels)]
    camera = make_camera(pixels=tuple(pixels))
    assert 0 < camera.average_error() < 25


def test_columns_follow_the_robot():
    camera = make_camera()
    projection = camera.projection()
    columns = camera.columns(projection, ROBOT)
    assert len(columns) == 4 and all(len(c) == 4 for c in columns)
    # the line in the middle of the picture is straight ahead
    near, far = columns[1][3], columns[1][2]
    heading = math.degrees(math.atan2(far[1] - near[1], far[0] - near[0]))
    assert heading == pytest.approx(ROBOT.heading, abs=0.01)
    assert math.dist(near, far) <= cam.FAR + 1

    moved = camera.columns(projection, Pose(1500, 900, 30))
    assert moved[0][0] == pytest.approx((columns[0][0][0] + 1000, columns[0][0][1] + 500))


@pytest.mark.parametrize("origin", list(Origin))
@pytest.mark.parametrize("on_robot", [True, False])
def test_code(origin, on_robot):
    camera = make_camera(on_robot=on_robot)
    names = {}
    exec(write_camera_code(camera, origin), names)
    wanted = camera.projection(origin).apply(150, 200)
    assert names["camera_to_field"](150, 200) == pytest.approx(wanted, rel=1e-4, abs=0.05)
    assert [names["camera_column"](u) for u in (0, 79, 80, 200, 319)] == [0, 0, 1, 2, 3]
    if on_robot:
        assert wanted[0] > 0
        assert names["camera_to_field"](150, -20) is None


def test_code_in_centimeters():
    names = {}
    exec(write_camera_code(make_camera(), Origin.START_RIGHT, Unit.CM), names)
    assert names["camera_to_field"](*see(300, 50)) == pytest.approx((30, 5), abs=0.01)
    assert "in cm" in names["camera_to_field"].__doc__


def test_files(tmp_path):
    path = tmp_path / "camera.json"
    assert cam.load_camera(path) is None
    cam.save_camera(path, make_camera())
    assert cam.load_camera(path) == make_camera()
    path.write_text('{"size": [1]}')
    with pytest.raises(ValueError):
        cam.load_camera(path)
