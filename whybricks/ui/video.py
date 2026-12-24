"""Turns videos into pictures for the display of the hub."""

from pathlib import Path

from PySide6.QtCore import QObject, QRect, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage

from whybricks.creations import FULL, MAX_FRAMES, SIZE, Frame, Picture

# in ms. The display is too small for more frames to matter.
INTERVAL = 100
# faster than normal, but slow enough that computers can keep up
RATE = 4
# in ms without anything new
PATIENCE = 10_000
# with less difference than this, of 255, there is nothing to see but noise
SMALLEST_RANGE = 8

Grays = list[int]


def shrink(image: QImage) -> Grays:
    """The brightness of each light, from the square in the middle."""
    side = min(image.width(), image.height())
    area = QRect(0, 0, side, side)
    area.moveCenter(image.rect().center())
    small = image.copy(area).scaled(
        QSize(SIZE, SIZE), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
    small = small.convertToFormat(QImage.Format.Format_Grayscale8)
    return [small.pixelColor(x, y).red() for y in range(SIZE) for x in range(SIZE)]


def make_frames(pictures: list[Grays]) -> tuple[Frame, ...]:
    """Uses the whole range of the lights, because details that small have little contrast.

    The hub corrects the brightness for eyes by itself, like a screen does.
    """
    low = min(map(min, pictures), default=0)
    high = max(map(max, pictures), default=0)
    if high - low < SMALLEST_RANGE:
        low, high = 0, 255

    def level(gray: int) -> int:
        return round((gray - low) / (high - low) * FULL)

    return tuple(
        tuple(tuple(map(level, grays[i : i + SIZE])) for i in range(0, SIZE * SIZE, SIZE))
        for grays in pictures
    )


class VideoReader(QObject):
    """Plays a video without showing it, up to what fits in one animation."""

    progress = Signal(float)
    # the animation, and if the video goes on after it
    done = Signal(Picture, bool)
    failed = Signal()

    def __init__(self, path: Path, parent: QObject | None = None):
        super().__init__(parent)
        # takes a moment to load
        from PySide6.QtMultimedia import QMediaPlayer, QVideoSink

        self._pictures: list[Grays] = []
        self._sink = QVideoSink(self)
        self._sink.videoFrameChanged.connect(self._add)
        self._player = QMediaPlayer(self)
        self._player.setVideoSink(self._sink)
        self._player.errorOccurred.connect(self._finish)
        self._player.mediaStatusChanged.connect(self._status_changed)
        self._ended = QMediaPlayer.MediaStatus.EndOfMedia
        self._is_finished = False
        self._watchdog = QTimer(self, singleShot=True, interval=PATIENCE)
        self._watchdog.timeout.connect(self._finish)
        self._watchdog.start()
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._player.setPlaybackRate(RATE)
        self._player.play()

    def _status_changed(self, status: object) -> None:
        if status == self._ended:
            self._finish()

    def _add(self, frame) -> None:
        if self._is_finished or not frame.isValid():
            return
        # in microseconds, or -1 if the file does not say it
        time = frame.startTime() / 1000 if frame.startTime() >= 0 else self._player.position()
        count = int(time // INTERVAL) + 1 - len(self._pictures)
        if count <= 0:
            return
        image = frame.toImage()
        if image.isNull():
            return
        self._watchdog.start()
        # the same picture again for the time that nothing changed
        self._pictures += [self._pictures[-1]] * (count - 1) if self._pictures else []
        self._pictures.append(shrink(image))
        length = min(self._player.duration() or MAX_FRAMES * INTERVAL, MAX_FRAMES * INTERVAL)
        self.progress.emit(min(1, len(self._pictures) * INTERVAL / length))
        if len(self._pictures) >= MAX_FRAMES:
            self._finish()

    def _finish(self, *_: object) -> None:
        if self._is_finished:
            return
        self._is_finished = True
        is_cut = self._player.duration() > (MAX_FRAMES + 1) * INTERVAL
        self.stop()
        if self._pictures:
            self.done.emit(Picture(make_frames(self._pictures[:MAX_FRAMES]), INTERVAL), is_cut)
        else:
            self.failed.emit()

    def stop(self) -> None:
        self._is_finished = True
        self._watchdog.stop()
        # not while the player is in the middle of telling something
        QTimer.singleShot(0, self._player, self._player.stop)
