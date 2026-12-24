import re

import pytest
from PySide6.QtCore import QUrl

from tests.conftest import wait_until
from tests.test_app import window  # noqa: F401
from whybricks.python.modules import compile_mpy
from whybricks.telemetry import parse_line
from whybricks.ui.panels import GUIDE
from whybricks.ui.widgets import GUIDE_LINK

TEXT = GUIDE.read_text("utf-8")
PROGRAMS = [
    re.sub("^   ", "", code, flags=re.M) for code in re.findall(r"```python\n(.*?)\s*```", TEXT, re.S)
]


@pytest.mark.parametrize("code", PROGRAMS)
def test_code_compiles(code):
    assert compile_mpy("guide.py", code)


def test_table_of_what_works():
    rows = re.findall(r"^\| `(.+?)` \| (yes|no)", TEXT, re.M)
    assert len(rows) == 5
    for line, answer in rows:
        assert bool(parse_line(line)) == (answer == "yes"), line


def test_links(window):  # noqa: F811
    window._show_guide("")
    guide = window.docs._guide
    assert window.docs.isVisible() and guide.isVisible()
    links = re.findall(r"\]\(#(.+?)\)", TEXT)
    links += [
        re.search(f'"{GUIDE_LINK}(.+?)"', label.text())[1]
        for label in (window.graph._empty, window.field._info, window.parameters_panel._help)
    ]
    assert len(links) > 10
    bar = guide.verticalScrollBar()
    wait_until(lambda: bar.maximum() > 500)
    for link in links:
        bar.setValue(0)
        guide.open_link(QUrl(f"#{link}"))
        assert bar.value() > 0, link


def test_guide_and_documentation(window):  # noqa: F811
    docs = window.docs
    window.graph._empty.linkActivated.emit(f"{GUIDE_LINK}see-numbers-as-a-graph")
    wait_until(lambda: docs._guide.verticalScrollBar().value() > 0)
    docs._search.setText("StopWatch")
    docs._find_next()
    assert docs._guide.textCursor().selectedText() == "StopWatch" and not docs._search.property("invalid")
    docs._search.setText("no such thing")
    docs._find_next()
    assert docs._search.property("invalid")

    docs.open_rules("tennis")
    assert not docs._guide.isVisible()
    docs.open_guide()
    assert docs._guide.isVisible() and not docs._message.isVisible()

    # the example disappears as soon as there are numbers
    window.graph.show()
    window.telemetry.write("speed: 5\n", 0)
    window.graph.refresh()
    assert window.graph._empty.isHidden()
