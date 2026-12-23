import io
import sys
from types import ModuleType

import pytest

from whybricks.python.modules import compile_multi_mpy
from whybricks.python.parameters import (
    can_be_live,
    find_parameters,
    prepare,
    read_value,
    set_values,
    write_value,
)

FILES = {
    "main.py": '''"""Follows a line."""
from pybricks.tools import (
    StopWatch,
    wait,
)
import lib.arm
from settings import KP, SPEED as FAST

É = "é"; LIMIT = -20  # degrees
TWICE = 1
TWICE = 2
NAME = "x"
small = 3
SUM = 1 + 2
ON: bool = True


def step():
    log.append((KP, FAST, LIMIT, ON, lib.arm.REACH))
    wait(10)


for _ in range(3):
    step()
''',
    "settings.py": "KP = 2.5\nSPEED = 300\n",
    "lib/arm.py": "REACH = 40\n",
    "unused.py": "OTHER = 1\n",
}


def test_find():
    found = {p.name: p.value for p in find_parameters(FILES, "main.py")}
    assert found == {"LIMIT": -20, "ON": True, "KP": 2.5, "SPEED": 300, "REACH": 40}


def test_only_those_in_a_comment():
    text = "from settings import KD\nSPEED = 300\nkp = 2.5\nA = 1  # no @param\nT = '#@param A'\n"
    files = {"main.py": text, "settings.py": "KD = 1\nKI = 0.5\n"}

    def names(comment):
        return [p.name for p in find_parameters(files | {"main.py": comment + text}, "main.py")]

    assert names("") == ["SPEED", "A", "KD", "KI"]
    assert names("#@param SPEED,kp\n") == ["SPEED", "kp"]
    assert names("# @param: kp , missing\n#@param A\n") == ["kp", "A"]
    assert names("b = (\n    2\n)  #@param\n") == ["b"]
    # names count for the file that they are in
    assert names("#@param KD\n") == ["SPEED", "A", "KD", "KI"]
    files["settings.py"] += "#@param KI"
    assert names("") == ["KI"]

    files["main.py"] = "#@param kp\n" + text
    assert "\nkp = 3.5\n" in set_values(files, "main.py", {("main.py", "kp"): 3.5})["main.py"]


def test_set_values():
    values = {("main.py", "LIMIT"): 5, ("main.py", "ON"): False, ("settings.py", "KP"): 3.0}
    new = set_values(FILES, "main.py", values)
    assert list(new) == ["main.py", "settings.py"]
    assert 'É = "é"; LIMIT = 5  # degrees\n' in new["main.py"]
    assert "ON: bool = False\n" in new["main.py"]
    assert new["settings.py"] == "KP = 3.0\nSPEED = 300\n"


@pytest.mark.parametrize(
    "text, value", [("2", 2), ("2,5", 2.5), (" -1e3", -1000.0), ("a", None), ("inf", None)]
)
def test_read_value(text, value):
    assert read_value(text) == value


def test_write_value():
    assert [write_value(v) for v in (2, 2.0, 0.1 + 0.2, True)] == ["2", "2.0", "0.3", "True"]


def test_line_numbers_stay():
    new = prepare(FILES, "main.py", {}).files
    for name, text in FILES.items():
        assert len(new[name].split("\n")) == len(text.split("\n"))
    assert new["unused.py"] == FILES["unused.py"]
    # the real compiler takes it
    assert b"_whybricks" in compile_multi_mpy("main.py", new["main.py"], new.get)


@pytest.mark.parametrize(
    "text",
    [
        "A = 1\n",
        "from pybricks.tools import wait\nA = 1\ninput()\n",
        "from pybricks.tools import wait\nA = \n",
    ],
)
def test_programs_that_are_left_alone(text):
    assert not can_be_live({"a.py": text}, "a.py")
    prepared = prepare({"a.py": text}, "a.py", {})
    assert prepared.files == {"a.py": text} and not prepared.is_live


def test_values_change_while_it_runs(monkeypatch):
    """Runs the program here, with a stand-in for what is on the hub."""
    prepared = prepare(FILES, "main.py", {("settings.py", "SPEED"): 200})
    stdin = io.StringIO()
    waits, log = [], []

    def send(key, value):
        place = stdin.tell()
        stdin.seek(0, io.SEEK_END)
        stdin.write(prepared.message(key, value))
        stdin.seek(place)

    def wait(time):
        waits.append(time)
        if len(waits) == 1:
            send(("settings.py", "KP"), 7.25)
            send(("lib/arm.py", "REACH"), 50)
        if len(waits) == 2:
            send(("settings.py", "SPEED"), 100)
            send(("main.py", "ON"), False)

    class Poll:
        def register(self, stream, mask):
            pass

        def poll(self, timeout):
            return stdin.tell() < len(stdin.getvalue())

    def make(name, **values):
        module = ModuleType(name)
        module.__dict__.update(values)
        monkeypatch.setitem(sys.modules, name, module)
        return module

    make("pybricks", __path__=[])
    make("pybricks.tools", wait=wait, StopWatch=None)
    make("uselect", poll=Poll)
    make("usys", stdin=stdin)
    lib = make("lib", __path__=[])
    for name in ("_whybricks", "settings", "lib/arm"):
        module = make(name.replace("/", "."))
        exec(prepared.files[f"{name}.py"], module.__dict__)
        if name == "lib/arm":
            lib.arm = module
    exec(prepared.files["main.py"], {"log": log, "__name__": "main"})
    assert waits == [10, 10, 10]
    assert log == [(2.5, 200, -20, True, 40), (2.5, 200, -20, True, 40), (7.25, 200, -20, True, 50)]
