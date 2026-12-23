"""Syntax highlighting for Python, with the colors that Pybricks Code uses."""

import re
from bisect import bisect_left

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextCursor, QTextDocument

from whybricks.ui.theme import theme

KEYWORDS = (
    "False None True and as assert async await break class continue def del elif else except finally for "
    "from global if import in is lambda nonlocal not or pass raise return try while with yield"
).split()

BUILTINS = (
    "abs all any ascii bin bool breakpoint bytearray bytes callable chr classmethod compile complex delattr "
    "dict dir divmod enumerate eval exec filter float format frozenset getattr globals hasattr hash help hex "
    "id input int isinstance issubclass iter len list locals map max memoryview min next object oct open ord "
    "pow print property range repr reversed round self set setattr slice sorted staticmethod str sum super "
    "tuple type vars zip __import__"
).split()

# Xcode_default and Tomorrow-Night-Eighties from monaco-themes
LIGHT = {
    "text": "#000000",
    "background": "#ffffff",
    "selection": "#ffd3ad",
    "line": "#ececec",
    "comment": "#008e00",
    "string": "#df0002",
    "number": "#3a00dc",
    "keyword": "#c800a4",
    "builtin": "#450084",
    "constant": "#450084",
    "decorator": "#790ead",
    "operator": "#000000",
    "gutter": "#8f8a85",
    "gutter_active": "#4a4540",
    "guide": "#d3d3d3",
    "ruler": "#d3d3d3",
    "match": "#b9d9b9",
    "word": "#dcdcdc",
    "find": "#f7e08c",
    "find_current": "#ffb163",
    "brackets": ("#0431fa", "#319331", "#7b3814"),
}
DARK = {
    "text": "#cccccc",
    "background": "#2d2d2d",
    "selection": "#6b4423",
    "line": "#393939",
    "comment": "#999999",
    "string": "#99cc99",
    "number": "#f99157",
    "keyword": "#cc99cc",
    "builtin": "#6699cc",
    "constant": "#f99157",
    "decorator": "#f2777a",
    "operator": "#66cccc",
    "gutter": "#858585",
    "gutter_active": "#c6c6c6",
    "guide": "#4a4a4a",
    "ruler": "#5a5a5a",
    "match": "#3f5f3f",
    "word": "#484848",
    "find": "#5c5120",
    "find_current": "#99581f",
    "brackets": ("#ffd700", "#da70d6", "#179fff"),
}


def code_colors() -> dict:
    return DARK if theme.dark else LIGHT


TOKEN = re.compile(
    r"""
    (?P<comment>\#.*)
    | (?P<string>(?P<prefix>[rRuUbBfF]{0,2})(?P<quote>'''|\"\"\"|'|"))
    | (?P<decorator>^\s*@[a-zA-Z_][\w.]*)
    | (?P<number>\b0[xX][\da-fA-F_]+|\b0[bB][01_]+|\b0[oO][0-7_]+
        |(?<![\w.])(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][+-]?\d+)?[jJ]?)
    | (?P<name>[^\W\d]\w*)
    | (?P<open>[(\[{])
    | (?P<close>[)\]}])
    | (?P<operator>[+\-*/%@&|^~<>=!]+)
    """,
    re.VERBOSE,
)

# block states: 0 is normal code, otherwise 1 + index into QUOTES + bracket depth * 8
QUOTES = ("'''", '"""')


