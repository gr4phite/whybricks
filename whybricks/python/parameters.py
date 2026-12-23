"""Numbers in a program that can be changed while it runs.

A parameter is a number at the top of a file with a name in capitals, such as
KP = 2.5. To choose which ones count, use a comment, which other editors ignore:
#@param SPEED, kp

Files stay as they are. Only the copy that goes to the hub has something
added: whenever the program waits, it looks for new values.
"""

import ast
import io
import re
import tokenize
from dataclasses import dataclass, field

from whybricks.python.modules import EXTENSION, find_modules

# with names, or behind a number
MARK = re.compile(r"#\s*@param\b[\s:]*(.*)", re.IGNORECASE)

Value = bool | int | float
Key = tuple[str, str]

HELPER = "_whybricks"
# runs on the hub
HELPER_CODE = """\
from pybricks.tools import wait as _wait
from uselect import poll
from usys import stdin

_modules = {}
_text = ""
_poll = poll()
_poll.register(stdin, 1)


def add(number, names):
    _modules[number] = names


def _read(text):
    if text in ("True", "False"):
        return text == "True"
    try:
        return int(text)
    except ValueError:
        return float(text)


def update():
    global _text
    while _poll.poll(0):
        char = stdin.read(1)
        if char != "\\n":
            _text += char
            continue
        parts = _text.split()
        _text = ""
        try:
            _modules[int(parts[0])][parts[1]] = _read(parts[2])
        except (IndexError, KeyError, ValueError):
            pass


def wait(time):
    update()
    return _wait(time)
"""


@dataclass(frozen=True)
class Parameter:
    file: str
    name: str
    value: Value
    # where the value is in the file, in characters
    start: int
    end: int
    # if there is a comment that says so
    is_marked: bool = False

    @property
    def key(self) -> Key:
        return self.file, self.name


@dataclass
class Prepared:
    """A program that is ready for the hub."""

    files: dict[str, str]
    # which names in which modules to change
    targets: dict[Key, list[tuple[int, str]]] = field(default_factory=dict)

    @property
    def is_live(self) -> bool:
        return bool(self.targets)

    def message(self, key: Key, value: Value) -> str:
        """What to send to the program to change a value."""
        return "".join(f"{i} {name} {write_value(value)}\n" for i, name in self.targets.get(key, ()))


def write_value(value: Value) -> str:
    return str(value) if isinstance(value, int) else f"{value:.7g}" if value % 1 else f"{value:.1f}"


def read_value(text: str) -> Value | None:
    text = text.strip().replace(",", ".")
    if text in ("True", "False"):
        return text == "True"
    try:
        return int(text)
    except ValueError:
        pass
    try:
        value = float(text)
    except ValueError:
        return None
    return value if abs(value) < float("inf") else None


class _Places:
    """Turns the positions of ast, which count bytes, into positions in the text."""

    def __init__(self, text: str):
        self._lines = text.split("\n")
        self._starts = [0]
        for line in self._lines:
            self._starts.append(self._starts[-1] + len(line) + 1)

    def find(self, line: int, column: int) -> int:
        return self._starts[line - 1] + len(self._lines[line - 1].encode()[:column].decode())


def _find_marks(text: str) -> tuple[set[str], set[int]]:
    """The names in comments for parameters, and the lines of comments without names."""
    names, lines = set(), set()
    if MARK.search(text):
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.COMMENT and (match := MARK.match(token.string)):
                found = re.findall(r"\w+", match[1])
                names.update(found)
                if not found:
                    lines.add(token.start[0])
    return names, lines


def _find_in_file(file: str, text: str) -> list[Parameter]:
    """All numbers with a name in capitals or with a comment."""
    places = _Places(text)
    names, lines = _find_marks(text)
    found: dict[str, Parameter | None] = {}
    for node in ast.parse(text).body:
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        for target in targets:
            if not isinstance(target, ast.Name):
                continue
            parameter = None
            value = getattr(node, "value", None)
            if not isinstance(node, ast.AugAssign) and len(targets) == 1 and value is not None:
                try:
                    number = ast.literal_eval(value)
                except (ValueError, TypeError, SyntaxError):
                    number = None
                if isinstance(number, bool | int | float):
                    start = places.find(value.lineno, value.col_offset)
                    end = places.find(value.end_lineno, value.end_col_offset)
                    is_marked = target.id in names or node.end_lineno in lines
                    parameter = Parameter(file, target.id, number, start, end, is_marked)
            # names that get a value more than once are not settings
            found[target.id] = None if target.id in found else parameter
    return [p for p in found.values() if p and (p.is_marked or re.fullmatch(r"[A-Z][A-Z0-9_]*", p.name))]


