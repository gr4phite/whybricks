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
