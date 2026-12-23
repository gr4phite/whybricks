"""Understands programs: mistakes, parameter names, documentation and where names are used.

This runs in the process for code completion, so that typing never has to wait
for it. Lines start at 1 and columns at 0, both in characters.
"""

import ast
import builtins
import difflib
import re
import time
from collections.abc import Iterator
from pathlib import Path

import jedi
import pybricks_jedi
from pyflakes import checker, messages

from whybricks.python.modules import CODE_ERRORS

MODULES = ("pybricks.hubs", "pybricks.pupdevices", "pybricks.ev3devices", "pybricks.nxtdevices",
           "pybricks.iodevices", "pybricks.parameters", "pybricks.robotics", "pybricks.tools",
           "pybricks.messaging", "umath", "urandom", "ustruct", "ujson", "usys", "uselect", "uio", "uerrno",
           "micropython")  # fmt: skip
# what people look for in the modules that a computer has
OTHER_MODULES = {
    "time": "Use wait() and StopWatch from pybricks.tools.",
    "asyncio": "Use multitask() and run_task() from pybricks.tools.",
    "threading": "Use multitask() and run_task() from pybricks.tools.",
}
# types with a few fixed values, which are good suggestions for a parameter
CHOICES = ("Port", "Direction", "Stop", "Color", "Button", "Side", "Axis", "Icon")
# at most this long in one go, because completion has to wait for it
HINT_TIME = 0.12
MAX_HINTS = 400

MODULE, FUNCTION, VARIABLE, CLASS = 8, 1, 4, 5


# names that can be imported


def _public_names(path: Path) -> dict[str, int]:
    """The names at the top of a file and what kind they are."""
    try:
        tree = ast.parse(path.read_text("utf-8-sig"))
    except (*CODE_ERRORS, OSError):
        return {}
    names = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            names[node.name] = FUNCTION
        elif isinstance(node, ast.ClassDef):
            names[node.name] = CLASS
        elif isinstance(node, ast.Assign | ast.AnnAssign):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name):
                    names[target.id] = VARIABLE
    return {n: kind for n, kind in names.items() if not n.startswith("_")}


class Index:
    """What can be imported, from Pybricks and from the project."""

    def __init__(self, package_folder: str):
        self.pybricks: dict[str, list[tuple[str, int]]] = {}
        self.choices: dict[str, list[str]] = {}
        self._files: dict[Path, tuple[float, dict[str, int]]] = {}
        root = Path(package_folder)
        for module in MODULES:
            path = root / (module.replace(".", "/") + ".py")
            path = path if path.exists() else path.with_suffix("") / "__init__.py"
            for name, kind in _public_names(path).items():
                # helpers for types, that the hub does not have
                if kind != VARIABLE or not module.startswith("pybricks."):
                    self.pybricks.setdefault(name, []).append((module, kind))
        self._read_choices(root / "pybricks" / "parameters.py")

    def _read_choices(self, path: Path) -> None:
        for node in ast.parse(path.read_text("utf-8")).body:
            if isinstance(node, ast.ClassDef) and node.name in CHOICES:
                targets = [
                    t
                    for n in node.body
                    if isinstance(n, ast.Assign | ast.AnnAssign)
                    for t in (n.targets if isinstance(n, ast.Assign) else [n.target])
                ]
                self.choices[node.name] = [
                    t.id for t in targets if isinstance(t, ast.Name) and not t.id.startswith("_")
                ]

    def project(self, folders: list[str]) -> dict[str, list[tuple[str, int]]]:
        """Files are only read again after they changed."""
        result: dict[str, list[tuple[str, int]]] = {}
        for folder in dict.fromkeys(folders):
            root = Path(folder)
            for path in (*root.glob("*.py"), *root.glob("[!.]*/*.py")):
                try:
                    changed = path.stat().st_mtime
                except OSError:
                    continue
                if self._files.get(path, (0,))[0] != changed:
                    self._files[path] = (changed, _public_names(path))
                module = ".".join(path.relative_to(root).with_suffix("").parts)
                for name, kind in self._files[path][1].items():
                    if (module, kind) not in result.setdefault(name, []):
                        result[name].append((module, kind))
        return result

    def find(self, name: str, folders: list[str]) -> list[str]:
        """The modules that have this name."""
        return [m for m, _ in self.pybricks.get(name, []) + self.project(folders).get(name, [])]


