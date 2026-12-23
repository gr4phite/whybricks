"""Runs a motor from the keyboard, and shows its speed and load."""

from pybricks.parameters import Port, Stop
from pybricks.pupdevices import Motor
from pybricks.tools import StopWatch, wait
from uselect import poll
from usys import stdin

HELP = """
Click here in the terminal and press:
  a to f    choose the port
  w / s     faster / slower, also backwards
  space     stop
  h         stop and hold
  t         turn once
  r         set the angle to 0
"""

keyboard = poll()
keyboard.register(stdin, 1)
watch = StopWatch()
motor = None
motors = {}
speed = 0


def choose(name):
    """Returns the motor on a port. Each one can only be made once."""
    if name not in motors:
        try:
            motors[name] = Motor(getattr(Port, name))
        except (OSError, AttributeError, ValueError):
            return None
    print("Motor on port " + name)
    return motors[name]


print(HELP)
for name in "ABCDEF":
    motor = choose(name)
    if motor:
        break
else:
    print("Connect a motor, then press the letter of its port.")

while True:
    if keyboard.poll(0):
        key = stdin.read(1).lower()
        if key in "abcdef":
            if motor:
                motor.stop()
            speed = 0
            motor = choose(key.upper())
            if not motor:
                print("There is no motor on port " + key.upper())
        elif not motor:
            print("Choose a port first.")
        elif key == "w" or key == "s":
            speed = max(-1000, min(1000, speed + (100 if key == "w" else -100)))
            motor.run(speed) if speed else motor.stop()
        elif key == " ":
            speed = 0
            motor.stop()
        elif key == "h":
            speed = 0
            motor.hold()
        elif key == "t":
            speed = 0
            motor.run_angle(500, 360, Stop.HOLD, wait=False)
        elif key == "r":
            motor.reset_angle(0)
    if motor:
        try:
            print("time:", watch.time(), "target:", speed, "speed:", motor.speed(), "load:", motor.load())
        except OSError:
            print("The motor is gone.")
            motors = {}
            motor = None
    wait(100)
