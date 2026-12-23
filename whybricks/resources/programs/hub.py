"""Checks the battery, the gyro and the buttons of the hub."""

from pybricks.hubs import ThisHub
from pybricks.tools import StopWatch, wait

hub = ThisHub()
print("Battery: " + str(hub.battery.voltage() / 1000) + " V, " + str(hub.battery.current()) + " mA")

if hasattr(hub, "imu"):
    print("Leave the hub still on a table for 10 seconds.")
    watch = StopWatch()
    while not hub.imu.ready() and watch.time() < 20000:
        wait(100)
    if hub.imu.ready():
        start = hub.imu.heading()
        wait(10000)
        drift = hub.imu.heading() - start
        print("Gyro: it turned " + str(round(drift, 2)) + " degrees by itself in 10 seconds.")
        print("That is good." if abs(drift) < 0.3 else "That is a lot. Is the table still?")
    else:
        print("Gyro: not ready. Something is moving the hub.")
else:
    print("This hub has no gyro.")

print("Now press the buttons. Hold the hub in different ways to see its tilt.")
last = None
while True:
    try:
        now = [str(b) for b in hub.buttons.pressed()]
    except AttributeError:
        now = []
    if hasattr(hub, "imu"):
        now.append("top side: " + str(hub.imu.up()))
    if now != last:
        last = now
        print(", ".join(now))
    wait(50)