# completion


def _matches(prefix: str, name: str) -> bool:
    letters = iter(name.lower())
    return all(char in letters for char in prefix.lower())


def _choices_for(script: jedi.Script, line: int, column: int, index: Index) -> list[str]:
    """The names of the types that fit the parameter at the cursor."""
    for signature in script.get_signatures(line, column):
        if signature.index is not None and signature.index < len(signature.params):
            text = signature.params[signature.index].to_string().partition(":")[2].partition("=")[0]
            return [name for name in index.choices if re.search(rf"\b{name}\b", text)]
    return []


def complete(request: dict, index: Index) -> list[dict]:
    import json

    code, line, column = request["code"], request["line"], request["column"]
    items = json.loads(pybricks_jedi.complete(code, line, column))
    before = code.split("\n")[line - 1][: column - 1]
    prefix = re.search(r"\w*$", before)[0]
    start = before[: len(before) - len(prefix)]
    if start.rstrip().endswith(".") or re.match(r"\s*(from|import)\b", before):
        return items

    known = {item["label"] for item in items}
    imported = set(re.findall(r"\w+", " ".join(re.findall(r"^\s*(?:from|import)\b.*", code, re.M))))
    first = []
    script = jedi.Script(code)
    for name in _choices_for(script, line, column - 1, index):
        for value in index.choices[name]:
            text = f"{name}.{value}"
            item = {"label": text, "insertText": text, "kind": 14, "best": True}
            if name not in imported:
                item["module"] = "pybricks.parameters"
            first.append(item)
    more = []
    if prefix:
        everything = [index.pybricks, index.project(request["folders"])]
        for names in everything:
            for name, places in names.items():
                if name in known or name in imported or not _matches(prefix, name):
                    continue
                for module, kind in places:
                    if module != request.get("module"):
                        more.append({"label": name, "insertText": name, "kind": kind, "module": module})
    return first + items + more


# mistakes


class _Places:
    """Positions of ast count bytes."""

    def __init__(self, code: str):
        self.lines = code.split("\n")

    def column(self, line: int, column: int) -> int:
        if not 0 < line <= len(self.lines):
            return 0
        return len(self.lines[line - 1].encode()[:column].decode(errors="ignore"))


def _problem(kind: str, text: str, line: int, start: int, end: int, fixes: list[dict] | None = None) -> dict:
    return {"kind": kind, "text": text, "line": line, "start": start, "end": end, "fixes": fixes or []}


def _syntax_problem(error: SyntaxError, lines: list[str]) -> dict:
    line = min(max(error.lineno or 1, 1), len(lines))
    text = lines[line - 1]
    start = max(0, (error.offset or 1) - 1)
    same_line = error.end_lineno in (None, line)
    end = (error.end_offset or 0) - 1 if same_line and error.end_offset else len(text)
    if start >= len(text.rstrip()):
        # something is missing at the end
        start = max(0, len(text.rstrip()) - 1)
    message = error.msg[:1].upper() + error.msg[1:]
    return _problem("error", f"{message}.", line, start, max(end, start + 1))


def _defined_names(tree: ast.AST) -> set[str]:
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    names |= {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Import | ast.ImportFrom):
            names |= {a.asname or a.name.split(".")[0] for a in node.names}
    return names


def _undefined(name: str, line: int, start: int, tree: ast.AST, request: dict, index: Index) -> dict:
    fixes = [{"import": [module, name]} for module in index.find(name, request["folders"])]
    if not fixes:
        candidates = _defined_names(tree) | set(index.pybricks) | set(dir(builtins))
        lower = {c.lower(): c for c in sorted(candidates)}
        close = [lower[name.lower()]] if name.lower() in lower else []
        close += [c for c in difflib.get_close_matches(name, candidates, 3, 0.75) if c not in close]
        fixes = [{"replace": c} for c in close[:3] if c != name]
    return _problem("error", f"{name} is not defined.", line, start, start + len(name), fixes)


