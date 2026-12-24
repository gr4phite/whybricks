"""The few things that we need from BlueZ that bleak does not offer."""

from dbus_fast import BusType, Message, MessageType, Variant, unpack_variants
from dbus_fast.aio import MessageBus

BLUEZ = "org.bluez"


async def _call(path: str, interface: str, member: str, signature: str = "", *body: object) -> list:
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        reply = await bus.call(
            Message(
                destination=BLUEZ,
                path=path,
                interface=interface,
                member=member,
                signature=signature,
                body=list(body),
            )
        )
        if reply.message_type == MessageType.ERROR:
            raise OSError(f"{reply.error_name}: {reply.body}")
        return reply.body
    finally:
        bus.disconnect()


async def _get_objects(interface: str) -> dict[str, dict]:
    (objects,) = await _call("/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects")
    return {p: unpack_variants(i[interface]) for p, i in objects.items() if interface in i}


async def get_devices() -> dict[str, dict]:
    return await _get_objects("org.bluez.Device1")


async def remove_device(address: str) -> None:
    for path, props in (await get_devices()).items():
        if props["Address"] == address:
            await _call(props["Adapter"], "org.bluez.Adapter1", "RemoveDevice", "o", path)


async def disconnect_device(address: str) -> None:
    """Also works if another process connected it."""
    for path, props in (await get_devices()).items():
        if props["Address"] == address and props.get("Connected"):
            await _call(path, "org.bluez.Device1", "Disconnect")


async def power_on() -> None:
    for path in await _get_objects("org.bluez.Adapter1"):
        await _call(
            path,
            "org.freedesktop.DBus.Properties",
            "Set",
            "ssv",
            "org.bluez.Adapter1",
            "Powered",
            Variant("b", True),
        )
