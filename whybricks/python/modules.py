"""File name rules, imports and compiling."""

import ast
import re
import struct
from collections.abc import Callable
from enum import Enum, auto
from pathlib import PurePosixPath

import mpy_cross_v5
import mpy_cross_v6

EXTENSION = ".py"
# what reading a program can raise, also if it is made to be difficult
CODE_ERRORS = (SyntaxError, ValueError, RecursionError, MemoryError)


class FileNameValidation(Enum):
    OK = auto()
    EMPTY = auto()
    HAS_SPACES = auto()
    HAS_EXTENSION = auto()
    INVALID_FIRST_CHARACTER = auto()
    INVALID_CHARACTERS = auto()
    ALREADY_EXISTS = auto()


def validate_file_name(name: str, existing: list[str]) -> FileNameValidation:
    """Checks a file name without its extension."""
    if name + EXTENSION in existing:
        return FileNameValidation.ALREADY_EXISTS
    if not name:
        return FileNameValidation.EMPTY
    if re.search(r"\s", name):
        return FileNameValidation.HAS_SPACES
    if name.endswith(EXTENSION):
        return FileNameValidation.HAS_EXTENSION
    if not re.match(r"[a-zA-Z_]", name):
        return FileNameValidation.INVALID_FIRST_CHARACTER
    if not re.fullmatch(r"[a-zA-Z0-9_]+", name):
        return FileNameValidation.INVALID_CHARACTERS
    return FileNameValidation.OK


class CompileError(Exception):
    @property
    def location(self) -> tuple[str, int] | None:
        """File name and line number of the error, if known."""
        # the last match is where the error is, others are where it came from
        matches = re.findall(r'^  File "(.*)", line (\d+)', str(self), re.MULTILINE)
        return (matches[-1][0], int(matches[-1][1])) if matches else None


def find_imported_modules(script: str) -> list[str]:
    """Lists imported modules, or nothing if the script has syntax errors."""
    try:
        tree = ast.parse(script)
    except CODE_ERRORS:
        return []

    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            modules.append(node.module)
    return list(dict.fromkeys(modules))


def compile_mpy(file_name: str, script: str, abi: int = 6) -> bytes:
    if abi == 5:
        proc, mpy = mpy_cross_v5.mpy_cross_compile(file_name, script, no_unicode=True)
    else:
        proc, mpy = mpy_cross_v6.mpy_cross_compile(file_name, script)
    if mpy is None:
        # source is piped, so mpy-cross does not know the real file name
        error = proc.stderr.decode(errors="replace").strip()
        raise CompileError(error.replace('File "<stdin>"', f'File "{file_name}"'))
    return mpy


def find_modules(
    path: str, script: str, read_file: Callable[[str], str | None], main_name: str = ""
) -> dict[str, tuple[str, str]]:
    """Finds a program and all user modules that it imports, as their path and contents.

    Modules can be next to the program or in the main folder of the project.
    """
    main_name = main_name or PurePosixPath(path).stem
    folders = dict.fromkeys([PurePosixPath(path).parent, PurePosixPath()])
    files = {main_name: (path, script)}
    checked = {main_name}
    unchecked = [script]

    while unchecked:
        for module in find_imported_modules(unchecked.pop(0)):
            if module in checked:
                continue
            checked.add(module)
            for folder in folders:
                module_path = str(folder / (module.replace(".", "/") + EXTENSION))
                contents = read_file(module_path)
                if contents is not None:
                    files[module] = (module_path, contents)
                    unchecked.append(contents)
                    break
    return files


def compile_multi_mpy(
    path: str, script: str, read_file: Callable[[str], str | None], legacy_main: bool = False
) -> bytes:
    """Compiles a program and all user modules that it imports.

    Each one is encoded as its size, zero-terminated name and .mpy data.
    """
    blob = b""
    for module, (module_path, contents) in find_modules(
        path, script, read_file, "__main__" if legacy_main else ""
    ).items():
        mpy = compile_mpy(module_path, contents)
        blob += struct.pack("<I", len(mpy)) + module.encode() + b"\0" + mpy
    return blob