def _imports(tree: ast.AST, places: _Places, user_modules: set[str]) -> Iterator[dict]:
    """Modules that hubs don't have."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [(a.name, a.lineno, a.col_offset) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = [(node.module, node.lineno, node.col_offset + len("from "))]
        else:
            continue
        for name, line, column in names:
            root = name.split(".")[0]
            known = {m.split(".")[0] for m in pybricks_jedi.PYBRICKS_CODE_PACKAGES}
            is_known = name in pybricks_jedi.PYBRICKS_CODE_PACKAGES or root in user_modules
            if isinstance(node, ast.Import) and "." in name and name in user_modules:
                start = places.column(line, column)
                text = f"Hubs can't import from a folder like this. Use: from {name} import …"
                yield _problem("error", text, line, start, start + len(name))
                continue
            # hubs can have these without the u as well
            if is_known or f"u{name}" in pybricks_jedi.PYBRICKS_CODE_PACKAGES:
                continue
            what = name if root in known else root
            text = f"Hubs have no module {what}. {OTHER_MODULES.get(root, '')}".strip()
            start = places.column(line, column)
            yield _problem("error", text, line, start, start + len(name))


# these make code look different from what it does (CVE-2021-42574)
HIDDEN = re.compile("[\u202a-\u202e\u2066-\u2069\u200b-\u200f\u2060\ufeff]")


def _hidden_letters(lines: list[str]) -> list[dict]:
    text = "There is an invisible character here. It can make code look different from what it does."
    return [
        _problem("warning", text, i, m.start(), m.end())
        for i, line in enumerate(lines, 1)
        for m in HIDDEN.finditer(line)
    ]


def check(request: dict, index: Index) -> list[dict]:
    code = request["code"]
    places = _Places(code)
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [_syntax_problem(e, places.lines)]
    except CODE_ERRORS:
        return []

    problems = _hidden_letters(places.lines) + list(_imports(tree, places, pybricks_jedi.user_modules))
    bad_imports = {p["line"] for p in problems}
    for message in checker.Checker(tree).messages:
        line, start = message.lineno, places.column(message.lineno, message.col)
        arguments = message.message_args
        match message:
            case messages.UndefinedName() | messages.UndefinedLocal():
                name = arguments[0]
                problems.append(_undefined(name, line, start, tree, request, index))
            case messages.UnusedImport():
                if line in bad_imports:
                    continue
                name = arguments[0]
                short = re.split(r"[. ]", name)[-1]
                # the message is about the whole statement
                for number in range(line, min(line + 60, len(places.lines)) + 1):
                    found = re.search(rf"\b{re.escape(short)}\b(?!.*\bimport\b)", places.lines[number - 1])
                    if found:
                        text = f"{short} is not used."
                        fix = [{"unimport": short}]
                        problems.append(_problem("unused", text, number, *found.span(), fix))
                        break
            case messages.UnusedVariable():
                name = arguments[0]
                problems.append(_problem("unused", f"{name} is not used.", line, start, start + len(name)))
            case messages.ImportStarUsed() | messages.ImportStarUsage() | messages.UnusedAnnotation():
                pass
            case messages.RedefinedWhileUnused():
                name = arguments[0]
                text = f"This replaces {name} from line {arguments[1].lineno}, which was not used."
                line_text = places.lines[line - 1]
                found = re.search(rf"\b{re.escape(name.split('.')[-1])}\b", line_text[start:])
                span = (start + found.start(), start + found.end()) if found else (start, len(line_text))
                problems.append(_problem("warning", text, line, *span))
            case _:
                text = message.message % arguments
                end = len(places.lines[line - 1].rstrip())
                text = f"{text[:1].upper()}{text[1:]}."
                problems.append(_problem("warning", text, line, start, max(end, start + 1)))
    return sorted(problems, key=lambda p: (p["line"], p["start"]))[:200]


# names of parameters


class Hints:
    """Finds the names of parameters for values that don't say what they are."""

    def __init__(self) -> None:
        self._known: dict[str, list[str] | None] = {}
        self._definitions: list[str] = []

    def find(self, request: dict) -> dict:
        """Returns what it found so far, and if there is more to do."""
        code = request["code"]
        try:
            tree = ast.parse(code)
        except CODE_ERRORS:
            return {"hints": None, "more": False}
        # these decide what a name is, so everything has to be looked up again
        definitions = re.findall(r"^.*(?:=|\bimport\b|\bdef\b|\bclass\b).*$", code, re.M)
        if definitions != self._definitions or len(self._known) > 2000:
            self._known, self._definitions = {}, definitions

        places = _Places(code)
        script = None
        deadline = time.monotonic() + HINT_TIME
        hints, more = [], False
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or len(hints) >= MAX_HINTS:
                continue
            values = [(i, a) for i, a in enumerate(call.args) if _is_literal(a)]
            if not values or any(isinstance(a, ast.Starred) for a in call.args):
                continue
            callee = ast.unparse(call.func)
            if callee not in self._known:
                if time.monotonic() > deadline:
                    more = True
                    continue
                script = script or jedi.Script(code)
                self._known[callee] = _parameter_names(script, call, places)
            names = self._known[callee]
            if not names:
                continue
            for i, value in values:
                if i < len(names) and names[i]:
                    hints.append([value.lineno, places.column(value.lineno, value.col_offset), names[i]])
        return {"hints": hints, "more": more}


