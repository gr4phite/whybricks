"""Draws pictures for the display of the hub and makes tunes for its speaker."""

import keyword
import re
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLineEdit, QMenu, QScrollArea, QVBoxLayout, QWidget

from whybricks.creations import (
    EMPTY,
    EXAMPLE_TUNES,
    FULL,
    KEYS,
    MAX_FRAMES,
    SIZE,
    STEPS,
    Found,
    Frame,
    Note,
    Picture,
    Tune,
    built_in_icons,
    example_tune,
    free_name,
    key_name,
)
from whybricks.i18n import percent, tr
from whybricks.ui.paint import paints
from whybricks.ui.sounds import TunePlayer
from whybricks.ui.theme import ON_ORANGE, ORANGE, alpha, theme
from whybricks.ui.video import VideoReader
from whybricks.ui.widgets import Dialog, DropButton, IconButton, button, label, new_menu
from whybricks.ui.wro_dialogs import number_field

LEVELS = (0, 25, 50, 75, 100)
CELL = 48
LIGHT = "#ffd27a"
OFF = "#2b2b2b"
VIDEO_TYPES = "Videos (*.mp4 *.mov *.mkv *.webm *.avi *.m4v *.gif)"


def light_color(level: int) -> QColor:
    """Between the color of a light that is off and one that is on."""
    off, on = QColor(OFF), QColor(LIGHT)
    # faint lights look brighter than their number
    share = (level / FULL) ** 0.6
    mix = lambda a, b: round(a + (b - a) * share)  # noqa: E731
    return QColor(mix(off.red(), on.red()), mix(off.green(), on.green()), mix(off.blue(), on.blue()))


def paint_frame(painter: QPainter, area: QRectF, frame: Frame) -> None:
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#111418"))
    painter.drawRoundedRect(area, 2, 2)
    cell = area.width() / SIZE
    gap = max(0.5, cell / 12)
    for y, row in enumerate(frame):
        for x, level in enumerate(row):
            painter.setBrush(light_color(level))
            place = QRectF(area.x() + x * cell, area.y() + y * cell, cell, cell)
            painter.drawRect(place.adjusted(gap, gap, -gap, -gap))


