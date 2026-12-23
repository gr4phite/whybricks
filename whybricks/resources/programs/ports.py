"""Shows what is connected to each port, and what it measures."""

from pybricks.iodevices import PUPDevice
from pybricks.parameters import Port
from pybricks.tools import wait

NAMES = {
    1: "Motor (without rotation sensor)",
    2: "Train motor",
    8: "Light",
    34: "Tilt sensor (WeDo)",
    35: "Infrared sensor (WeDo)",
    37: "Color and distance sensor",
    38: "Interactive motor",
    46: "Technic L motor",
    47: "Technic XL motor",
    48: "SPIKE medium motor",
    49: "SPIKE large motor",
    61: "Color sensor",
    62: "Ultrasonic sensor",
    63: "Force sensor",
    64: "Color light matrix",
    65: "SPIKE small motor",
    75: "Technic medium motor",
    76: "Technic large motor",
}
MOTORS = (38, 46, 47, 48, 49, 65, 75, 76)


def make_sensor(port, kind):
    """Returns a function that measures. Not every hub has all of these devices."""
    if kind in MOTORS:
        from pybricks.pupdevices import Motor

        motor = Motor(port, reset_angle=False)
        return lambda: "angle " + str(motor.angle()) + " deg"
    if kind == 61:
        from pybricks.pupdevices import ColorSensor

        color = ColorSensor(port)
        return lambda: str(color.hsv()) + ", reflection " + str(color.reflection()) + " %"
    if kind == 62:
        from pybricks.pupdevices import UltrasonicSensor

        ultrasonic = UltrasonicSensor(port)
        return lambda: "distance " + str(ultrasonic.distance()) + " mm"
    if kind == 63:
        from pybricks.pupdevices import ForceSensor

        force = ForceSensor(port)
        return lambda: "force " + str(force.force()) + " N"
    if kind == 37:
        from pybricks.pupdevices import ColorDistanceSensor

        distance = ColorDistanceSensor(port)
        return lambda: "distance " + str(distance.distance()) + " %"
    return None


def look(name, port):
    """Finds out what is connected, or measures if that is known already."""
    if name not in found:
        try:
            kind = PUPDevice(port).info()["id"]
        except OSError:
            return "nothing"
        found[name] = (NAMES.get(kind, "Unknown device " + str(kind)), make_sensor(port, kind))
    text, measure = found[name]
    if measure:
        try:
            text += ": " + measure()
        except OSError:
            # it was unplugged
            del found[name]
            return "nothing"
    return text


ports = [(name, getattr(Port, name)) for name in "ABCDEF" if hasattr(Port, name)]
found = {}
last = {}
while True:
    for name, port in ports:
        try:
            text = look(name, port)
        except ValueError:
            # this hub does not have so many ports
            continue
        # only what is new, or the terminal would never stop moving
        if last.get(name) != text:
            last[name] = text
            print("Port " + name + ": " + text)
    wait(300)
