# Whybricks, for whoever works on the code

A desktop editor for [Pybricks](https://pybricks.com) programs, for World Robot Olympiad (WRO) teams. Python and Qt
(PySide6), Python only, no blocks. It reimplements Pybricks Code from scratch. The firmware, compiler, docs and code
completion are the real ones from Pybricks. [README.md](README.md) says what it does, and
[the guide](whybricks/resources/guide.md) how people use it. `CLAUDE.md` is a link to this file.

## Commands

```sh
uv run scripts/fetch_assets.py               # once, downloads whybricks/resources/vendor
uv run whybricks                             # --debug logs everything, also Bluetooth
uv run pytest                                # everything, 13 minutes
uv run pytest tests/test_route.py -k compass # what you need while working
uvx ruff@0.17.8 check .                      # the version that CI uses
uvx ruff@0.17.8 format whybricks             # on Python files that you changed
uv run python -m whybricks --smoke-test      # starts the real window without a screen, and checks the parts
uv run --extra mcp whybricks-mcp <folder>    # the MCP server, on stdin and stdout
uv run scripts/make_screenshots.py           # the two pictures in the README
```

Without a screen, set `QT_QPA_PLATFORM=offscreen`. The tests do that themselves.

## What the owner wants

- **Simple and consistent.** Look for an existing widget, word or pattern first. A feature needs a reason, and one place in
  the interface. Things that surprise people, such as stopping the robot when the time is up, are off by default.
- **Light.** No new dependency in the app without a good reason. Slow imports (web view, multimedia, PDF) happen where they
  are used.
- **Texts sound like a person wrote them.** Short, concrete, no marketing, no "seamlessly", no em dashes. This counts for the
  app, the README, the guide and commit messages. The README is a bit dry and funny, the app isn't.
- **It has to survive real life.** Wrong clicks, no internet, damaged files, a hub that turns off, a session of many hours. An
  error is shown and logged, and never ends the app or loses work.
- **Programs stay normal Pybricks programs.** Nothing to import from Whybricks. Things that the app needs to know are plain
  code or comments, and also make sense in other editors.
- **Conventional commits,** such as `fix(ui): …`. Say what changes for people. Update the README and the guide together with
  a feature.

## Where things are

| Where | What |
|---|---|
| `app.py`, `crash.py` | Start, smoke test, logs, unexpected errors, when to collect garbage |
| `hub/session.py` | State of the connection and the program. The only thing in `hub` that the interface talks to |
| `hub/ble.py`, `usb.py`, `transport.py` | The two connections, with the same methods |
| `hub/guard.py` | A lock for each hub, and a small process that lets go of the hub if the app dies (Linux) |
| `hub/protocol.py`, `firmware.py`, `flash*.py` | The Pybricks protocol, and installing firmware |
| `hub/runner.py` | asyncio on its own thread. `UiCaller` goes back to the thread of the interface |
| `python/completion.py`, `completion_worker.py`, `analysis.py` | jedi and pyflakes in another process, with JSON lines |
| `python/modules.py` | Compiling, and which files a program imports |
| `python/parameters.py` | Changing numbers while a program runs |
| `telemetry.py`, `track.py` | Numbers in what a program prints, and where the robot thinks it is |
| `wro.py`, `rules.py` | Games, clock, scores, units, positions, and downloads from WRO |
| `route.py`, `robot.py` | Routes as pseudo code, robots, and the space that they need |
| `camera.py`, `creations.py` | Camera mapping, pixel art and melodies, all as code in the program |
| `files.py`, `git.py`, `settings.py` | The project, git, and reading settings that could be damaged |
| `mcp_server.py` | Tools for AI assistants |
| `ui/main_window.py` | Connects everything. Panels have signals and don't know each other |
| `ui/field.py`, `route_panel.py`, `wro_dialogs.py` | The field, planning and dialogs around it |
| `ui/editor*.py`, `insight.py`, `highlighter.py` | The editor |
| `ui/creation_dialogs.py`, `video.py` | Pixel art, melodies, and videos as pixel art |
| `ui/widgets.py`, `theme.py`, `paint.py` | Shared widgets, colors and icons, painting that survives errors |
| `resources/en.json` | Every text, sorted by key. `resources/icons.txt` has the icons as pixels |
| `resources/programs/` | The test programs that run on the hub |

## Rules that are easy to break

**Threads.** Widgets only on the main thread, Bluetooth and USB only on the thread of `AsyncRunner`. Use
`runner.submit()` to go there and `UiCaller` to come back. Slow work goes to `runner.in_thread()`.

Don't leave a `QObject` with a timer, file watcher or process to the garbage collector, which works on any thread. Delete it
on the main thread, like `delete_now()` in `mcp_server.py`. `crash.GarbageCollector` does it for everything else.

**Painting.** Put `@paints` on every `paintEvent`. An error with an open painter crashes Qt.

**Texts.** Always `tr("key")`. Labels are plain text. HTML needs `label(…, rich=True)`, with `escape()` around everything that
comes from a file, a hub or a person.

**Files.** Files of the project go through `FileStorage`, which stays inside the project and writes in one go. Data files
(`robots.json`, `camera.json`, `runs.csv`, `missions.txt`) raise `ValueError` if they are wrong, and are never overwritten
because of that.

**Settings.** Read them with `settings.py`. People change them by hand, and versions differ.

**Units and angles.** In code, lengths are in mm and count from the top left corner of the field, with y down. 0° points
right and clockwise is positive. A robot's position is the middle between its driven wheels. Programs can use cm or another
origin: `to_field()` and `from_field()` convert. `distance` is always mm.

**Untrusted things.** A project can come from anybody. Its code is parsed and never run on the computer. git runs only after
the user trusts the project, if it has commands of its own. Downloads need https, a limit and a hash.

## The connection

- `HubSession` has a `link` (is there a connection) and a `runtime` (what the hub does). `LOADING`, `STARTING_REPL` and
  `STOPPING` end only when the app is done, whatever the hub says.
- The hub never repeats a status. After a command, `_settle_timer` decides that nothing more will come.
- Everything that waits for a hub has a timeout, and `_guard()` ends it as soon as the hub is gone.
- **On Linux, BlueZ keeps the hub if the app dies.** `guard.py` disconnects it then, and also if the app says nothing for a
  minute. A lock per hub stops two apps from taking it from each other. A lock of a dead process doesn't count.
- If the hub is quiet, the session asks it something every 5 seconds. After two times without an answer, it disconnects.
- After losing the hub without a reason, the session connects again by itself, up to 3 times a minute.
- If the interface freezes for 45 seconds, the thread of the connection lets go of the hub.

## Pybricks facts that cost time

- Old firmware speaks other versions of the protocol: see the `legacy_…` properties in `protocol.py`.
- `from lib.arm import lift` works on the hub, `import lib.arm` doesn't.
- `display.animate()` takes 2 to 255 pictures. The hub corrects the brightness for eyes, so gray values go in as they are.
- The hub's buffer for input is small. It answers "busy" until the program reads.
- `straight()` blocks without `wait=False`, so a loop that prints doesn't run meanwhile.

## The MCP server

It is its own process with its own connection, and doesn't talk to the app. Nothing may print to stdout. All tools are
async, because Qt and asyncio share the main thread, and `wait_for()` lets Qt work. `run_program` connects, runs, stops and
disconnects. It must never leave a robot driving: not after its time, a cancelled call, a client that disappears or SIGTERM.
The tests check each of these. `mcp` is an extra (`--extra mcp`) and not in the packaged app.

## Tests

- `tests/fake_bluez.py` is a Bluetooth service on its own D-Bus, with hubs that fail on request (see "faults" in `FakeHub`).
  Needs `dbus-daemon`, so these tests skip themselves on Windows and macOS.
- `tests/test_virtual_hub.py` runs programs on the real firmware with simulated motors, if `PYBRICKS_VIRTUALHUB` is set. The
  file says how to build it. Use it for anything that generates code.
- `wait_until()` instead of sleeping. After an action, wait for the state to change before you wait for the next one.
- `test_flow.py` has the unhappy paths, `test_hostile.py` damaged and evil data, `test_guide.py` the code in the guide.
- Test windows stay alive on purpose (`conftest.py`). Deleting them in the middle of other tests crashes Qt.
- For visual changes, look at screenshots of the light and the dark theme, and of a small window.
- Nobody tested a real hub on Windows or macOS. Don't claim that it works.

## CI and packages

- `test.yml` runs the tests on Ubuntu, Windows and Intel macOS, and looks for vulnerable packages. macOS takes over 20
  minutes and is slow, which finds races.
- `build.yml` makes the apps with PyInstaller (`packaging/whybricks.spec`). There are two programs in it: the app, and
  `whybricks-worker` for code completion and, with `--guard`, for `guard.py`. A packaged app has no Python, so check
  `IS_PACKAGED` before you start one. Try a local build after you add an import that happens late.
- There is no build for Apple silicon, because GitHub never gave this repository such a machine.
- LEGO's firmware may not be in a build. Only LEGO and Pybricks may share it.
- Actions are pinned to a commit. New firmware or docs: see "Hacking on it" in the README.
