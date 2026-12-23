import math

import pytest

from whybricks import rules
from whybricks.telemetry import Telemetry
from whybricks.track import ROBOT, Pose, Track
from whybricks.wro import (
    FIELD_HEIGHT,
    FIELD_WIDTH,
    MATCH_TIMES,
    ClockState,
    MatchClock,
    Mission,
    Origin,
    Run,
    SheetError,
    add_run,
    ball_score,
    best_run,
    draw_balls,
    from_field,
    load_runs,
    parse_sheet,
    to_field,
)


@pytest.fixture
def track(app):
    return Track()


def place(track, name=ROBOT):
    pose = track.paths[name].poses[-1]
    return round(pose.x), round(pose.y), pose.heading


def test_printed_position(app, track):
    telemetry = Telemetry()
    telemetry.added.connect(track.add)
    telemetry.cleared.connect(track.clear)
    telemetry.write("x: 10 y: 20 heading: 90\nball x: 1 ball y: 2 speed: 5\nx: 4\nX: 30 Y: 40\n", 0)
    assert place(track) == (30, 40, 90)
    assert place(track, "ball") == (1, 2, None)
    telemetry.clear()
    assert not track.paths


def test_calculated_position(track):
    track.add(0, {"distance": 100, "heading": 0})
    track.add(1, {"distance": 100, "heading": 90})
    track.add(2, {"distance": 300, "heading": 90})
    assert place(track) == (100, 200, 90)
    # backwards
    track.add(3, {"distance": 100, "heading": 90})
    assert place(track) == (100, 0, 90)
    # the program sets the distance to 0
    track.add(3.02, {"distance": 0, "heading": 90})
    track.add(4, {"distance": 50, "heading": 90})
    assert place(track) == (100, 50, 90)
    assert track.is_calculated
    # what the program says is better
    track.add(5, {"x": 1, "y": 2, "distance": 80, "heading": 90})
    assert place(track) == (1, 2, 90) and not track.is_calculated


def test_calculated_curve(track):
    """A quarter of a circle, with few measurements."""
    for i in range(7):
        track.add(i, {"distance": 500 * math.radians(i * 15), "heading": i * 15})
    assert place(track) == (500, 500, 90)


@pytest.mark.parametrize("origin", list(Origin))
def test_positions_and_back(origin):
    start = Pose(300, 200, 37)
    pose = to_field(Pose(120, -45, 10), start, origin)
    assert from_field(pose.x, pose.y, start, origin) == pytest.approx((120, -45))
    assert pose.heading == 47


def test_directions():
    right = Pose(100, 200, 90)
    # facing down, forward is down and the right side is left on the field
    assert to_field(Pose(10, 5), right, Origin.START_RIGHT).x == pytest.approx(95)
    assert to_field(Pose(10, 5), right, Origin.START_RIGHT).y == pytest.approx(210)
    assert to_field(Pose(10, 5), right, Origin.BOTTOM_LEFT) == Pose(10, FIELD_HEIGHT - 5)


def test_balls():
    for _ in range(50):
        balls = draw_balls()
        everything = [*balls.orange, *balls.purple]
        assert len(balls.orange) == 9 and len(balls.purple) == 2 and len(set(everything)) == 11
        middle = balls.orange[-1]
        for x, y in everything:
            assert (x, y) == middle or (FIELD_WIDTH - x, FIELD_HEIGHT - y) in everything
        # one purple ball on each half
        assert (balls.purple[0][0] < FIELD_WIDTH / 2) != (balls.purple[1][0] < FIELD_WIDTH / 2)
    assert (MATCH_TIMES[0], MATCH_TIMES[-1]) == (60, 120)
    assert (ball_score(0, 2), ball_score(9, 0)) == (-4, 9)


def test_sheet():
    sheet = parse_sheet("Tower: upright: 20 x 4\n\nParrot: 10\nPenalty: -5 × 2\nNotes: black, white , blue\n")
    assert sheet.missions == (
        Mission("Tower: upright", 20, 4),
        Mission("Parrot", 10),
        Mission("Penalty", -5, 2),
    )
    assert sheet.groups == (("Notes", ("black", "white", "blue")),)
    ((name, order),) = sheet.shuffled
    assert name == "Notes" and sorted(order) == ["black", "blue", "white"]


@pytest.mark.parametrize("line", ["Tower", "Tower: many", ": 20", "20", "a, b"])
def test_bad_sheet(line):
    with pytest.raises(SheetError):
        parse_sheet(f"Parrot: 10\n{line}")


def test_runs(tmp_path):
    path = tmp_path / "runs.csv"
    assert load_runs(path) == []
    first = Run("2026-12-23 10:00", "senior", "main.py", 100, None, 90, 'fast, "good"')
    second = Run("2026-12-23 10:05", "senior", "main.py", 100, None, 80, "")
    tennis = Run("2026-12-23 10:10", "tennis", "", -2, 5, 60, "")
    add_run(path, first)
    # saved by something that leaves out the last line break
    path.write_text(path.read_text().rstrip("\n") + "\nnonsense")
    add_run(path, second)
    add_run(path, tennis)
    assert load_runs(path) == [first, second, tennis]
    assert best_run([first, second]) == second


def test_clock(app):
    now = [100.0]
    clock = MatchClock(now=lambda: now[0])
    events = []
    for name in ("started", "marked", "expired"):
        getattr(clock, name).connect(lambda name=name: events.append(name))
    clock.reset(65)
    assert clock.text == "1:05"
    clock.start()
    now[0] += 29
    clock.tick()
    assert events == ["started"] and clock.text == "0:36"
    now[0] += 2
    clock.tick()
    clock.tick()
    assert events == ["started", "marked"]
    clock.stop()
    now[0] += 100
    assert clock.elapsed == 31 and clock.state == ClockState.DONE
    clock.reset(60)
    clock.start()
    now[0] += 61
    clock.tick()
    assert events[-1] == "expired" and clock.text == "0:00" and clock.elapsed == 60


def test_rules_of_the_newest_season(tmp_path, monkeypatch):
    monkeypatch.setenv("WHYBRICKS_WRO", str(tmp_path / "wro"))
    published = {2026}

    class Response:
        def __init__(self, data):
            self.data = data

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read(self, _):
            return self.data

    def urlopen(request, timeout):
        if not any(f"WRO-{y}-" in request.full_url for y in published) or "Extra" in request.full_url:
            raise rules.urllib.error.HTTPError(request.full_url, 404, "", None, None)
        return Response(b"%PDF " + request.full_url.encode())

    class Date(rules.date):
        @classmethod
        def today(cls):
            return cls(2027, 1, 20)

    monkeypatch.setattr(rules.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(rules, "date", Date)
    assert rules.season() is None and rules.find("x") is None

    rules.download_mat("senior")
    assert rules.season() == 2026 and not rules.has_rules()
    rules.download_rules()
    assert rules.has_rules()
    assert rules.find(rules.RULES["tennis"]) and not rules.find(rules.RULES["senior-extra"])

    published.add(2027)
    rules.download_rules()
    assert rules.season() == 2027
    assert b"WRO-2027-RoboMission-Senior" in rules.find(rules.RULES["senior"]).read_bytes()
