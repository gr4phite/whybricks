"""UI strings.

The keys and texts follow Pybricks Code so that both apps use the same names.
"""

import json
from functools import cache

from whybricks.constants import RESOURCES


@cache
def _strings() -> dict[str, str]:
    return json.loads((RESOURCES / "en.json").read_text("utf-8"))


def tr(key: str, /, **values: object) -> str:
    text = _strings()[key]
    for name, value in values.items():
        text = text.replace(f"{{{name}}}", str(value))
    return text


def percent(value: float) -> str:
    return f"{value * 100:.0f}%"
