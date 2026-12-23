"""Adds and removes imports. This also works while the rest of a program is not finished."""

import re

Edit = tuple[int, int, str]


def _statements(text: str) -> list[tuple[int, int, str]]:
    """The imports at the top level: start, end and text of each one."""
    result = []
    for match in re.finditer(r"^(?:from|import)\b[^\n]*", text, re.M):
        start, end = match.span()
        code = match[0].partition("#")[0]
        if code.count("(") > code.count(")"):
            closing = text.find(")", end)
            if closing < 0:
                continue
            end = text.find("\n", closing)
            end = len(text) if end < 0 else end
        result.append((start, end, text[start:end]))
    return result


def _first_line(text: str) -> int:
    """Where imports go if there are none: after comments and the docstring."""
    position = 0
    pattern = re.compile(r"(?:[ \t]*#[^\n]*\n|[ \t]*\n)*(?:(\"\"\"|''')(?:.|\n)*?\1[^\n]*\n)?")
    if match := pattern.match(text):
        position = match.end()
        if not match[1]:
            # a comment without a docstring can belong to the code below it
            position = 0
    return position


def add_import(text: str, module: str, name: str) -> Edit | None:
    """What to change to import a name: start, end and the new text."""
    statements = _statements(text)
    for start, _, statement in statements:
        match = re.match(rf"from\s+{re.escape(module)}\s+import\s+", statement)
        if not match:
            continue
        rest = statement[match.end() :]
        if re.match(r"\*", rest) or re.search(rf"\b{re.escape(name)}\b", re.sub(r"#.*", "", rest)):
            return None
        if rest.startswith("("):
            closing = statement.rindex(")")
            before = statement[:closing].rstrip()
            place = start + len(before)
            comma = "" if before.endswith((",", "(")) else ","
            if "\n" in statement[match.end() : closing]:
                indent = re.search(r"\n([ \t]+)\S", statement)
                return place, place, f"{comma}\n{indent[1] if indent else '    '}{name},"
            return place, place, f"{comma}{' ' if comma else ''}{name}"
        code = re.sub(r"#.*", "", statement).rstrip()
        place = start + len(code)
        return place, place, f", {name}"
    line = f"from {module} import {name}"
    if statements:
        end = statements[-1][1]
        return end, end, f"\n{line}"
    place = _first_line(text)
    space = "" if not text[place:].strip() or text[place:].startswith("\n") else "\n"
    return place, place, f"{line}\n{space}"


def remove_import(text: str, name: str) -> Edit | None:
    """What to change to no longer import a name."""
    for start, end, statement in _statements(text):
        match = re.match(r"(from\s+\S+\s+import\s+|import\s+)(.*)", statement, re.S)
        if not match:
            continue
        items = [
            (m.start(), m.end(), m[2] or m[1].split(".")[-1])
            for m in re.finditer(
                r"([\w.]+)(?:[ \t]+as[ \t]+(\w+))?", re.sub(r"#.*", lambda c: " " * len(c[0]), match[2])
            )
        ]
        index = next((i for i, item in enumerate(items) if item[2] == name), None)
        if index is None:
            continue
        if len(items) == 1:
            return start, min(end + 1, len(text)), ""
        body = start + match.start(2)
        first, last, _ = items[index]
        if index + 1 < len(items):
            return body + first, body + items[index + 1][0], ""
        return body + items[index - 1][1], body + last, ""
    return None
