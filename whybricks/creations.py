"""Pictures for the display of the hub and tunes for its speaker, as Python code.

They are plain lists at the top of a program, so they work in other editors
and can be edited again later.
"""

import ast
import json
import re
from dataclasses import dataclass, replace
from functools import cache

from whybricks.constants import VENDOR
from whybricks.python.modules import CODE_ERRORS

# the lights of the SPIKE Prime Hub
SIZE = 5
FULL = 100
INTERVAL = 250
# in one animation, because the firmware counts them with one byte
MAX_FRAMES = 255
# with more, each frame gets only one line
MAX_TALL_FRAMES = 8
TEMPO = 120

# a tune is made of sixteenth notes
STEPS = 64
PITCHES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
FLATS = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"}
LOW_OCTAVE = 4
HIGH_OCTAVE = 6
KEYS = len(PITCHES) * (HIGH_OCTAVE - LOW_OCTAVE + 1)
LENGTHS = {16: "1", 12: "2.", 8: "2", 6: "4.", 4: "4", 3: "8.", 2: "8", 1: "16"}
NOTE = re.compile(r"(?:(R)|([A-G][#b]?)(\d))/(\d+)(\.?)(_?)")

Frame = tuple[tuple[int, ...], ...]
EMPTY: Frame = ((0,) * SIZE,) * SIZE


@dataclass(frozen=True)
class Picture:
    """One frame, or several for an animation."""

    frames: tuple[Frame, ...] = (EMPTY,)
    interval: int = INTERVAL


@dataclass(frozen=True)
class Note:
    # in steps
    start: int
    length: int
    # counted from the lowest C
    key: int

    @property
    def end(self) -> int:
        return self.start + self.length

    @property
    def frequency(self) -> float:
        return 440 * 2 ** ((self.key + 12 * (LOW_OCTAVE - 4) - 9) / 12)


@dataclass(frozen=True)
class Tune:
    notes: tuple[Note, ...] = ()
    tempo: int = TEMPO

    @property
    def end(self) -> int:
        return max((n.end for n in self.notes), default=0)

    @property
    def step_time(self) -> float:
        """In seconds. A beat is a quarter note."""
        return 60 / self.tempo / 4

    def put(self, note: Note) -> "Tune":
        """Adds a note. The speaker plays one at a time, so others make room."""
        notes = [note]
        for other in self.notes:
            if other.start < note.start < other.end:
                other = replace(other, length=note.start - other.start)
            elif note.start <= other.start < note.end:
                if other.end <= note.end:
                    continue
                other = Note(note.end, other.end - note.end, other.key)
            notes.append(other)
        return replace(self, notes=tuple(sorted(notes, key=lambda n: n.start)))

    def remove(self, note: Note) -> "Tune":
        return replace(self, notes=tuple(n for n in self.notes if n != note))

    def note_at(self, step: int) -> Note | None:
        return next((n for n in self.notes if n.start <= step < n.end), None)


def key_name(key: int) -> str:
    octave, pitch = divmod(key, len(PITCHES))
    return f"{PITCHES[pitch]}{octave + LOW_OCTAVE}"


def _split(length: int) -> list[int]:
    sizes = []
    while length:
        sizes.append(next(s for s in LENGTHS if s <= length))
        length -= sizes[-1]
    return sizes


def write_notes(tune: Tune) -> list[str]:
    """The notes in the way that play_notes() wants them."""
    result, step = [], 0
    for note in tune.notes:
        result += [f"R/{LENGTHS[s]}" for s in _split(note.start - step)]
        parts = [f"{key_name(note.key)}/{LENGTHS[s]}" for s in _split(note.length)]
        # tied, so that it sounds like one note
        result += [f"{p}_" for p in parts[:-1]] + parts[-1:]
        step = note.end
    return result


def read_notes(texts: list[str], tempo: int = TEMPO) -> Tune | None:
    """Returns nothing if there is something that can't be drawn."""
    notes: list[Note] = []
    step, tied = 0, False
    sizes = {name: size for size, name in LENGTHS.items()}
    for text in texts:
        match = NOTE.fullmatch(text)
        if not match:
            return None
        rest, name, octave, length, dot, tie = match.groups()
        size = sizes.get(length + dot)
        if not size:
            return None
        if rest:
            if tied:
                return None
        else:
            name = FLATS.get(name, name)
            key = PITCHES.index(name) + 12 * (int(octave) - LOW_OCTAVE) if name in PITCHES else -1
            if not 0 <= key < KEYS:
                return None
            if tied and notes[-1].key == key:
                notes[-1] = replace(notes[-1], length=notes[-1].length + size)
            elif tied:
                return None
            else:
                notes.append(Note(step, size, key))
        tied = bool(tie)
        step += size
    if step > STEPS or not notes:
        return None
    return Tune(tuple(notes), tempo)


