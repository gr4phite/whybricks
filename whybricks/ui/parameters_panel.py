"""Changes numbers of a program, also while it runs."""

import math
from html import escape

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from whybricks.i18n import tr
from whybricks.python.modules import find_modules
from whybricks.python.parameters import (
    Key,
    Parameter,
    Prepared,
    Value,
    can_be_live,
    find_parameters,
    is_readable,
    prepare,
    read_value,
    write_value,
)
from whybricks.ui.widgets import (
    GUIDE_LINK,
    Divider,
    IconButton,
    Switch,
    button,
    clear_layout,
    guide_link,
    label,
    scrollable,
)

# the hub can't read faster than the program waits
SEND_INTERVAL = 100


class ValueField(QLineEdit):
    """Takes a number. The arrow keys and the mouse wheel change the last digit."""

    changed = Signal(object)

    def __init__(self, name: str, value: Value):
        super().__init__()
        self.value = value
        self.setAccessibleName(name)
        self.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.setFixedWidth(72)
        self.setToolTip(tr("parameters.fieldHelp"))
        self.show_value(value)
        self.editingFinished.connect(self.commit)

    def show_value(self, value: Value) -> None:
        self.value = value
        self.setText(write_value(value))

    def commit(self) -> None:
        value = read_value(self.text())
        if value is None or isinstance(value, bool):
            self.show_value(self.value)
        elif value != self.value:
            # a number with decimals stays one
            self._set(float(value) if isinstance(self.value, float) else value)

    def _set(self, value: Value) -> None:
        self.show_value(value)
        self.changed.emit(value)

    def step(self, count: int) -> None:
        self.commit()
        if isinstance(self.value, int):
            self._set(self.value + count)
            return
        digits = len(write_value(self.value).partition("e")[0].partition(".")[2])
        self._set(round(self.value + count * 10**-digits, max(digits, 1)))

    def keyPressEvent(self, event) -> None:
        direction = {Qt.Key.Key_Up: 1, Qt.Key.Key_Down: -1}.get(event.key())
        if direction:
            self.step(direction * (10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1))
        elif event.key() == Qt.Key.Key_Escape:
            self.show_value(self.value)
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        # otherwise it would change while scrolling through the list
        if self.hasFocus():
            self.step(int(math.copysign(1, event.angleDelta().y())))
        else:
            event.ignore()


class Row(QWidget):
    def __init__(self, panel: "ParametersPanel", parameter: Parameter):
        super().__init__()
        self.parameter = parameter
        self._panel = panel
        self._name = label("", wrap=False, rich=True)
        self._name.setToolTip(parameter.name)
        self._name.setMinimumWidth(20)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self._name, 1)
        self.field: ValueField | None = None
        self.switch: Switch | None = None
        value = panel.value_of(parameter)
        if isinstance(parameter.value, bool):
            self.switch = Switch("")
            self.switch.setAccessibleName(parameter.name)
            self.switch.setChecked(value)
            self.switch.toggled.connect(self._changed)
            row.addWidget(self.switch)
        else:
            self.field = ValueField(parameter.name, value)
            self.field.changed.connect(self._changed)
            less = IconButton("minus", tr("counter.minus", name=parameter.name), lambda: self.field.step(-1))
            more = IconButton("plus", tr("counter.plus", name=parameter.name), lambda: self.field.step(1))
            for b in (less, more):
                b.setFixedWidth(24)
                b.setAutoRepeat(True)
            for widget in (less, self.field, more):
                row.addWidget(widget)
        self.update_name()

    def _changed(self, value: Value) -> None:
        self._panel.change(self.parameter, value)
        self.update_name()

    def update_name(self) -> None:
        name = self.parameter.name
        if len(name) > 13:
            name = name[:12] + "…"
        name = escape(name)
        is_changed = self.parameter.key in self._panel.values
        self._name.setText(f"<b>{name}</b> *" if is_changed else name)
        if is_changed:
            value = write_value(self.parameter.value)
            self._name.setToolTip(tr("parameters.changed", name=self.parameter.name, value=value))
        else:
            self._name.setToolTip(self.parameter.name)

    def show_value(self, value: Value) -> None:
        if self.switch:
            self.switch.blockSignals(True)
            self.switch.setChecked(value)
            self.switch.blockSignals(False)
            self.switch.update()
        else:
            self.field.show_value(value)
        self.update_name()


