"""Finds the Bluetooth channels that other hubs broadcast on."""

from pybricks.hubs import ThisHub
from pybricks.tools import wait

# fewer if the hub does not have enough memory
for count in (256, 128, 64, 32):
    try:
        hub = ThisHub(observe_channels=list(range(count)))
        break
    except MemoryError:
        pass
else:
    raise SystemExit("This hub does not have enough memory.")

print("Listening to channels 0 to " + str(count - 1) + ".")
print("Your own hubs need a channel that nobody else uses.")
last = {}
while True:
    for channel in range(count):
        data = hub.ble.observe(channel)
        if data is None:
            if channel in last:
                del last[channel]
                print("Channel " + str(channel) + ": silent")
        elif last.get(channel) != data:
            if channel not in last:
                strength = hub.ble.signal_strength(channel)
                print("Channel " + str(channel) + ": " + str(data) + " (" + str(strength) + " dBm)")
            last[channel] = data
    wait(100)
