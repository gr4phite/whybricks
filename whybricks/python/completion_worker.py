"""Runs Pybricks' code completion in its own process.

Reads requests from stdin and writes results to stdout, one JSON object per
line. Usage: completion_worker.py <folder with pybricks_jedi> <user folder>
"""

import json
import sys
from pathlib import Path


def main() -> None:
    package_folder, user_folder = sys.argv[1:]
    # results go to the real stdout, so nothing else may end up there
    output, sys.stdout = sys.stdout, sys.stderr
    sys.path.insert(0, package_folder)
    sys.path.append(user_folder)

    def send(message: dict) -> None:
        output.write(json.dumps(message) + "\n")
        output.flush()

    import jedi.api.environment
    import jedi.api.project

    # Use this interpreter. Otherwise jedi goes looking for another one.
    environment = jedi.api.environment.InterpreterEnvironment()
    jedi.api.project.Project.get_environment = lambda self: environment

    import pybricks_jedi

    pybricks_jedi.initialize()
    pybricks_jedi.complete("from ", 1, 6)
    send({"ready": True})

    functions = {"complete": pybricks_jedi.complete, "signature": pybricks_jedi.get_signatures}
    for line in sys.stdin:
        request = json.loads(line)
        try:
            pybricks_jedi.update_user_modules({p.stem for p in Path(user_folder).glob("*.py")})
            function = functions[request["kind"]]
            result = json.loads(function(request["code"], request["line"], request["column"]))
        except Exception as e:
            print(f"{request['kind']} failed: {e!r}", file=sys.stderr)
            result = None
        send({"id": request["id"], "result": result})


if __name__ == "__main__":
    main()