# in programs


@dataclass(frozen=True)
class Found:
    creation: Picture | Tune
    first_line: int
    last_line: int
    # if it is wrapped in Matrix(), which can do more than a list
    is_matrix: bool = False


def _number_in_call(source: str, function: str, name: str, argument: str) -> int | None:
    pattern = rf"\b{function}\(\s*{re.escape(name)}\s*,\s*(?:{argument}\s*=\s*)?(\d+)"
    match = re.search(pattern, source)
    return int(match[1]) if match else None


def _read_frame(value: object) -> Frame | None:
    is_right = isinstance(value, list) and len(value) == SIZE
    if is_right and all(
        isinstance(row, list) and len(row) == SIZE and all(isinstance(v, int | float) for v in row)
        for row in value
    ):
        return tuple(tuple(round(min(max(v, 0), FULL)) for v in row) for row in value)
    return None


def _without_matrix(node: ast.expr) -> tuple[object, bool]:
    """The value of a literal, that can have Matrix() around it or its parts."""
    was_matrix = False

    class Unwrap(ast.NodeTransformer):
        def visit_Call(self, call: ast.Call) -> ast.AST:
            nonlocal was_matrix
            if isinstance(call.func, ast.Name) and call.func.id == "Matrix" and len(call.args) == 1:
                was_matrix = True
                return self.visit(call.args[0])
            return call

    return ast.literal_eval(Unwrap().visit(node)), was_matrix


def find_creations(source: str) -> dict[str, Found]:
    """Pictures and tunes that a program defines. Raises SyntaxError."""
    result = {}
    for node in ast.parse(source).body:
        if not (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)):
            continue
        name = node.targets[0].id
        try:
            value, is_matrix = _without_matrix(node.value)
        except (*CODE_ERRORS, TypeError):
            continue
        creation = None
        if frame := _read_frame(value):
            creation = Picture((frame,))
        elif isinstance(value, list) and value:
            frames = [_read_frame(v) for v in value]
            if all(frames):
                creation = Picture(
                    tuple(frames), _number_in_call(source, "animate", name, "interval") or INTERVAL
                )
            elif all(isinstance(v, str) for v in value):
                tempo = _number_in_call(source, "play_notes", name, "tempo") or TEMPO
                creation = read_notes(value, tempo)
        if creation:
            result[name] = Found(creation, node.lineno, node.end_lineno, is_matrix)
    return result


def write_code(name: str, creation: Picture | Tune, is_matrix: bool = False) -> str:
    if isinstance(creation, Tune):
        lines, line = [], "   "
        for note in write_notes(creation):
            if len(line) + len(note) > 80:
                lines.append(line)
                line = "   "
            line += f' "{note}",'
        return "\n".join([f"{name} = [", *lines, line, "]"])

    def write_frame(frame: Frame, indent: str) -> list[str]:
        start, end = ("Matrix([", "])") if is_matrix else ("[", "]")
        rows = [f"{indent}    [{', '.join(map(str, row))}]," for row in frame]
        return [f"{indent}{start}", *rows, f"{indent}{end}"]

    if len(creation.frames) == 1:
        return f"{name} = " + "\n".join(write_frame(creation.frames[0], ""))
    lines = []
    for frame in creation.frames:
        if len(creation.frames) > MAX_TALL_FRAMES:
            code = json.dumps(frame)
            lines.append(f"    Matrix({code})," if is_matrix else f"    {code},")
            continue
        lines += write_frame(frame, "    ")
        lines[-1] += ","
    return "\n".join([f"{name} = [", *lines, "]"])


def write_call(name: str, creation: Picture | Tune) -> str:
    if isinstance(creation, Tune):
        return f"hub.speaker.play_notes({name}, tempo={creation.tempo})"
    if len(creation.frames) == 1:
        return f"hub.display.icon({name})"
    return f"hub.display.animate({name}, {creation.interval})"


