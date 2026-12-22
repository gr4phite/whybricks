import csv
import math

import pytest

from whybricks import telemetry
from whybricks.telemetry import Telemetry, parse_line
from whybricks.ui.graph import ticks


@pytest.mark.parametrize(
    "line, expected",
    [
        ("speed: 250 angle: -90.5\r", {"speed": 250, "angle": -90.5}),
        ("speed=1, left angle = 2e3; ok: True", {"speed": 1, "left angle": 2000, "ok": 1}),
        ("a: nan b: 3", {"b": 3}),
        ("\x1b[31mspeed: 1\x1b[0m", {"speed": 1}),
        ("hello", {}),
        ("42", {}),
        ("speed: fast", {}),
        ("speed: 12 deg", {}),
        ('  File "main.py", line 3, in <module>', {}),
        ("OSError: [Errno 19] ENODEV", {}),
        (">>> print('a: 1')", {}),
        ("12:30", {}),
        ("a " * 240, {}),
    ],
)
def test_parse_line(line, expected):
    assert parse_line(line) == expected


def test_output_in_pieces(app):
    t = Telemetry()
    t.write("speed: 1", 100)
    assert not t.rows
    t.write("0\r\nspeed: 20\r\nangle: 5\r\nspe", 101)
    t.write("ed: 30\r\n", 103)
    assert t.series == {"speed": ([0, 0, 2], [10, 20, 30]), "angle": ([0], [5])}


def test_time_of_the_program(app):
    t = Telemetry()
    for line in ("time: 1000 x: 1", "time: 1500 x: 2", "time: 0 x: 3", "time: 250 x: 4", "x: 5"):
        t.write(line + "\n", 50)
    # it goes on after the stopwatch was reset
    assert t.series == {"x": ([1, 1.5, 1.5, 1.75, 1.75], [1, 2, 3, 4, 5])}


def test_old_numbers_are_dropped(app, monkeypatch):
    monkeypatch.setattr(telemetry, "MAX_ROWS", 100)
    t = Telemetry()
    t.write("once: 1\n", 0)
    for i in range(500):
        t.write(f"x: {i}\n", i + 1)
    assert len(t.rows) <= 100 and list(t.series) == ["x"]
    assert len(t.series["x"][0]) == len(t.rows)
    assert t.series["x"][1][-1] == 499


def test_save(app, tmp_path):
    t = Telemetry()
    t.write("a: 1 b: 2.5\nb: 3\n", 0)
    t.save(tmp_path / "x.csv")
    with (tmp_path / "x.csv").open(newline="") as file:
        assert list(csv.reader(file)) == [["time", "a", "b"], ["0.000", "1", "2.5"], ["0.000", "", "3"]]


def test_ticks():
    assert [text for _, text in ticks(-1, 1.1, 5)] == ["-1.0", "-0.5", "0.0", "0.5", "1.0"]
    assert [text for _, text in ticks(0, 1000, 4)] == ["0", "500", "1000"]
    assert all(math.isfinite(v) for v, _ in ticks(1e-7, 2e-7, 5))
