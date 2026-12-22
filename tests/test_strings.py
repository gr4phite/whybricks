import json
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent / "whybricks"
STRINGS = json.loads((ROOT / "resources" / "en.json").read_text())
SOURCE = "\n".join(p.read_text() for p in ROOT.rglob("*.py") if "vendor" not in p.parts)


def test_all_strings_exist():
    keys = re.findall(r'\btr\(\s*"([^"]+)"\s*[,)]', SOURCE)
    assert len(keys) > 80
    assert not [k for k in keys if k not in STRINGS]


def test_no_mention_of_browsers():
    assert not [k for k, v in STRINGS.items() if "browser" in v.lower()]


def test_all_icons_exist():
    text = (ROOT / "resources" / "icons.txt").read_text()
    icons = {b.splitlines()[0]: b.splitlines()[1:] for b in text.split("\n\n")[1:]}
    for name, rows in icons.items():
        assert len(rows) <= 16 and len({len(r) for r in rows}) == 1 and len(rows[0]) <= 16, name
        assert not set("".join(rows)) - set("#."), name
    used = re.findall(r'(?:icon|pixmap|Button|MenuButton)\(\s*"([a-z][a-z-]+)"', SOURCE)
    assert len(used) > 30
    assert not set(used) - set(icons)