class PythonHighlighter(QSyntaxHighlighter):
    def __init__(self, document: QTextDocument):
        super().__init__(document)
        # places where something is painted between the letters, in order, with the space that it needs
        self.gaps: list[tuple[QTextCursor, float]] = []
        self.update_colors()

    def update_colors(self) -> None:
        colors = code_colors()

        def make(color: str, italic: bool = False) -> QTextCharFormat:
            result = QTextCharFormat()
            result.setForeground(QColor(color))
            result.setFontItalic(italic)
            result.setFontWeight(QFont.Weight.Normal)
            return result

        self._formats = {k: make(v) for k, v in colors.items() if isinstance(v, str)}
        self._brackets = [make(c) for c in colors["brackets"]]
        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        state = max(0, self.previousBlockState())
        quote_state, depth = state % 8, state // 8
        position = 0
        if quote_state:
            position = self._string(text, 0, 0, QUOTES[quote_state - 1], "")
            if position < 0:
                self.setCurrentBlockState(state)
                return
        quote_state, depth = self._code(text, position, len(text), depth)
        self.setCurrentBlockState(quote_state + depth * 8)
        if self.gaps:
            self._make_gaps(self.currentBlock().position(), len(text))

    def _make_gaps(self, start: int, length: int) -> None:
        """Editors can't have other things in a line, but the letter before it can be wider."""
        index = bisect_left(self.gaps, start, key=lambda gap: gap[0].position())
        for cursor, space in self.gaps[index:]:
            column = cursor.position() - start
            if column > length:
                break
            if column:
                wide = QTextCharFormat(self.format(column - 1))
                wide.setFontLetterSpacingType(QFont.SpacingType.AbsoluteSpacing)
                wide.setFontLetterSpacing(space)
                self.setFormat(column - 1, 1, wide)

    def _code(self, text: str, position: int, end: int, depth: int) -> tuple[int, int]:
        while position < end and (match := TOKEN.search(text, position, end)):
            start, position = match.span()
            kind = match.lastgroup
            if match["string"]:
                position = self._string(text, start, match.end(), match["quote"], match["prefix"])
                if position < 0:
                    return 1 + QUOTES.index(match["quote"]), depth
                continue
            if kind == "name":
                name = match["name"]
                if name in KEYWORDS:
                    kind = "keyword"
                elif name in BUILTINS:
                    kind = "builtin"
                elif re.fullmatch(r"[A-Z][A-Z_\d]+", name):
                    kind = "constant"
                else:
                    continue
            elif kind == "open":
                self.setFormat(start, 1, self._brackets[depth % 3])
                depth += 1
                continue
            elif kind == "close":
                depth = max(0, depth - 1)
                self.setFormat(start, 1, self._brackets[depth % 3])
                continue
            self.setFormat(start, position - start, self._formats[kind])
        return 0, depth

    def _string(self, text: str, start: int, body: int, quote: str, prefix: str) -> int:
        """Returns the end of the string or -1 if it continues on the next line."""
        position = body
        while True:
            end = text.find(quote, position)
            if end < 0:
                break
            backslashes = len(text[body:end]) - len(text[body:end].rstrip("\\"))
            if backslashes % 2 == 0:
                break
            position = end + 1

        stop = len(text) if end < 0 else end + len(quote)
        self.setFormat(start, stop - start, self._formats["string"])
        if "f" in prefix.lower():
            contents_end = len(text) if end < 0 else end
            for field in re.finditer(r"(?<!\{)\{(?!\{)([^{}]*)\}", text[body:contents_end]):
                first, last = body + field.start(), body + field.end()
                self.setFormat(first, last - first, self._formats["text"])
                self._code(text, first + 1, last - 1, 1)
                for bracket in (first, last - 1):
                    self.setFormat(bracket, 1, self._brackets[0])
        if end < 0 and quote in QUOTES:
            return -1
        return stop


def is_code(document: QTextDocument, position: int) -> bool:
    """Tells if a position is outside of strings and comments."""
    block = document.findBlock(position)
    column = position - block.position()
    state = max(0, block.previous().userState()) % 8 if block.blockNumber() else 0
    text = block.text()
    index = 0
    if state:
        end = text.find(QUOTES[state - 1])
        if end < 0 or column < end + 3:
            return False
        index = end + 3
    while index < column and (match := TOKEN.search(text, index)):
        start, index = match.span()
        if start >= column:
            return True
        if match["comment"]:
            return False
        if match["string"]:
            quote = match["quote"]
            end = index
            while True:
                end = text.find(quote, end)
                if end < 0:
                    return False
                if text[end - 1] != "\\" or end == index:
                    break
                end += 1
            index = end + len(quote)
            if column < index:
                return False
    return True
