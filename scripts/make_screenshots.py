"""Makes the pictures for the README, without a screen: uv run scripts/make_screenshots.py"""

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from whybricks.files import FileStorage
from whybricks.hub.runner import AsyncRunner
from whybricks.robot import Robot
from whybricks.ui.main_window import MainWindow
from whybricks.ui.theme import theme
from whybricks.wro import Game

ASSETS = Path(__file__).parents[1] / "assets"
LEFT, RIGHT = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton
CODE = """\
#!/usr/bin/env pybricks-micropython
from pybricks.hubs import PrimeHub
from pybricks.pupdevices import Motor
from pybricks.parameters import Port
from pybricks.robotics import DriveBase
from pybricks.tools import wait

#@param SPEED, KP
SPEED = 300
KP = 2.5

hub = PrimeHub()
robot = DriveBase(Motor(Port.A), Motor(Port.B), 56, 112)
robot.settings(SPEED, 600, 180, 720)


# my own functions
def drive_to(x, y):
    pass


def push_balls():
    pass
"""


def wait(seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)


QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
app = QApplication([])
app.setStyle("Fusion")
font = app.font()
font.setPixelSize(14)
app.setFont(font)

folder = Path(tempfile.mkdtemp())
settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
theme.load(settings)
window = MainWindow(settings, FileStorage(folder / "my-robot"), AsyncRunner())
window.resize(1360, 820)
window.show()
window.start()
window._storage.write("main.py", CODE)
window.editor_panel.open("main.py")
wait(3)

field, field_map = window.field, window.field.map


def click(x: float, y: float, button: Qt.MouseButton = LEFT) -> None:
    QTest.mouseClick(field_map, button, pos=field_map.to_widget(x, y).toPoint())


window.parameters_button.click()
window._terminal_button.click()
window._field_button.click()
field._save_robots([Robot("Pusher", 180, 140, 60, 70, 0)])
field.choose_robot(field.robots[0])
field_map.set_start(field.robots[0].centered(100, 220, 0))
field._draw_button.click()
field.plan_route()
wait(0.5)
click(620, 220)
click(620, 440)
click(1000, 440)
field.route_panel.name.setText("push balls")
window.editor_panel.editor.goto_line(21)
field.route_panel._put_button.click()
wait(1)
window.show_sidebar("parameters_panel")
field.clock.reset(90)
field_map.mouse = None
field._update_readout()
window.grab().save(str(ASSETS / "screenshot.png"))

field.stop_planning()
field.set_game(Game.JUNIOR)
# downloads the mat, if it is not there
wait(5)
field_map.set_start(field_map._snap(120, 1050))
field.plan_route()
wait(0.5)
click(520, 1050)
click(520, 560)
click(1330, 560, RIGHT)
click(1330, 250, RIGHT)
knob = field_map._knob_of(field_map._pose_at(3)).toPoint()
QTest.mousePress(field_map, RIGHT, pos=knob)
target = field_map.to_widget(1330, 250) + QPointF(-70, 0)
for step in range(1, 9):
    QTest.mouseMove(field_map, (QPointF(knob) + (target - QPointF(knob)) * (step / 8)).toPoint())
QTest.mouseRelease(field_map, RIGHT, pos=target.toPoint())
QTest.mouseMove(field.route_panel)
field_map.mouse = None
wait(0.3)
window.grab(field._route_dialog.card.geometry()).save(str(ASSETS / "route.png"))
# without waiting for the web view
sys.stdout.flush()
os._exit(0)
