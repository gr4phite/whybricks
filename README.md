<img src="assets/icon.svg" width="64" height="64" alt="">

# Whybricks

A native desktop editor for [Pybricks](https://pybricks.com) hubs. It covers
what [Pybricks Code](https://code.pybricks.com) does for Python programs, without a browser. There is no block
coding.

Whybricks is an independent project. It is not made or supported by the Pybricks team.

## Run

Needs Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv run scripts/fetch_assets.py   # once: firmware, docs, images and videos (86 MB)
uv run whybricks
```

*Settings → Add to applications menu* does what it says, on Linux.

## Projects and git

A project is a folder with `.py` files. New ones go in `Documents/Whybricks`, and the menu above the file list
opens any other folder. Set `WHYBRICKS_FILES` to put new projects somewhere else. A `.zip` made with *Backup all
files* in Pybricks Code can be imported.

Programs can import modules from their own folder and from the main folder of the project.

*Run* starts the open file. To always start the same one, right-click it in the file list and choose *Main program*.

If the project is a git repository, its branch is shown below the file list, with buttons to commit, pull and push.
This uses the `git` on your computer with your own settings. Merging conflicts is up to you, in a terminal.

## Graphs

Print names and numbers, and the graph button above the terminal shows them as lines:

```python
from pybricks.tools import StopWatch, wait

watch = StopWatch()
while True:
    print("time:", watch.time(), "target:", 300, "speed:", motor.speed())
    wait(20)
```

These are normal prints, so the program works the same in Pybricks Code. A line counts if it has nothing but names
and numbers. `time` is optional and in milliseconds. Without it, the graph uses the time when the numbers arrive,
which is less precise over Bluetooth. Scroll to zoom, drag to move and double-click to see everything again.

## Hubs

| | Bluetooth | USB | Install Pybricks | Restore LEGO firmware |
|---|---|---|---|---|
| Move, City, Technic | yes | – | Bluetooth | with the LEGO app |
| SPIKE Prime, Essential, Robot Inventor | yes | yes | USB | USB |
| EV3 | – | yes | USB | USB |

On Linux, USB needs access rules. The app offers to install them.

Developed and tested on Linux. Nothing is known to prevent it from working on macOS and Windows, but nobody has
tried yet.

If something is wrong with a connection, `uv run whybricks --debug` shows what happens.

## Develop

```sh
uv run pytest
```

The tests don't need a hub. `tests/fake_bluez.py` is a stand-in for the Linux Bluetooth service with a virtual
hub, which can also fail in the ways that real ones do. It needs `dbus-daemon`.

- `whybricks/hub`: protocol, Bluetooth, USB and firmware. Runs asyncio on its own thread (`runner.py`).
  `session.py` is what the user interface talks to.
- `whybricks/python`: compiling, and code completion in a separate process.
- `whybricks/files.py`, `whybricks/git.py`: the open project.
- `whybricks/telemetry.py`: finds the numbers for graphs in the output.
- `whybricks/ui`: Qt widgets. Colors are in `theme.py` and icons are drawn in `resources/icons.txt`.
- `whybricks/resources/en.json`: all texts.

To update the firmware or docs, change the versions in `scripts/fetch_assets.py` and
`whybricks/constants.py`, then run `scripts/fetch_assets.py --update-lock`.

## Credits

Images, docs, firmware and code completion come from [The Pybricks
Authors](https://github.com/pybricks) (MIT). Many of the texts started out as the ones in
its MIT-licensed source. Other licenses are listed in the app under *About → Licenses*. LEGO® is a trademark of the LEGO Group of companies which does not sponsor, authorize or endorse
this app.