def find_parameters(files: dict[str, str], program: str) -> list[Parameter]:
    """All parameters of a program and the modules that it imports.

    As soon as one has a comment, only those with a comment count.
    """
    result = []
    for file, text in find_modules(program, files.get(program, ""), files.get).values():
        try:
            result += _find_in_file(file, text)
        except (SyntaxError, ValueError):
            continue
    return [p for p in result if p.is_marked] or result


def is_readable(files: dict[str, str], program: str | None) -> bool:
    """If there is no syntax error in the program and its modules."""
    if not program:
        return True
    try:
        for _, text in find_modules(program, files.get(program, ""), files.get).values():
            ast.parse(text)
    except (SyntaxError, ValueError):
        return False
    return True


def _apply(text: str, edits: list[tuple[int, int, str]]) -> str:
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    return text


def set_values(files: dict[str, str], program: str, values: dict[Key, Value]) -> dict[str, str]:
    """Returns the files that are different with these values."""
    edits: dict[str, list[tuple[int, int, str]]] = {}
    for p in find_parameters(files, program):
        if p.key in values:
            edits.setdefault(p.file, []).append((p.start, p.end, write_value(values[p.key])))
    return {file: _apply(files[file], e) for file, e in edits.items()}


def can_be_live(files: dict[str, str], program: str) -> bool:
    """Programs need to wait now and then, and leave the input alone."""
    texts = [text for _, text in find_modules(program, files.get(program, ""), files.get).values()]
    try:
        trees = [ast.parse(text) for text in texts]
    except (SyntaxError, ValueError):
        return False
    uses_input = any(re.search(r"\bstdin\b|\binput\s*\(", text) for text in texts)
    return not uses_input and any(_find_wait(node) for tree in trees for node in tree.body)


def _find_wait(node: ast.stmt) -> str | None:
    """The name of wait() in the program, if this imports it."""
    if isinstance(node, ast.ImportFrom) and node.module == "pybricks.tools":
        for alias in node.names:
            if alias.name in ("wait", "*"):
                return alias.asname or "wait"
    return None


def prepare(files: dict[str, str], program: str, values: dict[Key, Value], live: bool = True) -> Prepared:
    """Makes a program take new values while it runs, if that is possible.

    Everything that is added goes after existing statements on the same line, so that
    errors still have the right line numbers.
    """
    files = files | set_values(files, program, values)
    parameters = find_parameters(files, program)
    if not live or not parameters or not can_be_live(files, program):
        return Prepared(files)

    modules = find_modules(program, files[program], files.get)
    numbers = {file: i for i, (file, _) in enumerate(modules.values())}
    targets = {p.key: [(numbers[p.file], p.name)] for p in parameters}
    result = dict(files)
    for file, text in modules.values():
        places = _Places(text)
        edits = []

        def add_after(node: ast.stmt, code: str, places=places, edits=edits) -> None:
            place = places.find(node.end_lineno, node.end_col_offset)
            edits.append((place, place, f"; {code}"))

        body = ast.parse(text).body
        simple = ast.Expr | ast.Assign | ast.AnnAssign | ast.Import | ast.ImportFrom
        first = next((n for n in body if isinstance(n, simple)), None)
        if first is None:
            continue
        name = f"{HELPER}_add"
        code = f"from {HELPER} import add as {name}; {name}({numbers[file]}, globals())"
        for node in body:
            wait = _find_wait(node)
            override = f"from {HELPER} import wait as {wait}" if wait else ""
            if node is first:
                add_after(node, "; ".join(filter(None, (code, override))))
            elif wait:
                add_after(node, override)
            # "from settings import KP" makes a copy, which has to change too
            if isinstance(node, ast.ImportFrom) and node.module in modules:
                source = modules[node.module][0]
                for alias in node.names:
                    names = (
                        [p.name for p in parameters if p.file == source]
                        if alias.name == "*"
                        else [alias.name]
                    )
                    for original in names:
                        if (source, original) in targets:
                            copy = alias.asname or original
                            targets[source, original].append((numbers[file], copy))
        result[file] = _apply(text, edits)
    result[HELPER + EXTENSION] = HELPER_CODE
    return Prepared(result, targets)
