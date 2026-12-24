"""Finds things in the documentation."""

import re
import zlib
from functools import lru_cache
from html.parser import HTMLParser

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


# as text


# they have no end tag
VOID = {"area", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
BLOCKS = {"dd", "div", "dl", "dt", "h1", "h2", "h3", "h4", "li", "p", "pre", "section", "table", "tr", "ul"}
SKIPPED = {"script", "style", "svg", "video"}


class _Section(HTMLParser):
    """Reads the part of a page that has an id. For names, that includes what is explained below them."""

    def __init__(self, anchor: str):
        super().__init__()
        self._anchor = anchor
        self._open: list[str] = []
        # how many tags are open around the part, while in it
        self._outside: int | None = None
        self._skipped: int | None = None
        self.text = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in VOID:
            return
        values = dict(attrs)
        if values.get("id") == self._anchor and self._outside is None and not self.text:
            # the explanation is next to the name, in the same list
            self._outside = len(self._open) - (tag == "dt")
        self._open.append(tag)
        if self._outside is None or self._skipped is not None:
            return
        if tag in SKIPPED or values.get("class") == "headerlink":
            self._skipped = len(self._open)
        elif tag in BLOCKS:
            self.text += "\n- " if tag == "li" else "\n"

    def handle_endtag(self, tag: str) -> None:
        if tag not in self._open:
            return
        while self._open.pop() != tag:
            pass
        if self._skipped is not None and len(self._open) < self._skipped:
            self._skipped = None
        if self._outside is not None and len(self._open) <= self._outside:
            self._outside = None

    def handle_data(self, data: str) -> None:
        if self._outside is not None and self._skipped is None:
            is_code = "pre" in self._open
            self.text += data if is_code else re.sub(r"\s+", " ", data)


def find_names(query: str) -> list[str]:
    """Documented names that fit, for example DriveBase.straight. The ones that fit exactly are alone."""
    query = query.strip().removesuffix("()").lower()
    names = {name: f".{name.lower()}" for name in _index()}
    if exact := [name for name, lower in names.items() if lower.endswith(f".{query}")]:
        return exact
    words = re.findall(r"\w+", query)
    return [name for name, lower in names.items() if words and all(word in lower for word in words)]


def read_docs(name: str) -> str:
    """What the documentation says about one of the names."""
    page, _, anchor = _index()[name].partition("#")
    section = _Section(anchor)
    section.feed((VENDOR / "docs" / page).read_text("utf-8"))
    lines = (line.rstrip() for line in section.text.replace("\xa0", " ").split("\n"))
    text = "\n".join(line for line in lines if line.strip() not in ("", "-"))
    return re.sub(r"\n- *\n", "\n- ", text)
