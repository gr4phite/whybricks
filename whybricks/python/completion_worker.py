"""Runs Pybricks' code completion in its own process.

Reads requests from stdin and writes results to stdout, one JSON object per
line. Usage: completion_worker.py <folder with pybricks_jedi>
"""

import json
import re
import sys
from collections.abc import Callable
from pathlib import Path

MAX_MEMORY = 700_000_000


def used_memory() -> int:
    """What this process uses, in bytes. 0 if this system does not tell."""
    if sys.platform == "linux":
        import os

        # ru_maxrss would start with the memory of the app, because that started this process
        with open("/proc/self/statm", encoding="ascii") as file:
            return int(file.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    try:
        import resource
    except ImportError:
        return 0
    used = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return used if sys.platform == "darwin" else used * 1024


def survive_damaged_cache() -> None:
    """The cache on the disk stays damaged if something stops this process while it writes a file."""
    import parso.cache

    load = parso.cache._load_from_file_system

    def load_or_parse(*args: object, **values: object) -> object:
        try:
            return load(*args, **values)
        except Exception:
            # parso reads the source again, and replaces the file
            return None

    parso.cache._load_from_file_system = load_or_parse


def find_modules(folders: list[str]) -> set[str]:
    modules = set()
    for folder in map(Path, folders):
        modules |= {p.stem for p in folder.glob("*.py")}
        for p in folder.glob("[!.]*/*.py"):
            modules |= {p.parent.name, f"{p.parent.name}.{p.stem}"}
    return modules


def find_definition(code: str, line: int, column: int) -> str:
    """Finds the file that something comes from, and the names it could have in the documentation."""
    import jedi

    script = jedi.Script(code)
    result = None
    for name in script.goto(line, column - 1, follow_imports=True):
        path = str(name.module_path) if name.module_path else None
        result = {"path": path, "line": name.line, "column": name.column, "names": [name.full_name]}
        break
    if result and result["path"]:
        # hub.imu.heading is documented as PrimeHub.imu.heading, but it is defined in another class
        text = code.splitlines()[line - 1]
        end = column - 1 + len(re.match(r"\w*", text[column - 1 :])[0])
        parts = list(re.finditer(r"\w+", re.search(r"[\w.]*$", text[:end])[0]))
        start = end - len(re.search(r"[\w.]*$", text[:end])[0])
        for i, part in enumerate(parts[:-1]):
            for owner in script.infer(line, start + part.start()):
                rest = [p[0] for p in parts[i + 1 :]]
                result["names"].append(".".join([owner.full_name or "", *rest]))
    return json.dumps(result)


def main() -> None:
    (package_folder,) = sys.argv[1:]
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    # results go to the real stdout, so nothing else may end up there
    output, sys.stdout = sys.stdout, sys.stderr
    sys.path.insert(0, package_folder)
    own_path = list(sys.path)

    def send(message: dict) -> None:
        output.write(json.dumps(message) + "\n")
        output.flush()

    import jedi.api.environment
    import jedi.api.project

    survive_damaged_cache()
    # Use this interpreter. Otherwise jedi goes looking for another one.
    environment = jedi.api.environment.InterpreterEnvironment()
    jedi.api.project.Project.get_environment = lambda self: environment

    import pybricks_jedi

    pybricks_jedi.initialize()
    pybricks_jedi.complete("from ", 1, 6)

    from whybricks.python import analysis

    index = analysis.Index(package_folder)
    hints = analysis.Hints()
    send({"ready": True})

    def on_position(function: Callable[[str, int, int], str]) -> Callable[[dict], object]:
        return lambda request: json.loads(function(request["code"], request["line"], request["column"]))

    functions = {
        "complete": lambda request: analysis.complete(request, index),
        "signature": on_position(pybricks_jedi.get_signatures),
        "definition": on_position(find_definition),
        "check": lambda request: analysis.check(request, index),
        "hints": hints.find,
        "describe": analysis.describe,
        "usages": lambda request: analysis.usages(request | {"sys_path": sys.path}),
    }
    for line in sys.stdin:
        request = json.loads(line)
        try:
            sys.path[:] = own_path + request["folders"]
            pybricks_jedi.update_user_modules(find_modules(request["folders"]))
            result = functions[request["kind"]](request)
        except (Exception, RecursionError) as e:
            print(f"{request['kind']} failed: {e!r}", file=sys.stderr)
            result = None
        send({"id": request["id"], "result": result})
        if used_memory() > MAX_MEMORY:
            # jedi remembers everything, so start over. The app starts another one.
            return


if __name__ == "__main__":
    main()