def write_test(creation: Picture | Tune, hub: str) -> str:
    """A program that only shows or plays it."""
    call = write_call("TEST", creation)
    wait = 0
    if isinstance(creation, Picture):
        wait = max(5000, 3 * len(creation.frames) * creation.interval)
    return "\n".join(
        [
            f"from pybricks.hubs import {hub}",
            "from pybricks.tools import wait",
            f"hub = {hub}()",
            write_code("TEST", creation),
            call,
            f"wait({wait})",
            "",
        ]
    )


def put_in_program(source: str, name: str, creation: Picture | Tune) -> tuple[str, int]:
    """Replaces the one with this name, or adds it below the imports.

    Returns the new program and the line. Raises SyntaxError.
    """
    old = find_creations(source).get(name)
    code = write_code(name, creation, bool(old and old.is_matrix))
    text, line = put_code(source, (name,), code)
    return (_update_call(text, name, creation) if old else text), line


def put_code(source: str, names: tuple[str, ...], code: str) -> tuple[str, int]:
    """Puts code where these names are defined now, or else below the imports."""
    lines = source.split("\n")
    body = ast.parse(source).body
    old = []
    last_import = 0
    for i, node in enumerate(body):
        targets = [t.id for t in getattr(node, "targets", []) if isinstance(t, ast.Name)]
        is_text = i == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        if set(targets or [getattr(node, "name", "")]) & set(names):
            old.append((node.lineno - 1, node.end_lineno))
        elif is_text or isinstance(node, ast.Import | ast.ImportFrom):
            last_import = node.end_lineno
    new = code.split("\n")
    if not old:
        before = [""] if last_import else []
        has_space = last_import < len(lines) and not lines[last_import].strip()
        lines[last_import:last_import] = [*before, *new, *([] if has_space else [""])]
        return "\n".join(lines), last_import + len(before) + 1

    first, end = old[0]
    for start, stop in reversed(old[1:]):
        # with the empty lines above
        while start > end and not lines[start - 1].strip():
            start -= 1
        del lines[start:stop]
    # the comment above belongs to it
    if new[0].startswith("#") and first and lines[first - 1].startswith("# For pictures of "):
        first -= 1
    lines[first:end] = new
    return "\n".join(lines), first + 1


def used_names(source: str) -> set[str]:
    """Everything that a program defines or imports at the top. Raises SyntaxError."""
    names = set()
    for node in ast.parse(source).body:
        if isinstance(node, ast.Import | ast.ImportFrom):
            names.update((a.asname or a.name).partition(".")[0] for a in node.names)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        else:
            names.update(
                n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
            )
    return names


def free_name(name: str, used: set[str]) -> str:
    number = 2
    result = name
    while result in used:
        result = f"{name}_{number}"
        number += 1
    return result


def _update_call(source: str, name: str, creation: Picture | Tune) -> str:
    """The speed is not in the list, but where the program uses it."""
    if isinstance(creation, Tune):
        function, argument, number = "play_notes", "tempo", creation.tempo
    elif len(creation.frames) > 1:
        function, argument, number = "animate", "interval", creation.interval
    else:
        return source
    pattern = rf"(\b{function}\(\s*{re.escape(name)}\s*,\s*(?:{argument}\s*=\s*)?)\d+"
    return re.sub(pattern, rf"\g<1>{number}", source)


# examples


@cache
def built_in_icons() -> dict[str, Picture]:
    """The icons that come with Pybricks, from its documentation."""
    try:
        page = (VENDOR / "docs" / "parameters" / "icon.html").read_text("utf-8")
    except OSError:
        return {}
    result = {}
    for part in page.split('id="pybricks.parameters.Icon.')[1:]:
        name = part.partition('"')[0]
        lights = [FULL * (c == "🟨") for c in part if c in "⬜🟨"]
        if len(lights) == SIZE * SIZE:
            result[name] = Picture((tuple(tuple(lights[i : i + SIZE]) for i in range(0, 25, SIZE)),))
    return result


EXAMPLE_TUNES = {
    "ready": (["C5/16", "R/16", "G5/8"], 120),
    "done": (["C5/8", "E5/8", "G5/8", "C6/4"], 160),
    "problem": (["E4/8", "R/16", "E4/8", "R/16", "C4/2"], 140),
    "countdown": (["A4/8", "R/8", "R/4", "A4/8", "R/8", "R/4", "A4/8", "R/8", "R/4", "A5/2"], 120),
    "siren": (["A4/8", "D5/8"] * 4, 120),
}


def example_tune(name: str) -> Tune:
    notes, tempo = EXAMPLE_TUNES[name]
    return read_notes(notes, tempo)
