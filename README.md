<img src="assets/icon.svg" width="64" height="64" alt="">

# Whybricks

An unofficial reimplementation of [Pybricks Code](https://code.pybricks.com) as a desktop app, for
[World Robot Olympiad](https://wro-association.org) teams.

## TL;DR

```sh
git clone https://github.com/gr4phite/whybricks.git
cd whybricks
uv run scripts/fetch_assets.py   # once: firmware, docs, images and videos (86 MB)
uv run whybricks
```

You need Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

Don't want either? GitHub builds the app for Linux, Windows and macOS after every change. Open the latest
[build](https://github.com/gr4phite/whybricks/actions/workflows/build.yml?query=is%3Asuccess+branch%3Amain), sign in, and
the downloads are at the bottom. They aren't signed, so Windows and macOS will be dramatic about it. LEGO's own firmware
isn't in there either, because only LEGO and Pybricks may share it. To restore that, run the app from source. The Mac
build is for Intel, and needs Rosetta on newer ones.

It's made and used on Linux. On Windows and macOS, GitHub runs the tests, but nobody has connected a real hub yet. You
could be the first.

![A program with its parameters on the left, and a route on the field of RoboSports Double Tennis](assets/screenshot.png)

## What is this

Pybricks Code, written again from scratch, in Python and Qt instead of for the browser. It's not a fork, and not a wrapper
around the website. It does the same things for Python: write, compile, download, run, install the firmware. And it adds
the things you want at 11 pm the week before a competition: a field that shows where the robot *thinks* it is, a match
clock, live tuning, and the rules, for when someone on the team is sure they remember them.

What isn't reimplemented is [Pybricks](https://pybricks.com) itself. The firmware on the hub, the compiler and the
documentation are the real ones.

No blocks. If you want blocks, Pybricks Code has very good ones.

Your programs stay normal Pybricks programs. Nothing to import, no lock-in. If you get bored of this, open the same
files in Pybricks Code and carry on.

> This is a hobby project, and not the official app. That one is [Pybricks Code](https://code.pybricks.com). The Pybricks
> team didn't make this one, WRO didn't bless it, and LEGO has no idea it exists.

**New here?** [How to use Whybricks](whybricks/resources/guide.md) goes through everything step by step: graphs, the field,
tuning, routes. It's also in the app, under *Documentation*.

## The field

It's the button that looks like a tennis court. Double Tennis is drawn to the sizes in the rulebook, and the RoboMission
mats are downloaded from WRO.

### Where the robot thinks it is

Print it:

```python
print("x:", x, "y:", y, "heading:", hub.imu.heading())
```

Not keeping track of your position? Print this, and Whybricks does the trigonometry:

```python
print("distance:", drive_base.distance(), "heading:", hub.imu.heading())
```

It draws what your program *believes*. If the robot on the screen is fine and the one on the table is under the table,
now you know which half of the problem you have.

- Drag the robot to where it starts, and drag its knob to turn it.
- Starting backwards or sideways, and calling `reset_heading()` because of that? Double-click the robot and
  enter the same number as *Direction in the program*.
- Other things show up too: `print("ball x:", 300, "ball y:", -50)`.
- With the graph open, point at a moment to see where the robot was right before it went wrong.

### mm or cm

Your call, per project: *Lengths are in*, in the options of the field. It counts for the positions you print, for
everything the field shows, and for the camera functions. The one exception is `distance`, which is always mm, because
that's what `drive_base.distance()` gives you.

### Routes

Press the route button and the field takes over the window. Click where you want to go, and you get this:

```
drive forward 570 mm
turn 90°
drive forward 560 mm
```

Pseudo code, on purpose. You have your own functions for driving, and they're better than whatever this would generate.

![Planning a route on the RoboMission field, with a turn that hits the wall marked in red](assets/route.png)

- **Drag the white knob** of a stop to turn there. The left mouse button makes a normal turn (`turn 90°`, negative is
  left). The right one, or Shift, makes a compass turn (`turn to 90°`). You can mix them. If you always want compass
  turns, swap the two with *Compass turns* in the options of the field.
- Stops line up with straight ways, and turns go in steps of 15°. Hold Ctrl if you disagree.
- Click on a line to put a stop in between. Double-click on a step to type the number. The arrow keys move a stop by
  1 mm, with Shift by 10. Ctrl+Z works.
- *Copy* copies the steps. *Add as comments* puts them in your program, and *Open* brings them back onto the field when
  the plan changes, which it will.

### Your robots

Click on the robot's name and enter its size and where the wheels are. A robot with its wheels at the front swings its
back around, and that's the part that hits things. The field shows all the space a route needs, and what's red doesn't
fit.

Add as many robots as you have. Each one has its own start and its own route. The sizes are in `robots.json` in your
project, so the whole team gets them with git.

### The clock

RoboMission gets 2:00. Double Tennis gets something between 1:00 and 2:00, because that's really the rule. The dice
button draws the time and the balls.

It starts with your program. If the program waits for a button first, print `start` on its own line when it really
begins. When the time is up, it beeps and the robot keeps going. *Stop the robot when the time is up* exists, but it's
off until you ask for it.

### Scores and rules

Enter a score after a run and it lands in `runs.csv`, in your project. Yes, also the bad ones. That's what the file is
for. RoboMission points come from `missions.txt`, which you fill in once per season.

The rules are in the menu above the documentation, searchable, and they work offline after the first download.

> All of this is for practice. RoboMission wants Bluetooth **off** during rounds, and in RoboSports the robots may only
> talk to each other. Whybricks can't argue with a judge for you.

## Tuning without the coffee breaks

Change a number, download, run, put the robot back, repeat, question your life choices. Or open *Parameters* and change
it while the robot drives. It gets the new value the next time it calls `wait()`.

By default, you see every number at the top of the program with a name in capitals. To pick them yourself:

```python
#@param SPEED, kp
SPEED = 300
kp = 2.5
WHEEL = 56   # not listed, and hopefully not changing during a run
```

It's a comment, so Pybricks Code doesn't care. For numbers in an imported file, the comment goes in that file. *Save in
program* writes the winners to the file.

The fine print:

- Your files don't change. Only the copy on the hub gets the code that listens, and only while the panel is open or has
  unsaved changes. Before a competition, save or undo those, close the panel and run once more.
- `drive_base.settings(SPEED)` before the loop runs once. Changing `SPEED` after that changes nothing until the next
  run.
- It doesn't work for programs that read input themselves, or on the Move Hub, which has enough problems already.

## The editor

It suggests names you haven't imported yet and adds the import. Inside `Motor(`, it offers ports, because what else were
you going to type. Names of parameters show up in front of their values, so `straight(500, True)` finally looks as wrong
as it is. Mistakes get underlined a second after you stop typing, not while you're still in the middle of the word. Both
have an off switch.

| Keys | What happens |
|---|---|
| Shift twice, or Ctrl+P | Search files, functions and commands |
| Alt+Enter | Fix the problem at the cursor, such as a missing import |
| F2 | Next problem |
| Ctrl+click, or F12 | Where it's defined, or its documentation |
| Ctrl+Q, or point at it | Documentation, right here |
| Alt+F7 | Find usages |
| Shift+F6 | Rename in all files |
| Ctrl+F12, Ctrl+E | Functions in this file, recent files |

Lazy typing: `loop`, `repeat` and `position` expand to the lines you've typed a hundred times, and `.print`, `.if`,
`.while` or `.for` after an expression wraps it.

## Graphs

Print names and numbers. That's the whole API.

```python
from pybricks.tools import StopWatch, wait

watch = StopWatch()
while True:
    print("time:", watch.time(), "target:", 300, "speed:", motor.speed())
    wait(20)
```

A line counts if it has nothing but names and numbers. `time` is optional and in milliseconds. Without it, the graph uses
the moment the numbers arrive, and Bluetooth has its own idea of moments. Scroll to zoom, drag to move, double-click to
see everything.

## Camera mapping

Your camera says the ball is at pixel 212, 148. Great. Where is that?

In the options of the field, open *Camera mapping*, load a picture from the camera, and click at least four points that
you can also find on the field. Split the picture into columns if you like, and see what each one covers. *Save in
program* gives you `camera_to_field(u, v)` and `camera_column(u)`.

It assumes that things are on the ground, so a ball in the air will be somewhere else entirely. A fisheye lens will also
lie to you.

## When it's probably the hardware

*Settings → Tools → Test programs*. They run without touching your project:

- **Port scanner:** what's plugged in where, and what it measures. Start here. It's the cable more often than you'd like.
- **Motor tester:** drive a motor from the keyboard, with its speed and load in the graph.
- **Wheel calibration:** the wheel diameter and axle track you have, not the ones you measured with a ruler.
- **Color calibration:** measures your mat, in your light, and writes the code.
- **Bluetooth channel scanner:** which channels the other teams are already on.
- **Hub check:** battery, buttons, and how much the gyro drifts while doing nothing.

Next to it are *Pixel art* and *Melody*, for the 5×5 display and the speaker. Pixel art also opens videos, and turns them
into code that plays on the hub. That's 25 pixels with 101 levels of brightness, at 10 frames per second. Worth zero points.
Do it anyway.

## Projects and git

A project is a folder with `.py` files. New ones go to `Documents/Whybricks`, or wherever `WHYBRICKS_FILES` points. The
menu above the file list opens any other folder. A `.zip` from *Backup all files* in Pybricks Code can be imported.

*Run* starts the open file, and connects to the hub first if it went to sleep again. Tired of running the wrong one? Right-click the right one and make it the *Main program*.

Programs can import from their own folder and from the main folder of the project. For folders, use
`from lib.arm import lift`. `import lib.arm` works on your computer and not on the hub, which is a fun one to find out at
a competition.

If the project is a git repository, you get commit, pull and push below the file list, using your own `git` and its
settings. Merge conflicts are between you and your teammates.

A repository can bring its own commands along, and `git` would run them. If Whybricks finds any, it shows them and does
nothing with `git` until you say that you trust the project.

## AI assistants

There is an [MCP](https://modelcontextprotocol.io) server, so that your assistant can check a program, read the Pybricks
documentation and the WRO rules instead of making them up, plan a route, and run a program on the hub to see what it
prints. For Claude Code, go to the folder of your robot's programs and run:

```sh
claude mcp add whybricks -- uv run --project /path/to/whybricks --extra mcp whybricks-mcp
```

For others, this usually goes in a file with their settings:

```json
{
  "mcpServers": {
    "whybricks": {
      "command": "uv",
      "args": ["run", "--project", "/path/to/whybricks", "--extra", "mcp", "whybricks-mcp", "/path/to/your/programs"]
    }
  }
}
```

- `/path/to/whybricks` is where you cloned this. The downloads don't have the server.
- It really drives the robot. The program stops when its time is up, or when the assistant goes away, but the edge of the
  table comes sooner. Put the robot on the floor.
- Only one can use the hub, so disconnect it in the app first.
- WRO has rules about who writes the program. Read them. There's a tool for that.

## Hubs

| | Bluetooth | USB | Install Pybricks | Restore LEGO firmware |
|---|---|---|---|---|
| Move, City, Technic | yes | – | Bluetooth | with the LEGO app |
| SPIKE Prime, Essential, Robot Inventor | yes | yes | USB | USB |
| EV3 | – | yes | USB | USB |

On Linux, USB needs access rules. The app offers to install them.

If the robot drives out of reach, the app connects again. If the hub goes silent, the app notices within half a minute. And
if the app crashes or freezes, it lets go of the hub, so nobody has to turn it off and on to get it back.

Won't connect? `uv run whybricks --debug` prints everything, including things nobody should have to read. Put that in the
issue.

Did the app itself crash? What happened is in `~/.local/state/whybricks`, in `log.txt` and `crash.txt`.

## Hacking on it

```sh
uv run pytest
```

You don't need a hub. `tests/fake_bluez.py` pretends to be the Linux Bluetooth service with a hub behind it, one that
also fails in the ways real ones do. It needs `dbus-daemon`. For the real thing, almost, `tests/test_virtual_hub.py` runs
programs on the actual Pybricks firmware with simulated motors. You have to build that first, and the file says how.

The simulated hub is very well behaved. If yours isn't, that's a bug report worth sending.

| Where | What |
|---|---|
| `whybricks/hub` | Protocol, Bluetooth, USB, firmware. asyncio on its own thread. The interface talks to `session.py` |
| `whybricks/python` | Compiling, parameters, and the analysis in a separate process, so typing never waits |
| `whybricks/track.py`, `route.py`, `robot.py`, `wro.py`, `rules.py`, `camera.py` | The WRO parts |
| `whybricks/telemetry.py` | Finds the numbers in what programs print |
| `whybricks/creations.py` | Pixel art and melodies as code |
| `whybricks/files.py`, `git.py` | The open project |
| `whybricks/mcp_server.py` | The server for AI assistants |
| `whybricks/ui` | Qt widgets. Colors are in `theme.py`. The icons are drawn by hand, in a text file |
| `whybricks/resources/en.json`, `guide.md` | Every text in the app, and the guide |

[AGENTS.md](AGENTS.md) has the rest: how things work, how to test them, and what went wrong before.

New firmware or docs: change the versions in `scripts/fetch_assets.py`, and the one of the firmware also in
`whybricks/constants.py`. Then run `scripts/fetch_assets.py --update-lock`.

Found something broken? Send a fix, or an issue with the steps. "It doesn't work" doesn't count, and you know that,
because you've heard it from a teammate.

## License and credits

[MIT](LICENSE).

None of this would exist without [The Pybricks Authors](https://github.com/pybricks), who did the hard part. The images,
docs, firmware and code completion are theirs (MIT), and get downloaded instead of living in this repository. Many of the
texts started out as the ones in Pybricks Code, see [THIRD_PARTY.md](THIRD_PARTY.md). The other licenses are in the app,
under *About → Licenses*.

Thanks to [Miu-exe](https://github.com/Miu-exe) for testing.

LEGO® is a trademark of the LEGO Group of companies which does not sponsor, authorize or endorse this app. World Robot
Olympiad is a trademark of the World Robot Olympiad Association Ltd., which has nothing to do with this app either.
