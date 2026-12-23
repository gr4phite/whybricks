"""Measures colors, to use them with detectable_colors()."""

from pybricks.parameters import Color, Port
from pybricks.pupdevices import ColorSensor
from pybricks.tools import wait
from uselect import poll
from usys import stdin

COUNT = 20

keyboard = poll()
keyboard.register(stdin, 1)
sensor = None
for name in "ABCDEF":
    if hasattr(Port, name):
        try:
            sensor = ColorSensor(getattr(Port, name))
            print("Color sensor on port " + name)
            break
        except (OSError, ValueError):
            pass
if not sensor:
    raise SystemExit("Connect a color sensor and run this again.")

print("""
Click here in the terminal. Hold the sensor above a color, as far away as on
the robot, and press space. Do the same for the empty mat. Then press q.
""")
colors = []
while True:
    if not keyboard.poll(0):
        wait(20)
        continue
    key = stdin.read(1)
    if key == "q":
        break
    if key != " ":
        continue
    # the hue goes around, so 359 and 1 are close
    first = sensor.hsv()
    h = s = v = 0
    for _ in range(COUNT):
        now = sensor.hsv()
        h += (now.h - first.h + 180) % 360 - 180
        s += now.s
        v += now.v
        wait(10)
    color = Color(round(first.h + h / COUNT) % 360, round(s / COUNT), round(v / COUNT))
    colors.append(color)
    print(str(len(colors)) + ". " + str(color))

print("\nCopy this to your program and give the colors names:\n")
for number, color in enumerate(colors):
    print("COLOR_" + str(number + 1) + " = " + str(color))
names = ["COLOR_" + str(i + 1) for i in range(len(colors))]
print("sensor.detectable_colors((" + ", ".join(names) + ("," if len(names) == 1 else "") + "))")
