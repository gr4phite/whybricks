"""UI strings.

The keys and texts follow Pybricks Code so that both apps use the same names.
"""

import json
import re
from functools import cache

from whybricks.constants import RESOURCES

PLACEHOLDER = re.compile(r"\{(\w+)\}")


@cache
def _strings() -> dict[str, str]:
    return json.loads((RESOURCES / "en.json").read_text("utf-8"))


def tr(key: str, /, **values: object) -> str:
    # in one go, because a value can look like the name of another one
    return PLACEHOLDER.sub(lambda m: str(values.get(m[1], m[0])), _strings()[key])


def percent(value: float) -> str:
    return f"{value * 100:.0f}%"
