"""Shows what is connected to each port, and what it measures."""

from pybricks import parameters
from pybricks.iodevices import PUPDevice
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


def measure(port, kind):
    from pybricks import pupdevices

    if kind in MOTORS:
        return "angle " + str(pupdevices.Motor(port, reset_angle=False).angle()) + " deg"
    if kind == 61:
        sensor = pupdevices.ColorSensor(port)
        return str(sensor.hsv()) + ", reflection " + str(sensor.reflection()) + " %"
    if kind == 62:
        return "distance " + str(pupdevices.UltrasonicSensor(port).distance()) + " mm"
    if kind == 63:
        return "force " + str(pupdevices.ForceSensor(port).force()) + " N"
    if kind == 37:
        return "distance " + str(pupdevices.ColorDistanceSensor(port).distance()) + " %"
    return ""


ports = [(name, getattr(parameters.Port, name)) for name in "ABCDEF" if hasattr(parameters.Port, name)]
last = {}
while True:
    for name, port in ports:
        try:
            kind = PUPDevice(port).info()["id"]
            text = NAMES.get(kind, "Unknown device " + str(kind))
            value = measure(port, kind)
            if value:
                text += ": " + value
        except OSError:
            text = "nothing"
        except ValueError:
            # this hub does not have so many ports
            continue
        # only what is new, or the terminal would never stop moving
        if last.get(name) != text:
            last[name] = text
            print("Port " + name + ": " + text)
    wait(300)