class ParametersPanel(QWidget):
    # text for the program
    send_wanted = Signal(str)
    save_wanted = Signal()
    values_changed = Signal()
    # a section of it
    guide_wanted = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        # what is different from the files
        self.values: dict[Key, Value] = {}
        self.rows: list[Row] = []
        self._parameters: list[Parameter] = []
        self._files: dict[str, str] = {}
        self.program: str | None = None
        self._running: Prepared | None = None
        self._unsent: dict[Key, Value] = {}
        self._can_be_live = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 10, 10)
        layout.setSpacing(6)
        self._title = label("", "heading", wrap=False)
        layout.addWidget(self._title)
        layout.addWidget(Divider())
        content = QWidget()
        self._list = QVBoxLayout(content)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(4)
        layout.addWidget(scrollable(content), 1)
        self._help = label("", "help", rich=True)
        self._help.linkActivated.connect(lambda link: self.guide_wanted.emit(link.removeprefix(GUIDE_LINK)))
        layout.addWidget(self._help)
        self._undo = button(tr("parameters.undo"), self.undo)
        self._save = button(tr("parameters.save"), self.save_wanted.emit, "primary")
        buttons = QHBoxLayout()
        buttons.addWidget(self._undo)
        buttons.addWidget(self._save, 1)
        layout.addLayout(buttons)

        self._timer = QTimer(self, singleShot=True, interval=SEND_INTERVAL)
        self._timer.timeout.connect(self._send)
        self._update()

    def show_program(self, files: dict[str, str], program: str | None) -> None:
        """Lists what is in the files now."""
        if (files, program) == (self._files, self.program):
            return
        if program == self.program and not is_readable(files, program):
            # somebody is typing, so wait until it makes sense again
            return
        self._files, self.program = files, program
        old = [(p.key, p.value) for p in self._parameters]
        self._parameters = find_parameters(files, program) if program else []
        self._can_be_live = bool(program) and can_be_live(files, program)
        now = {p.key: p.value for p in self._parameters}
        # values can also be from a program that is not shown now
        shown = (
            {file for file, _ in find_modules(program, files.get(program, ""), files.get).values()}
            if program
            else set()
        )
        self.values = {k: v for k, v in self.values.items() if k[0] not in shown or k in now and v != now[k]}
        if [(p.key, p.value) for p in self._parameters] != old:
            self._make_rows()
        self._update()

    def set_values(self, values: dict[Key, Value]) -> None:
        """Call this when another project was opened."""
        self.values = values
        self._files, self.program, self._parameters = {}, None, []
        self._make_rows()
        self._update()

    def _make_rows(self) -> None:
        clear_layout(self._list)
        self.rows = []
        file = self.program
        for parameter in self._parameters:
            if parameter.file != file:
                file = parameter.file
                self._list.addSpacing(6)
                self._list.addWidget(label(file, "muted", wrap=False))
            row = Row(self, parameter)
            self.rows.append(row)
            self._list.addWidget(row)
        self._list.addStretch()

    @property
    def changed(self) -> list[Parameter]:
        """What differs from the files of this program."""
        return [p for p in self._parameters if p.key in self.values]

    def commit(self) -> None:
        """Takes what was typed, also without the enter key."""
        for row in self.rows:
            if row.field:
                row.field.commit()

    def value_of(self, parameter: Parameter) -> Value:
        return self.values.get(parameter.key, parameter.value)

    def change(self, parameter: Parameter, value: Value) -> None:
        if value == parameter.value:
            self.values.pop(parameter.key, None)
        else:
            self.values[parameter.key] = value
        if self.is_live:
            self._unsent[parameter.key] = value
            if not self._timer.isActive():
                self._timer.start()
        self._update()
        self.values_changed.emit()

    def undo(self) -> None:
        for row in self.rows:
            if row.parameter.key in self.values:
                self.change(row.parameter, row.parameter.value)
                row.show_value(row.parameter.value)

    # running

    @property
    def is_live(self) -> bool:
        return bool(self._running and self._running.is_live)

    def prepare(self, files: dict[str, str], program: str, can_listen: bool) -> dict[str, str]:
        """Returns the files for the hub, with the values from here."""
        self.commit()
        self.show_program(files, program)
        if not can_listen:
            self._running = None
            return files | prepare(files, program, self.values, live=False).files
        self._running = prepare(files, program, self.values)
        self._update()
        return self._running.files

    def program_ended(self) -> None:
        self._running = None
        self._unsent.clear()
        self._update()

    def _send(self) -> None:
        if self.is_live and self._unsent:
            text = "".join(self._running.message(k, v) for k, v in self._unsent.items())
            self._unsent.clear()
            if text:
                self.send_wanted.emit(text)

    def _update(self) -> None:
        self._title.setText(self.program or tr("parameters.title"))
        for b in (self._undo, self._save):
            b.setVisible(bool(self._parameters))
            b.setEnabled(bool(self.changed))
        if not self._parameters:
            text = f"{tr('parameters.empty')}<br><br><code>#@param SPEED, KP</code><br><br>{guide_link('change-numbers-while-the-robot-drives')}"
        elif self.is_live:
            text = tr("parameters.live")
        elif self._can_be_live:
            text = tr("parameters.ready")
        else:
            text = tr("parameters.notLive")
        self._help.setText(text)
