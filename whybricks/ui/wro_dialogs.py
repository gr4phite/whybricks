"""Dialogs for scores, missions and the robot of a WRO team."""

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from whybricks.i18n import tr
from whybricks.robot import LARGEST, SMALLEST, Robot
from whybricks.track import Pose
from whybricks.ui.paint import paints
from whybricks.ui.theme import ON_ORANGE, ORANGE, theme
from whybricks.ui.widgets import Dialog, IconButton, Switch, button, label, scrollable
from whybricks.wro import (
    FIELD_HEIGHT,
    FIELD_WIDTH,
    ORANGE_BALLS,
    PURPLE_BALLS,
    Game,
    Mission,
    Run,
    Sheet,
    SheetError,
    ball_score,
    best_run,
    parse_sheet,
    turn_to,
)


def number_field(name: str, value: float, low: int, high: int, unit: str = "") -> QSpinBox:
    result = QSpinBox()
    result.setAccessibleName(name)
    result.setRange(low, high)
    result.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
    result.setSuffix(unit)
    result.setValue(round(value))
    return result


class Counter(QWidget):
    """A number with buttons, which is quick to use between two runs."""

    changed = Signal()

    def __init__(self, name: str, high: int, value: int = 0):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.field = number_field(name, value, 0, high)
        self.field.setFixedWidth(52)
        self.field.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.field.valueChanged.connect(self._update)
        self._minus = IconButton("minus", tr("counter.minus", name=name), self.field.stepDown)
        self._plus = IconButton("plus", tr("counter.plus", name=name), self.field.stepUp)
        for widget in (self._minus, self.field, self._plus):
            row.addWidget(widget)
        self._update()

    @property
    def value(self) -> int:
        return self.field.value()

    def _update(self) -> None:
        self._minus.setEnabled(self.value > 0)
        self._plus.setEnabled(self.value < self.field.maximum())
        self.changed.emit()


class RobotView(QWidget):
    """The robot from above, with the space that it needs to turn."""

    def __init__(self, robot: Robot):
        super().__init__()
        self.robot = robot
        self.setFixedSize(210, 210)

    def show_robot(self, robot: Robot) -> None:
        self.robot = robot
        self.update()

    @paints
    def paintEvent(self, event) -> None:
        robot, c = self.robot, theme.colors
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(c.input))
        painter.translate(self.width() / 2, self.height() / 2)
        scale = (self.width() / 2 - 8) / max(1, robot.reach)
        painter.scale(scale, scale)
        painter.setPen(QPen(QColor(c.muted), 1.5 / scale, Qt.PenStyle.DashLine))
        painter.drawEllipse(QPointF(0, 0), robot.reach, robot.reach)
        painter.setPen(QPen(QColor(ON_ORANGE), 2 / scale))
        painter.setBrush(QColor(ORANGE))
        painter.drawRect(QRectF(-robot.left, -robot.front, robot.width, robot.length))
        # the wheels, as far apart as there is space for on both sides
        side = min(robot.left, robot.width - robot.left)
        painter.setBrush(QColor(ON_ORANGE))
        painter.setPen(Qt.PenStyle.NoPen)
        for x in (-side, side):
            painter.drawRect(QRectF(x - side * 0.09, -28, side * 0.18, 56))
        painter.setPen(QPen(QColor(ON_ORANGE), 2 / scale))
        painter.drawLine(QPointF(-side, 0), QPointF(side, 0))
        painter.drawEllipse(QPointF(0, 0), 4 / scale, 4 / scale)
        # points to the front
        top, size = -robot.front + 8 / scale, 7 / scale
        middle = robot.width / 2 - robot.left
        painter.setPen(Qt.PenStyle.NoPen)
        corners = ((middle, top), (middle + size, top + size), (middle - size, top + size))
        painter.drawPolygon(QPolygonF([QPointF(*p) for p in corners]))


