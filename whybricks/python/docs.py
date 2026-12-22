"""Finds things in the documentation."""

import re
import zlib
from functools import lru_cache

from whybricks.constants import VENDOR


@lru_cache
def _index() -> dict[str, str]:
    """The page of every documented name, from the index that Sphinx makes."""
    data = (VENDOR / "docs" / "objects.inv").read_bytes().split(b"\n", 4)[4]
    entries = re.findall(r"^(\S+) py:\S+ \S+ (\S+) ", zlib.decompress(data).decode(), re.MULTILINE)
    return {name: page.replace("$", name) for name, page in entries}


def find_docs(names: list[str]) -> str | None:
    """Returns the page for the first name that has one, or for what it is a part of."""
    try:
        index = _index()
    except OSError:
        return None
    names = [f"u{n}" if n.startswith("builtins.") else n for n in names]
    for name in names:
        if name in index:
            return index[name]
    for name in names:
        while name := name.rpartition(".")[0]:
            if name in index:
                return index[name]
    return None