class LightGrid(QWidget):
    """The lights of the hub. Click or drag to draw, with the right button to erase."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.frame: Frame = EMPTY
        self.level = FULL
        self._drawing: int | None = None
        # for the keyboard
        self._cursor = (0, 0)
        self.setFixedSize(SIZE * CELL, SIZE * CELL)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName(tr("picture.grid"))

    def _set(self, x: int, y: int, level: int) -> None:
        if 0 <= x < SIZE and 0 <= y < SIZE and self.frame[y][x] != level:
            rows = [list(row) for row in self.frame]
            rows[y][x] = level
            self.frame = tuple(map(tuple, rows))
            self.update()
            self.changed.emit()

    def _draw_at(self, position: QPointF) -> None:
        self._cursor = (int(position.x() // CELL), int(position.y() // CELL))
        self._set(*self._cursor, self._drawing)

    def mousePressEvent(self, event) -> None:
        x, y = int(event.position().x() // CELL), int(event.position().y() // CELL)
        if not (0 <= x < SIZE and 0 <= y < SIZE):
            return
        erase = event.button() == Qt.MouseButton.RightButton or self.frame[y][x] == self.level
        self._drawing = 0 if erase else self.level
        self._draw_at(event.position())

    def mouseMoveEvent(self, event) -> None:
        if self._drawing is not None:
            self._draw_at(event.position())

    def mouseReleaseEvent(self, event) -> None:
        self._drawing = None

    def keyPressEvent(self, event) -> None:
        x, y = (min(max(v, 0), SIZE - 1) for v in self._cursor)
        moves = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1),
        }
        if move := moves.get(event.key()):
            self._cursor = (min(max(x + move[0], 0), SIZE - 1), min(max(y + move[1], 0), SIZE - 1))
            self.update()
        elif event.key() == Qt.Key.Key_Space:
            self._set(x, y, 0 if self.frame[y][x] == self.level else self.level)
        else:
            super().keyPressEvent(event)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        paint_frame(painter, QRectF(self.rect()), self.frame)
        if self.hasFocus():
            x, y = self._cursor
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(ORANGE), 2))
            painter.drawRect(QRectF(x * CELL, y * CELL, CELL, CELL).adjusted(2, 2, -2, -2))


class Swatches(QWidget):
    """Chooses how bright the lights are."""

    def __init__(self, on_choose: Callable[[int], None]):
        super().__init__()
        self._on_choose = on_choose
        self._level = FULL
        self.setFixedSize(30 * len(LEVELS), 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(tr("picture.level"))
        self.setToolTip(tr("picture.level"))

    def _choose(self, index: int) -> None:
        self._level = LEVELS[min(max(index, 0), len(LEVELS) - 1)]
        self._on_choose(self._level)
        self.update()

    def mousePressEvent(self, event) -> None:
        self._choose(int(event.position().x() // 30))

    def keyPressEvent(self, event) -> None:
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        if step:
            self._choose(LEVELS.index(self._level) + step)
        else:
            super().keyPressEvent(event)

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        for i, level in enumerate(LEVELS):
            area = QRectF(i * 30 + 4, 4, 22, 22)
            painter.fillRect(area, light_color(level))
            if level == self._level:
                painter.setPen(QPen(QColor(theme.colors.active), 2))
                painter.drawRect(area.adjusted(-2, -2, 2, 2))


class FrameStrip(QWidget):
    """The frames of an animation. Click one to edit it."""

    chosen = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.frames: tuple[Frame, ...] = (EMPTY,)
        self.current = 0
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(tr("picture.frames"))

    def show_frames(self, frames: tuple[Frame, ...], current: int) -> None:
        self.frames, self.current = frames, current
        self.setFixedSize(48 * len(frames), 48)
        self.update()

    def mousePressEvent(self, event) -> None:
        self.chosen.emit(min(int(event.position().x() // 48), len(self.frames) - 1))

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        # a video has a lot of them, and most are not visible
        first, last = event.rect().left() // 48, event.rect().right() // 48
        for i, frame in enumerate(self.frames[first : last + 1], first):
            area = QRectF(i * 48 + 4, 4, 40, 40)
            paint_frame(painter, area, frame)
            if i == self.current:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(theme.colors.active), 2))
                painter.drawRect(area.adjusted(-2, -2, 2, 2))


class CreationDialog(Dialog):
    """Returns the name and what was made."""

    # to show or play it on the hub, without closing the dialog
    test_wanted = Signal(object)

    def __init__(
        self,
        window: QWidget,
        title: str,
        icon_name: str,
        width: int,
        settings: QSettings,
        existing: dict[str, Found],
        has_program: bool = True,
        used: frozenset[str] = frozenset(),
    ):
        super().__init__(window, title, icon_name, width)
        self._settings = settings
        self._existing = existing
        self._has_program = has_program
        # names that stand for something else in the program
        self._used = used - existing.keys()
        self._saved: Picture | Tune | None = None
        self._open = DropButton("folder-open", tr("creation.open"), self._show_menu)
        self._open.setText(tr("creation.open"))
        self.body.addWidget(self._open)

    def _add_end(self, name: str) -> None:
        self.name = QLineEdit(free_name(name, self._used | self._existing.keys()))
        self.name.setAccessibleName(tr("creation.name"))
        self.name.textChanged.connect(self._check)
        self.name.returnPressed.connect(self._finish)
        self._help = label("", "help")
        self._test = button(tr("creation.test"), lambda: self.test_wanted.emit(self.creation))
        self._accept = button(
            tr("creation.put" if self._has_program else "creation.copy"), self._finish, "primary"
        )
        row = QHBoxLayout()
        row.addWidget(label(tr("creation.name"), wrap=False))
        row.addWidget(self.name, 1)
        self.body.addLayout(row)
        self.body.addWidget(self._help)
        self.add_buttons(self._test, self._accept)
        self._check()
        self._saved = self.creation

    @property
    def creation(self) -> Picture | Tune:
        raise NotImplementedError

    def _load(self, creation: Picture | Tune) -> None:
        raise NotImplementedError

    def _examples(self) -> dict[str, Callable[[], Picture | Tune]]:
        raise NotImplementedError

    def set_can_test(self, can_test: bool) -> None:
        self._test.setEnabled(can_test)
        self._test.setToolTip(tr("creation.testHelp" if can_test else "creation.noTest"))

    @property
    def has_changes(self) -> bool:
        return self.creation != self._saved

    def open_creation(self, creation: Picture | Tune, name: str = "") -> None:
        if not self.confirm_discard():
            return
        if name:
            self.name.setText(name)
        self._load(creation)
        self._saved = self.creation

    def open_existing(self, name: str) -> None:
        self.open_creation(self._existing[name].creation, name)

    def _show_menu(self) -> None:
        self.make_menu().exec(self._open.mapToGlobal(self._open.rect().bottomLeft()))

    def make_menu(self) -> QMenu:
        menu = new_menu(self)
        for name in self._existing:
            menu.addAction(name).triggered.connect(lambda _, name=name: self.open_existing(name))
        if self._existing:
            menu.addSeparator()
        examples = menu.addMenu(tr("creation.examples"))
        for name, make in self._examples().items():
            examples.addAction(name).triggered.connect(lambda _, make=make: self.open_creation(make()))
        return menu

    def _check(self) -> None:
        name = self.name.text().strip()
        is_valid = bool(re.fullmatch(r"[A-Za-z_]\w*", name, re.ASCII)) and not keyword.iskeyword(name)
        if not is_valid:
            text = tr("creation.badName")
        elif name in self._used:
            is_valid = False
            text = tr("creation.usedName", name=name)
        elif name in self._existing:
            text = tr("creation.replaces", name=name)
        else:
            text = tr("creation.help" if self._has_program else "creation.helpCopy")
        self._help.setText(text)
        self._accept.setEnabled(is_valid)

    def _finish(self) -> None:
        if self._accept.isEnabled():
            self.accept((self.name.text().strip(), self.creation))


class PictureDialog(CreationDialog):
    def __init__(
        self,
        window: QWidget,
        settings: QSettings,
        existing: dict[str, Found],
        has_program: bool = True,
        used: frozenset[str] = frozenset(),
    ):
        super().__init__(window, tr("picture.title"), "picture", 440, settings, existing, has_program, used)
        self._frames = [EMPTY]
        self._current = 0
        self._grid = LightGrid()
        self._grid.changed.connect(self._drawn)
        self._swatches = Swatches(lambda level: setattr(self._grid, "level", level))

        tools = QVBoxLayout()
        tools.setSpacing(0)
        tools.addWidget(self._swatches)
        tools.addSpacing(8)
        for buttons in (
            (("arrow-up", "up"), ("arrow-down", "down"), ("arrow-left", "left"), ("arrow-right", "right")),
            (("redo", "rotate"), ("exchange", "mirror"), ("contrast", "invert"), ("trash", "clear")),
        ):
            row = QHBoxLayout()
            row.setSpacing(0)
            for icon_name, name in buttons:
                row.addWidget(
                    IconButton(icon_name, tr(f"picture.{name}"), lambda name=name: self._change(name))
                )
            row.addStretch()
            tools.addLayout(row)
        tools.addStretch()
        tools.addWidget(label(tr("picture.help"), "help"))
        top = QHBoxLayout()
        top.setSpacing(16)
        top.addWidget(self._grid)
        top.addLayout(tools, 1)
        self.body.addLayout(top)

        self._strip = FrameStrip()
        self._strip.chosen.connect(self._show)
        self._area = QScrollArea()
        self._area.setWidget(self._strip)
        self._area.setFixedHeight(64)
        self._area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._play_button = IconButton("play", tr("picture.play"), self._toggle_play)
        self._add_button = IconButton("duplicate", tr("picture.addFrame"), self._add_frame)
        self._remove_button = IconButton("minus", tr("picture.removeFrame"), self._remove_frame)
        self._interval = number_field(tr("picture.interval"), 250, 20, 10000, " ms")
        self._interval.setToolTip(tr("picture.interval"))
        self._interval.setFixedWidth(82)
        self._interval.valueChanged.connect(lambda ms: self._timer.setInterval(ms))
        row = QHBoxLayout()
        row.setSpacing(2)
        row.addWidget(self._area, 1)
        for widget in (self._add_button, self._remove_button, self._play_button, self._interval):
            row.addWidget(widget)
        self.body.addLayout(row)
        self._note = label("", "help")
        self._note.hide()
        self.body.addWidget(self._note)
        self._timer = QTimer(self, interval=250)
        self._timer.timeout.connect(self._show_next)
        self._reader: VideoReader | None = None
        self.finished.connect(lambda _: self._reader and self._reader.stop())
        self._add_end("PICTURE")
        self._show(0)

    @property
    def creation(self) -> Picture:
        return Picture(tuple(self._frames), self._interval.value())

    def _load(self, creation: Picture) -> None:
        self._frames = list(creation.frames)
        self._interval.setValue(creation.interval)
        self._show(0)

    def _examples(self) -> dict[str, Callable[[], Picture]]:
        return {name: lambda p=picture: p for name, picture in built_in_icons().items()}

    # videos

    def make_menu(self) -> QMenu:
        menu = super().make_menu()
        menu.addAction(tr("picture.video")).triggered.connect(self._choose_video)
        return menu

    def _choose_video(self) -> None:
        folder = self._settings.value("files/importFolder", str(Path.home()))
        path, _ = QFileDialog.getOpenFileName(self, "", folder, VIDEO_TYPES)
        if path:
            self._settings.setValue("files/importFolder", str(Path(path).parent))
            self.read_video(Path(path))

    def read_video(self, path: Path) -> None:
        if self._reader:
            self._reader.stop()
        self._reader = reader = VideoReader(path, self)
        self._note.show()
        self._note.setText(tr("picture.video.reading", percent=percent(0)))
        reader.progress.connect(
            lambda share: self._note.setText(tr("picture.video.reading", percent=percent(share)))
        )
        reader.done.connect(self._show_video)
        reader.failed.connect(lambda: self._note.setText(tr("picture.video.failed")))

    def _show_video(self, video: Picture, is_cut: bool) -> None:
        self._note.setVisible(is_cut)
        seconds = len(video.frames) * video.interval // 1000
        self._note.setText(tr("picture.video.cut", seconds=seconds))
        if not self.confirm_discard():
            self._note.hide()
            return
        self._saved = self.creation
        self.open_creation(video, free_name("VIDEO", self._used | self._existing.keys()))
        # it took a while to make, so ask before it is gone
        self._saved = None
        if len(video.frames) > 1 and not self._timer.isActive():
            self._toggle_play()

    # frames

    def _show(self, index: int) -> None:
        self._current = index
        self._grid.frame = self._frames[index]
        self._grid.update()
        self._strip.show_frames(tuple(self._frames), index)
        self._area.ensureVisible(48 * index + 24, 0, 30, 0)
        several = len(self._frames) > 1
        self._remove_button.setEnabled(several)
        self._add_button.setEnabled(len(self._frames) < MAX_FRAMES)
        self._play_button.setEnabled(several)
        self._interval.setEnabled(several)
        if not several and self._timer.isActive():
            self._toggle_play()

    def _drawn(self) -> None:
        self._frames[self._current] = self._grid.frame
        self._strip.show_frames(tuple(self._frames), self._current)

    def _add_frame(self) -> None:
        self._frames.insert(self._current + 1, self._frames[self._current])
        self._show(self._current + 1)

    def _remove_frame(self) -> None:
        del self._frames[self._current]
        self._show(max(0, self._current - 1))

    def _toggle_play(self) -> None:
        is_playing = not self._timer.isActive()
        self._timer.start() if is_playing else self._timer.stop()
        self._play_button.icon_name = "stop" if is_playing else "play"
        self._play_button.update()

    def _show_next(self) -> None:
        self._show((self._current + 1) % len(self._frames))

    def _change(self, name: str) -> None:
        rows = [list(row) for row in self._grid.frame]
        match name:
            case "up":
                rows = rows[1:] + rows[:1]
            case "down":
                rows = rows[-1:] + rows[:-1]
            case "left":
                rows = [r[1:] + r[:1] for r in rows]
            case "right":
                rows = [r[-1:] + r[:-1] for r in rows]
            case "rotate":
                rows = zip(*rows[::-1])
            case "mirror":
                rows = [r[::-1] for r in rows]
            case "invert":
                rows = [[FULL - v for v in r] for r in rows]
            case "clear":
                rows = EMPTY
        self._grid.frame = tuple(map(tuple, rows))
        self._grid.update()
        self._drawn()


class NoteGrid(QWidget):
    """High notes are at the top and time goes to the right. Click to add or remove a note."""

    changed = Signal()
    # a note to listen to
    heard = Signal(Note)

    STEP = 18
    ROW = 13
    LEFT = 44

    def __init__(self) -> None:
        super().__init__()
        self.tune = Tune()
        self.position: float | None = None
        self._drawing: Note | None = None
        self._before = self.tune
        self.setFixedSize(self.sizeHint())
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(tr("tune.grid"))

    def sizeHint(self) -> QSize:
        return QSize(self.LEFT + STEPS * self.STEP + 1, KEYS * self.ROW + 1)

    def _find(self, position: QPointF) -> tuple[int, int]:
        step = int((position.x() - self.LEFT) // self.STEP)
        key = KEYS - 1 - int(position.y() // self.ROW)
        return min(max(step, 0), STEPS - 1), min(max(key, 0), KEYS - 1)

    def set_tune(self, tune: Tune) -> None:
        self.tune = tune
        self.update()
        self.changed.emit()

    def mousePressEvent(self, event) -> None:
        step, key = self._find(event.position())
        if event.position().x() < self.LEFT:
            self.heard.emit(Note(0, 4, key))
            return
        note = self.tune.note_at(step)
        if note and note.key == key:
            self.set_tune(self.tune.remove(note))
            return
        self._before = self.tune
        self._drawing = Note(step, 1, key)
        self.set_tune(self._before.put(self._drawing))
        self.heard.emit(replace(self._drawing, start=0, length=2))

    def mouseMoveEvent(self, event) -> None:
        if self._drawing:
            step, _ = self._find(event.position())
            self._drawing = replace(self._drawing, length=max(1, step - self._drawing.start + 1))
            self.set_tune(self._before.put(self._drawing))

    def mouseReleaseEvent(self, event) -> None:
        self._drawing = None

    @paints
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        c = theme.colors
        right, bottom = self.LEFT + STEPS * self.STEP, KEYS * self.ROW
        painter.fillRect(self.rect(), QColor(c.input))
        font = self.font()
        font.setPixelSize(10)
        painter.setFont(font)
        for row in range(KEYS):
            name = key_name(KEYS - 1 - row)
            y = row * self.ROW
            if "#" in name:
                painter.fillRect(0, y, right, self.ROW, QColor(c.hover))
            if name.startswith("C") and "#" not in name:
                painter.setPen(QColor(c.divider))
                painter.drawLine(0, y + self.ROW, right, y + self.ROW)
            painter.setPen(QColor(c.muted))
            area = QRectF(0, y, self.LEFT - 6, self.ROW)
            painter.drawText(area, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, name)
        for step in range(STEPS + 1):
            # quarter notes, and stronger lines around four of them
            strength = 1.0 if step % 16 == 0 else 0.6 if step % 4 == 0 else 0.25
            painter.setPen(alpha(c.muted, strength * 0.7))
            x = self.LEFT + step * self.STEP
            painter.drawLine(x, 0, x, bottom)
        for note in self.tune.notes:
            area = QRectF(
                self.LEFT + note.start * self.STEP + 1,
                (KEYS - 1 - note.key) * self.ROW,
                note.length * self.STEP - 1,
                self.ROW,
            )
            painter.fillRect(area, QColor(ORANGE))
            painter.setPen(QColor(ON_ORANGE))
            painter.drawRect(area)
        if self.position is not None:
            x = self.LEFT + self.position * self.STEP
            painter.setPen(QPen(QColor(c.active), 2))
            painter.drawLine(QPointF(x, 0), QPointF(x, bottom))


class TuneDialog(CreationDialog):
    def __init__(
        self,
        window: QWidget,
        settings: QSettings,
        existing: dict[str, Found],
        has_program: bool = True,
        used: frozenset[str] = frozenset(),
    ):
        super().__init__(window, tr("tune.title"), "music", 760, settings, existing, has_program, used)
        self._player = TunePlayer()
        self._grid = NoteGrid()
        self._grid.heard.connect(lambda note: self._player.play(Tune((note,))))
        self._grid.changed.connect(self._update)
        self._area = QScrollArea()
        self._area.setWidget(self._grid)
        self._area.setFixedHeight(330)
        self.body.addWidget(self._area)
        self._play_button = IconButton("play", tr("tune.play"), self._toggle_play)
        self._clear_button = IconButton("trash", tr("tune.clear"), lambda: self._load(Tune()))
        self._tempo = number_field(tr("tune.tempo"), 120, 20, 600)
        self._tempo.setFixedWidth(60)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self._play_button)
        row.addWidget(self._clear_button)
        row.addWidget(label(tr("tune.tempo"), wrap=False))
        row.addWidget(self._tempo)
        row.addWidget(label(tr("tune.help"), "help"), 1)
        self.body.addLayout(row)
        self._timer = QTimer(self, interval=20)
        self._timer.timeout.connect(self._move)
        self._begin = 0.0
        self._add_end("MELODY")
        self._update()
        self.finished.connect(lambda _: self._stop())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._show_notes)

    @property
    def creation(self) -> Tune:
        return replace(self._grid.tune, tempo=self._tempo.value())

    def _load(self, creation: Tune) -> None:
        self._stop()
        self._tempo.setValue(creation.tempo)
        self._grid.set_tune(creation)
        self._show_notes()

    def _examples(self) -> dict[str, Callable[[], Tune]]:
        return {tr(f"tune.example.{name}"): lambda name=name: example_tune(name) for name in EXAMPLE_TUNES}

    def _show_notes(self) -> None:
        """Scrolls to where the notes are, or to the middle."""
        notes = self._grid.tune.notes
        key = sum(n.key for n in notes) / len(notes) if notes else KEYS / 2
        bar = self._area.verticalScrollBar()
        bar.setValue(round((KEYS - key) * NoteGrid.ROW - self._area.viewport().height() / 2))
        self._area.horizontalScrollBar().setValue(0)

    def _update(self) -> None:
        has_notes = bool(self._grid.tune.notes)
        for b in (self._play_button, self._clear_button):
            b.setEnabled(has_notes)
        self._check()

    def _check(self) -> None:
        super()._check()
        if not self._grid.tune.notes:
            self._accept.setEnabled(False)

    # playing

    def _toggle_play(self) -> None:
        if self._timer.isActive():
            self._stop()
            return
        self._player.play(self.creation)
        self._begin = time.monotonic()
        self._timer.start()
        self._play_button.icon_name = "stop"
        self._play_button.update()

    def _move(self) -> None:
        tune = self.creation
        position = (time.monotonic() - self._begin) / tune.step_time
        if position >= tune.end:
            self._stop()
            return
        self._grid.position = position
        self._grid.update()
        x = round(NoteGrid.LEFT + position * NoteGrid.STEP)
        self._area.ensureVisible(x, self._area.verticalScrollBar().value() + 10, 60, 0)

    def _stop(self) -> None:
        self._timer.stop()
        self._player.stop()
        self._grid.position = None
        self._grid.update()
        self._play_button.icon_name = "play"
        self._play_button.update()