class RobotDialog(Dialog):
    """Returns the robot, where it starts and what its program calls that direction."""

    REMOVE = "remove"

    def __init__(self, window: QWidget, robot: Robot, start: Pose, heading: float, can_remove: bool = False):
        super().__init__(window, tr("robot.title"), "build", 640)
        self._robot = robot
        self.name = QLineEdit(robot.name)
        self.name.setMaxLength(40)
        self.name.setAccessibleName(tr("robot.name"))
        self.view = RobotView(robot)
        self._space = label("", "muted")
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(0, 1)
        grid.addWidget(label(tr("robot.name"), wrap=False), 0, 0)
        grid.addWidget(self.name, 0, 1)
        self._fields: list[QSpinBox] = []
        row = 1
        for title, fields in (
            (
                "robot.size",
                (
                    ("length", robot.length, SMALLEST, LARGEST, " mm"),
                    ("width", robot.width, SMALLEST, LARGEST, " mm"),
                    ("front", robot.front, 0, LARGEST, " mm"),
                    ("side", robot.left, 0, LARGEST, " mm"),
                ),
            ),
            (
                "robot.start",
                (
                    ("left", start.x, 0, FIELD_WIDTH, " mm"),
                    ("bottom", FIELD_HEIGHT - start.y, 0, FIELD_HEIGHT, " mm"),
                    ("heading", turn_to(start.heading), -180, 180, "°"),
                    ("programHeading", turn_to(heading), -180, 180, "°"),
                ),
            ),
        ):
            grid.setRowMinimumHeight(row, 34)
            grid.addWidget(label(tr(title), "section", wrap=False), row, 0, Qt.AlignmentFlag.AlignBottom)
            for key, value, low, high, unit in fields:
                row += 1
                name = tr(f"robot.{key}")
                field = number_field(name, value, low, high, unit)
                field.setFixedWidth(110)
                self._fields.append(field)
                grid.addWidget(label(name, wrap=False), row, 0)
                grid.addWidget(field, row, 1, Qt.AlignmentFlag.AlignRight)
            row += 1
        self.name.setFixedWidth(170)
        self._fields[-1].setToolTip(tr("robot.programHelp"))
        side = QVBoxLayout()
        side.setSpacing(10)
        side.addWidget(self.view)
        side.addWidget(self._space)
        side.addStretch()
        columns = QHBoxLayout()
        columns.setSpacing(24)
        columns.addLayout(side)
        columns.addLayout(grid, 1)
        self.body.addLayout(columns)
        buttons = [button(tr("robot.save"), self._finish, "primary")]
        if can_remove:
            buttons.insert(0, button(tr("robot.remove"), lambda: self.accept(self.REMOVE)))
        self.add_buttons(*buttons)
        length, width, front, left = self._fields[:4]
        for edge, size in ((front, length), (left, width)):
            size.valueChanged.connect(lambda _, edge=edge, size=size: self._resize(edge, size))
            edge.valueChanged.connect(self._update)
            edge.setMaximum(size.value())
        self._update()

    def _resize(self, edge: QSpinBox, size: QSpinBox) -> None:
        """What was in the middle stays there."""
        was_middle = abs(edge.value() - edge.maximum() / 2) <= 1
        edge.setMaximum(size.value())
        if was_middle:
            edge.setValue(size.value() // 2)
        self._update()

    @property
    def robot(self) -> Robot:
        length, width, front, left = (f.value() for f in self._fields[:4])
        name = self.name.text().strip() or self._robot.name
        return Robot(name, length, width, front, left, self._robot.id)

    def _update(self) -> None:
        robot = self.robot
        self.view.show_robot(robot)
        self._space.setText(tr("robot.space", size=round(2 * robot.reach)))

    def _finish(self) -> None:
        left, bottom, heading, program_heading = (f.value() for f in self._fields[4:])
        self.accept((self.robot, Pose(left, FIELD_HEIGHT - bottom, heading), program_heading))


class SheetDialog(Dialog):
    """Edits the missions as text. Returns the new text."""

    def __init__(self, window: QWidget, text: str):
        super().__init__(window, tr("sheet.title"), "edit", 600)
        self.body.addWidget(label(tr("sheet.help")))
        self.input = QPlainTextEdit(text)
        self.input.setProperty("role", "input")
        self.input.setAccessibleName(tr("sheet.title"))
        self.input.setPlaceholderText(tr("sheet.example"))
        self.input.setTabChangesFocus(True)
        self.input.setFixedHeight(240)
        self.input.textChanged.connect(self._check)
        self.body.addWidget(self.input)
        self._message = label("", "help")
        self.body.addWidget(self._message)
        self._accept = button(tr("robot.save"), lambda: self.accept(self.input.toPlainText()), "primary")
        self.add_buttons(self._accept)
        self._text = text
        self._check()

    @property
    def has_changes(self) -> bool:
        return self.input.toPlainText() != self._text

    def _check(self) -> None:
        try:
            sheet = parse_sheet(self.input.toPlainText())
        except SheetError as e:
            self._message.setText(tr("sheet.badLine", line=e.line.replace("<", "&lt;")))
            self._accept.setEnabled(False)
            return
        text = tr("sheet.total", missions=len(sheet.missions))
        if sheet.groups:
            text += " " + tr("sheet.groups", names=", ".join(name for name, _ in sheet.groups))
        self._message.setText(text)
        self._accept.setEnabled(True)


class ScoreDialog(Dialog):
    """Returns the score, the score of the other team, the seconds and a note."""

    def __init__(self, window: QWidget, seconds: int, longest: int, width: int):
        super().__init__(window, tr("score.title"), "tick-circle", width)
        self._result = label("", "title")
        self._seconds = number_field(tr("score.seconds"), seconds, 0, longest, " s")
        self._seconds.setFixedWidth(82)
        self._note = QLineEdit()
        self._note.setAccessibleName(tr("score.note"))
        self._note.setPlaceholderText(tr("score.note"))

    def _add_end(self) -> None:
        row = QHBoxLayout()
        row.addWidget(label(tr("score.seconds"), wrap=False))
        row.addWidget(self._seconds)
        row.addWidget(self._note, 1)
        self.body.addLayout(row)
        self.body.addWidget(self._result)
        self.add_buttons(button(tr("score.save"), self._finish, "primary"))
        self._update()

    def _update(self) -> None:
        raise NotImplementedError

    def _finish(self) -> None:
        score, against = self._get_score()
        self.accept((score, against, self._seconds.value(), self._note.text().strip()))

    def _get_score(self) -> tuple[int, int | None]:
        raise NotImplementedError


class TennisScoreDialog(ScoreDialog):
    def __init__(self, window: QWidget, seconds: int):
        super().__init__(window, seconds, 120, 440)
        self.body.addWidget(label(tr("score.tennis.help"), "muted"))
        self.orange = Counter(tr("score.orange"), ORANGE_BALLS, 4)
        self.purple = Counter(tr("score.purple"), PURPLE_BALLS, 1)
        self.middle = Switch(tr("score.middle"))
        self.middle.setChecked(True)
        grid = QGridLayout()
        for i, (key, counter) in enumerate((("orange", self.orange), ("purple", self.purple))):
            grid.addWidget(label(tr(f"score.{key}"), wrap=False), i, 0)
            grid.addWidget(counter, i, 1)
            counter.changed.connect(self._update)
        grid.setColumnStretch(0, 1)
        self.body.addLayout(grid)
        self.body.addWidget(self.middle)
        self.middle.toggled.connect(self._update)
        self._add_end()

    def _get_score(self) -> tuple[int, int]:
        counted = ORANGE_BALLS - self.middle.isChecked()
        ours = ball_score(self.orange.value, self.purple.value)
        return ours, ball_score(counted - self.orange.value, PURPLE_BALLS - self.purple.value)

    def _update(self) -> None:
        self.orange.field.setMaximum(ORANGE_BALLS - self.middle.isChecked())
        ours, theirs = self._get_score()
        result = "won" if ours < theirs else "lost" if ours > theirs else "tied"
        self._result.setText(
            tr("score.tennis.result", ours=ours, theirs=theirs, result=tr(f"score.{result}"))
        )


class MissionScoreDialog(ScoreDialog):
    def __init__(self, window: QWidget, sheet: Sheet, seconds: int):
        super().__init__(window, seconds, 120, 560)
        self._counters: list[tuple[Mission, Counter]] = []
        content = QWidget()
        grid = QGridLayout(content)
        grid.setContentsMargins(0, 0, 8, 0)
        for i, mission in enumerate(sheet.missions):
            grid.addWidget(label(mission.name), i, 0)
            grid.addWidget(label(tr("score.each", points=mission.points), "muted", wrap=False), i, 1)
            counter = Counter(mission.name, mission.most)
            counter.changed.connect(self._update)
            grid.addWidget(counter, i, 2)
            self._counters.append((mission, counter))
        grid.setColumnStretch(0, 1)
        area = scrollable(content)
        area.setFixedHeight(min(380, content.sizeHint().height() + 4))
        self.body.addWidget(area)
        self._add_end()

    def _get_score(self) -> tuple[int, None]:
        return sum(m.points * c.value for m, c in self._counters), None

    def _update(self) -> None:
        self._result.setText(tr("score.points", points=self._get_score()[0]))


class RunsDialog(Dialog):
    """Earlier results, with the newest first."""

    delete_wanted = Signal(Run)

    def __init__(self, window: QWidget, game: Game, runs: list[Run]):
        super().__init__(window, tr("runs.title"), "document", 680)
        if not runs:
            self.body.addWidget(label(tr("runs.empty")))
            return
        if game.is_mission:
            best = best_run(runs)
            average = sum(r.score for r in runs) / len(runs)
            text = tr("runs.best", points=best.score, seconds=best.seconds, average=f"{average:.0f}")
        else:
            won = sum(r.against is not None and r.score < r.against for r in runs)
            lost = sum(r.against is not None and r.score > r.against for r in runs)
            text = tr("runs.matches", won=won, lost=lost, tied=len(runs) - won - lost)
        self.body.addWidget(label(text, "title"))
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setAccessibleName(tr("runs.title"))
        self.table.setFixedHeight(280)
        self.table.setHeaderLabels([tr(f"runs.{k}") for k in ("date", "program", "score", "seconds", "note")])
        self._runs = runs[::-1]
        for run in self._runs:
            score = str(run.score) if run.against is None else f"{run.score} : {run.against}"
            row = [run.date, run.program, score, f"{run.seconds} s", run.note]
            QTreeWidgetItem(self.table, row)
        header = self.table.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionsMovable(False)
        self.body.addWidget(self.table)
        self.body.addWidget(label(tr("runs.help"), "help"))
        self._delete = button(tr("runs.delete"), self._delete_run)
        self._delete.setEnabled(False)
        self.table.itemSelectionChanged.connect(
            lambda: self._delete.setEnabled(bool(self.table.selectedItems()))
        )
        self.add_buttons(self._delete)

    def _delete_run(self) -> None:
        if items := self.table.selectedItems():
            self.delete_wanted.emit(self._runs[self.table.indexOfTopLevelItem(items[0])])
            self.accept()


class ChecklistDialog(Dialog):
    """What judges look at before a round."""

    def __init__(self, window: QWidget, game: Game):
        super().__init__(window, tr("checklist.title"), "clipboard", 560)
        kind = "mission" if game.is_mission else "tennis"
        column = QVBoxLayout()
        column.setSpacing(10)
        for line in tr(f"checklist.{kind}").split("\n"):
            row = QHBoxLayout()
            text = label(line)
            box = QCheckBox()
            box.setAccessibleName(line)
            text.mousePressEvent = lambda _, box=box: box.toggle()
            row.addWidget(box, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(text, 1)
            column.addLayout(row)
        self.body.addLayout(column)
        self.body.addSpacing(4)
        self.body.addWidget(label(tr("checklist.help"), "help"))
