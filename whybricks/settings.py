"""Reads settings that somebody could have changed, or that are from another version."""

import json
import math
from typing import TypeVar

from PySide6.QtCore import QSettings

T = TypeVar("T")


def read_json(settings: QSettings, key: str, default: T) -> T:
    """Returns the default if it is something else."""
    try:
        value = json.loads(settings.value(key, "") or "null")
    except (ValueError, TypeError, RecursionError):
        return default
    return value if isinstance(value, type(default)) else default


def read_number(settings: QSettings, key: str, default: float, low: float, high: float) -> float:
    try:
        value = float(settings.value(key, default))
    except (ValueError, TypeError):
        return default
    return min(max(value, low), high) if math.isfinite(value) else default


def read_bool(settings: QSettings, key: str, default: bool) -> bool:
    return {"true": True, "false": False}.get(str(settings.value(key, default)).lower(), default)