def _is_literal(node: ast.expr) -> bool:
    if isinstance(node, ast.UnaryOp):
        node = node.operand
    return isinstance(node, ast.Constant | ast.List | ast.Tuple | ast.Dict)


def _parameter_names(script: jedi.Script, call: ast.Call, places: _Places) -> list[str] | None:
    first = call.args[0]
    signatures = script.get_signatures(first.lineno, places.column(first.lineno, first.col_offset))
    if not signatures or signatures[0].module_name == "builtins":
        return None
    names = []
    for parameter in signatures[0].params:
        kind = parameter.kind.name
        if kind not in ("POSITIONAL_ONLY", "POSITIONAL_OR_KEYWORD"):
            break
        names.append(parameter.name.strip("_"))
    # with only one, the name of the function says enough
    return names if len(names) > 1 else None


# documentation and names


def describe(request: dict) -> dict | None:
    """What to show for the thing under the mouse."""
    script = jedi.Script(request["code"])
    line, column = request["line"], request["column"] - 1
    names = script.help(line, column) or script.infer(line, column)
    for name in names:
        if name.type == "keyword" or not name.name:
            continue
        signatures = name.get_signatures()
        title = signatures[0].to_string() if signatures else name.description
        docs = pybricks_jedi._parse_docstring(pybricks_jedi._get_docstring(name))[0]["value"]
        if not docs and name.type in ("statement", "param", "instance"):
            types = [t.name for t in name.infer()]
            title = f"{name.name}: {types[0]}" if types else name.name
        return {"title": title, "docs": docs}
    return None


def usages(request: dict) -> dict:
    """All places in the project that use the thing at the cursor."""
    folder = Path(request["folder"])
    path = folder / request["path"]
    project = jedi.Project(folder, sys_path=list(request["sys_path"]), smart_sys_path=False)
    script = jedi.Script(request["code"], path=path, project=project)
    line, column = request["line"], request["column"] - 1
    places, is_own = [], False
    for name in script.get_references(line, column, include_builtins=False):
        try:
            file = Path(name.module_path).relative_to(folder).as_posix()
        except (TypeError, ValueError):
            continue
        is_own = is_own or name.is_definition()
        places.append([file, name.line, name.column, len(name.name)])
    # something of Pybricks can be used here, but not get another name
    definitions = script.goto(line, column, follow_imports=True)
    is_own = is_own and all(
        d.module_path and folder in Path(d.module_path).parents for d in definitions if d.module_path
    )
    is_own = is_own and not any(d.module_path is None and d.in_builtin_module() for d in definitions)
    return {"places": sorted(places), "can_rename": is_own}
