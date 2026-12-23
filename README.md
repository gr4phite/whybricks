<img src="assets/icon.svg" width="64" height="64" alt="">

# Whybricks

A Python editor for [World Robot Olympiad](https://wro-association.org) teams that use
[Pybricks](https://pybricks.com). It has a field that shows where the robot is, a match clock, the rules, route
planning and numbers that you can change while the robot drives. It also does everything that
[Pybricks Code](https://code.pybricks.com) does for Python programs, as a desktop app that works offline. There is no
block coding.

Your programs stay normal Pybricks programs, which also run from Pybricks Code.

Whybricks is an independent project. It is not made or supported by the Pybricks team or the World Robot Olympiad
Association.

![A program with its parameters on the left, and a route on the field of RoboSports Double Tennis](assets/screenshot.png)

## Run

Needs Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv run scripts/fetch_assets.py   # once: firmware, docs, images and videos (86 MB)
uv run whybricks
```

*Settings → Add to applications menu* does what it says, on Linux.

## World Robot Olympiad

The field button above the terminal opens a field with a match clock, for RoboSports Double Tennis and RoboMission.

**Position.** The field shows where the robot thinks it is. Print its position in mm, with the heading in degrees:

```python
print("x:", x, "y:", y, "heading:", hub.imu.heading())
```

If your program doesn't keep track of its position, print this and Whybricks works it out:

```python
print("distance:", drive_base.distance(), "heading:", hub.imu.heading())
```

Other things show up too, such as `print("ball x:", 300, "ball y:", -50)`. Drag the robot to where it starts, and
scroll over it or right-click it to turn it. If it starts backwards or sideways and your program calls
`reset_heading()` for that, enter the same number under *Robot and start position*. With the graph open, point at a
moment there to see where the robot was.

**Routes.** The route button lets you click the places to drive to. Below the field, it says what the robot has to do,
in words, so that you can use your own functions for it:

```
drive forward 570 mm
turn 90°
drive forward 560 mm
```

*Copy* puts this on the clipboard. *Add as comments* writes it in the program, above the cursor, and *Open* shows such a
route on the field again. Turns are relative, and to the left is negative. With *Compass turns*, it says the direction on the field instead,
such as `turn to 90°`. The options of the field have a choice
between mm and cm. That is only for what the field shows, so programs still print positions in mm.

**Clock.** It starts with the program, or when the program prints `start` on its own line, for example after waiting
for a button. RoboMission takes 2:00. For Double Tennis, the dice button draws the balls and a time from 1:00 to 2:00.
The robot goes on when the time is up, unless you turn on *Stop the robot when the time is up*.

**Scores.** These are in `runs.csv` in the project, and the missions are in `missions.txt`.

**Rules.** The menu above the documentation has the rules of the newest season. They are downloaded from WRO the first
time and work offline after that, as do the RoboMission mats.

All of this is for practice. RoboMission doesn't allow Bluetooth during a round, and in RoboSports the robots may only
talk to each other.

## Parameters

The *Parameters* button lists the numbers at the top of your program that have a name in capitals, such as
`KP = 2.5`. Change them there, and a running program gets the new values the next time it calls `wait()`. *Save in
program* writes them to the file.

To choose which numbers are listed, name them in a comment. The rest is left out, and names don't have to be in
capitals then:

```python
#@param SPEED, kp
SPEED = 300
kp = 2.5
WHEEL = 56
```

A `#@param` without names, behind a number, does the same for that number. For numbers in an imported file, put the
comment in that file.

Comments do nothing in Pybricks Code, so the program works the same there, and your files stay as they are. Only the
copy that goes to the hub gets the code that listens for new values. That happens while the panel is open, or while
there are changes that you have not saved in the program. Before a competition, save or undo them, close the panel and
run the program once more.

It doesn't work for programs that read input themselves, or on the Move Hub. A value that is only used once, for
example in `drive_base.settings(SPEED)` before the loop, has no effect until the next run.

## Editor

It suggests names while you type, also ones that are not imported yet, and adds the import. In `Motor(`, the ports come
first. Names of parameters are shown in front of their values, and mistakes are underlined a second after you stop
typing. Both can be turned off in the settings.

| | |
|---|---|
| Shift twice, or Ctrl+P | Search files, functions and commands |
| Alt+Enter | Fix the problem at the cursor, for example a missing import |
| F2 | Go to the next problem |
| Ctrl+click, or F12 | Go to where something is defined, or its documentation |
| Ctrl+Q, or point at it | Show the documentation here |
| Alt+F7 | Find usages |
| Shift+F6 | Rename in all files |
| Ctrl+F12, Ctrl+E | Functions in this file, recent files |

After an expression, `.print`, `.if`, `.while` and `.for` put it in a statement. `loop`, `repeat` and `position` are
short for some common lines.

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

## Camera mapping

This works out which place on the field each pixel of a camera shows. In the options of the field, choose *Camera
mapping*, open a picture from the camera, and click at least
four points in it that you can also find on the field. You can also split the picture into columns, to see which part of
the field each one covers. *Save in program* adds `camera_to_field(u, v)` and `camera_column(u)`.

It only holds for things on the ground, and a lens that bends straight lines makes it less precise.

## Test programs

*Settings → Tools → Test programs* has programs that you can run without changing your project: a port scanner, a motor
tester, calibration of the wheels and of color sensors, a scanner for the Bluetooth channels of other hubs, and a check
of the battery and gyro.

## Pixel art and melodies

Both are under *Settings → Tools*. They become lists in your program that work
in Pybricks Code too, and you can open them again to change them.

## Projects and git

A project is a folder with `.py` files. New ones go in `Documents/Whybricks`, and the menu above the file list
opens any other folder. Set `WHYBRICKS_FILES` to put new projects somewhere else. A `.zip` made with *Backup all
files* in Pybricks Code can be imported.

Programs can import modules from their own folder and from the main folder of the project.

*Run* starts the open file. To always start the same one, right-click it in the file list and choose *Main program*.

If the project is a git repository, its branch is shown below the file list, with buttons to commit, pull and push.
This uses the `git` on your computer with your own settings. Merging conflicts is up to you, in a terminal.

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
hub, which can also fail in the ways that real ones do. It needs `dbus-daemon`. `tests/test_virtual_hub.py` runs programs
with the real firmware and simulated motors, if you build that first. It says how.

- `whybricks/hub`: protocol, Bluetooth, USB and firmware. Runs asyncio on its own thread (`runner.py`).
  `session.py` is what the user interface talks to.
- `whybricks/python`: compiling, parameters, and code completion in a separate process.
- `whybricks/files.py`, `whybricks/git.py`: the open project.
- `whybricks/telemetry.py`: finds the numbers for graphs in the output.
- `whybricks/track.py`, `whybricks/route.py`, `whybricks/wro.py`, `whybricks/rules.py`, `whybricks/camera.py`: the tools for WRO.
- `whybricks/creations.py`: pictures and melodies as code.
- `whybricks/ui`: Qt widgets. Colors are in `theme.py` and icons are drawn in `resources/icons.txt`.
- `whybricks/resources/en.json`: all texts.

To update the firmware or docs, change the versions in `scripts/fetch_assets.py`, and that of the firmware also in
`whybricks/constants.py`. Then run `scripts/fetch_assets.py --update-lock`.

## License and credits

Whybricks has the [MIT license](LICENSE).

Images, docs, firmware and code completion come from [The Pybricks Authors](https://github.com/pybricks) (MIT). They
are downloaded and not part of this repository. Many of the texts started out as the ones in the MIT-licensed source of
Pybricks Code, see [THIRD_PARTY.md](THIRD_PARTY.md). Other licenses are listed in the app under *About → Licenses*.

LEGO® is a trademark of the LEGO Group of companies which does not sponsor, authorize or endorse this app. World Robot
Olympiad is a trademark of the World Robot Olympiad Association Ltd., which has nothing to do with this app either.
