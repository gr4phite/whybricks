"""Plays beeps and tunes on this computer."""

import array
import logging
import math
import tempfile
import wave
from functools import cache
from pathlib import Path

from PySide6.QtCore import QUrl

from whybricks.creations import Tune

logger = logging.getLogger(__name__)

RATE = 22050
# People look at the robot during a match, not at the screen.
# Frequency and seconds of each tone. 0 is silence.
SOUNDS = {
    "start": ((880, 0.35),),
    "mark": ((660, 0.12), (0, 0.08), (660, 0.12)),
    "end": ((520, 0.18), (0, 0.08), (520, 0.18), (0, 0.08), (520, 0.6)),
}


def make_samples(tones: tuple[tuple[float, float], ...]) -> array.array:
    samples = array.array("h")
    for frequency, length in tones:
        count = int(RATE * length)
        for i in range(count):
            # without a short fade, tones click
            volume = 0.4 * min(1, i / 200, (count - i) / 200)
            samples.append(int(32767 * volume * math.sin(2 * math.pi * frequency * i / RATE)))
    return samples


def _write(path: Path, samples: array.array) -> None:
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(samples.tobytes())


@cache
def _effects() -> dict:
    from PySide6.QtMultimedia import QSoundEffect

    folder = Path(tempfile.mkdtemp(prefix="whybricks-"))
    effects = {}
    for name, tones in SOUNDS.items():
        path = folder / f"{name}.wav"
        _write(path, make_samples(tones))
        effects[name] = QSoundEffect()
        effects[name].setSource(QUrl.fromLocalFile(str(path)))
    return effects


def play(name: str) -> None:
    try:
        _effects()[name].play()
    except (ImportError, OSError) as e:
        logger.warning("no sound: %s", e)


def make_tune(tune: Tune) -> array.array:
    tones = []
    for note, following in zip(tune.notes, (*tune.notes[1:], None)):
        length = note.length * tune.step_time
        # a short pause between notes, like on the hub
        pause = min(0.03, length / 8)
        end = following.start if following else note.end
        tones += [(note.frequency, length - pause), (0, pause + (end - note.end) * tune.step_time)]
    if tune.notes:
        tones.insert(0, (0, tune.notes[0].start * tune.step_time))
    return make_samples(tuple(tones))


class TunePlayer:
    """Plays tunes on this computer."""

    def __init__(self) -> None:
        self._effect = None
        self._folder: tempfile.TemporaryDirectory | None = None
        self._count = 0

    def play(self, tune: Tune) -> None:
        from PySide6.QtMultimedia import QSoundEffect

        self.stop()
        self._folder = self._folder or tempfile.TemporaryDirectory(prefix="whybricks-")
        # files with the same name would not be loaded again
        self._count += 1
        path = Path(self._folder.name) / f"{self._count}.wav"
        _write(path, make_tune(tune))
        self._effect = QSoundEffect()
        self._effect.setSource(QUrl.fromLocalFile(str(path)))
        self._effect.play()

    def stop(self) -> None:
        if self._effect:
            self._effect.stop()
            self._effect = None
