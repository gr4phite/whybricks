"""Finds numbers in the output of programs, to make graphs of them.

Programs only need to print names and numbers, so they also run in other
editors: print("speed:", 250, "angle:", 90)
"""

import csv
import re
from bisect import bisect_left
from pathlib import Path

from PySide6.QtCore import QObject, Signal

MAX_ROWS = 50_000
MAX_LINE = 500
MAX_VALUE = 1e12
# for programs that print a different name each time
MAX_NAMES = 50

# milliseconds, for example from StopWatch.time()
TIME = "time"
# a program that waits for a button can print this when it really starts
START = "start"

_PAIR = (
    r"([^\W\d]\w*(?: \w+)*)\s*[:=]\s*"
    r"([-+]?(?:(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|nan|inf)|True|False)"
)
PAIR = re.compile(_PAIR)
LINE = re.compile(rf"\s*{_PAIR}(?:[\s,;|]+{_PAIR})*[\s,;|]*")
ESCAPES = re.compile(r"\x1b\[[\d;?]*[@-~]")


def parse_line(line: str) -> dict[str, float]:
    """Returns the numbers in a line that has nothing but names and numbers."""
    line = ESCAPES.sub("", line)
    if len(line) > MAX_LINE or not LINE.fullmatch(line):
        return {}
    values = {}
    for name, text in PAIR.findall(line):
        value = float(text == "True") if text in ("True", "False") else float(text)
        # not a number, or too large to draw
        if abs(value) <= MAX_VALUE:
            values[name] = value
    return values


class Telemetry(QObject):
    changed = Signal()
    cleared = Signal()
    # the time and values of each line
    added = Signal(float, object)
    start_seen = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._pending = ""
        self.clear()

    def clear(self) -> None:
        self.rows: list[tuple[float, dict[str, float]]] = []
        # times in seconds and values
        self.series: dict[str, tuple[list[float], list[float]]] = {}
        self._start: float | None = None
        self._offset = 0.0
        self._has_clock = False
        self.cleared.emit()
        self.changed.emit()

    @property
    def last(self) -> float:
        return self.rows[-1][0] if self.rows else 0.0

    def write(self, text: str, now: float) -> None:
        """Takes output as it comes in, at a time in seconds."""
        *lines, self._pending = (self._pending + text).split("\n")
        self._pending = self._pending[-MAX_LINE - 1 :]
        found = False
        for line in lines:
            if values := parse_line(line):
                found |= self._add(values, now)
            elif line.strip() == START:
                self.start_seen.emit()
        if found:
            self.changed.emit()

    def _add(self, values: dict[str, float], now: float) -> bool:
        clock = values.pop(TIME, None)
        values = {n: v for n, v in values.items() if n in self.series or len(self.series) < MAX_NAMES}
        if not values:
            return False
        time = self._get_time(clock, now)
        self.rows.append((time, values))
        for name, value in values.items():
            times, numbers = self.series.setdefault(name, ([], []))
            times.append(time)
            numbers.append(value)
        if len(self.rows) > MAX_ROWS:
            self._forget_oldest()
        self.added.emit(time, values)
        return True

    def _get_time(self, clock: float | None, now: float) -> float:
        if clock is not None:
            if not self._has_clock:
                # continue from the lines that had no time
                self._has_clock = True
                self._offset = self.last - clock / 1000 if self.rows else 0.0
            # programs can reset their stopwatch
            if clock / 1000 + self._offset < self.last:
                self._offset = self.last - clock / 1000
            return clock / 1000 + self._offset
        if self._has_clock:
            return self.last
        if self._start is None:
            self._start = now
        return now - self._start

    def _forget_oldest(self) -> None:
        del self.rows[: MAX_ROWS // 10]
        first = self.rows[0][0]
        for name, (times, numbers) in list(self.series.items()):
            count = bisect_left(times, first)
            del times[:count], numbers[:count]
            if not times:
                del self.series[name]

    def save(self, path: Path) -> None:
        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow([TIME, *self.series])
            for time, values in self.rows:
                writer.writerow(
                    [f"{time:.3f}", *(f"{values[n]:g}" if n in values else "" for n in self.series)]
                )
