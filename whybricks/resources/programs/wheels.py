"""Finds the wheel diameter and axle track of a robot with a gyro."""

from pybricks.hubs import ThisHub
from pybricks.parameters import Direction, Port
from pybricks.pupdevices import Motor
from pybricks.robotics import DriveBase
from pybricks.tools import wait

# change these to fit your robot
LEFT = Port.A
RIGHT = Port.B
WHEEL_DIAMETER = 56
AXLE_TRACK = 114
DISTANCE = 1000

hub = ThisHub()
robot = DriveBase(Motor(LEFT, Direction.COUNTERCLOCKWISE), Motor(RIGHT), WHEEL_DIAMETER, AXLE_TRACK)


def ask(question):
    while True:
        try:
            return float(input(question + " "))
        except ValueError:
            print("Type a number and press enter.")


print("The robot drives " + str(DISTANCE) + " mm. Mark where it starts.")
wait(3000)
robot.straight(DISTANCE)
measured = ask("How many mm did it really drive?")
diameter = WHEEL_DIAMETER * measured / DISTANCE

print("Now it turns 4 times. Leave it alone.")
wait(2000)
robot.use_gyro(False)
start = hub.imu.heading()
robot.turn(1440)
wait(500)
turned = hub.imu.heading() - start
if turned < 100:
    raise SystemExit("It did not turn to the right. Are the ports and directions correct?")
# the wheels drove as far as they should, so the rest is the axle track
track = AXLE_TRACK * (1440 / turned) * (diameter / WHEEL_DIAMETER)
print("\nUse these numbers:")
print("DriveBase(left, right, " + str(round(diameter, 1)) + ", " + str(round(track, 1)) + ")")
