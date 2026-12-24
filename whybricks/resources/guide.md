# How to use Whybricks

- [See numbers as a graph](#see-numbers-as-a-graph)
- [See the robot on the field](#see-the-robot-on-the-field)
- [Change numbers while the robot drives](#change-numbers-while-the-robot-drives)
- [Plan a route](#plan-a-route)
- [Use the match clock](#use-the-match-clock)
- [Find things with a camera](#find-things-with-a-camera)
- [Pictures, videos and melodies](#pictures-videos-and-melodies)
- [Work as a team](#work-as-a-team)
- [When the hub doesn't connect](#when-the-hub-doesnt-connect)
- [Let an AI assistant help](#let-an-ai-assistant-help)

## See numbers as a graph

This is also called telemetry. Your program prints names and numbers, and the app draws them.

1. Put a `print` in the loop of your program, with a name and a number:

   ```python
   print("speed:", motor.speed())
   ```

2. Open the graph with its button at the bottom right of the editor.
3. Run the program.

That's all. There is nothing to import. For several lines in the graph, print more in the same `print`:

```python
print("speed:", motor.speed(), "load:", motor.load())
```

This is a whole program that you can try. Change the ports to yours:

```python
from pybricks.parameters import Direction, Port
from pybricks.pupdevices import Motor
from pybricks.robotics import DriveBase
from pybricks.tools import wait

left = Motor(Port.A, Direction.COUNTERCLOCKWISE)
right = Motor(Port.B)
robot = DriveBase(left, right, wheel_diameter=56, axle_track=112)

# with wait=False, the program goes on while the robot drives
robot.straight(500, wait=False)
while not robot.done():
    print("left:", left.speed(), "right:", right.speed())
    wait(20)
```

If the graph stays empty, look at what the program prints in the terminal:

| It prints | In the graph? |
|---|---|
| `speed: 250` | yes |
| `speed: 250 angle: 90` | yes |
| `speed 250` | no, the `:` is missing |
| `speed: 250 deg/s` | no, there is a word after the number |
| `now speed: 250!` | no, nothing else may be on the line |

- **Nothing moves while the robot drives?** `robot.straight(500)` waits until it's done, and so does your `print`. Use
  `wait=False` and a loop, like above.
- **Too much?** Put `wait(20)` in the loop. Bluetooth can't keep up without it.
- **Exact times:** print `"time:", watch.time()` too, with a `StopWatch`.
- Scroll to zoom, drag to move, double-click to see everything. *Save as .csv* is for a spreadsheet.

## See the robot on the field

1. Open the field, with the button that looks like a tennis court. Choose your game at the top.
2. Drag the robot to where it starts, and drag its knob to turn it.
3. Print the distance and the heading in your loop:

   ```python
   print("distance:", robot.distance(), "heading:", hub.imu.heading())
   ```

4. Run the program. The robot on the screen drives along.

If your program keeps track of its position, print that instead:

```python
print("x:", x, "y:", y, "heading:", hub.imu.heading())
```

The options of the field have where x and y are counted from, and if they are in mm or cm. `distance` is always in mm.

- **The robot is somewhere else?** The field shows what the program believes. If the real robot is in another place, its
  wheels slip, or the wheel diameter is wrong. *Settings → Tools → Test programs → Wheel calibration* measures it.
- **It drives in the wrong direction?** If the program calls `reset_heading()`, double-click the robot and enter the same
  number as *Direction in the program*.
- **Other things** work too: `print("ball x:", 300, "ball y:", -50)`.

## Change numbers while the robot drives

1. Give the number a name in capitals, at the top of the program:

   ```python
   SPEED = 300
   ```

2. Open *Parameters* on the left, and run the program.
3. Change the number. The robot gets it the next time the program calls `wait()`.
4. *Save in program* writes it to the file.

To choose what is in the list, add a comment like `#@param SPEED, KP` above the numbers.

- **Nothing changes?** `robot.settings(SPEED)` before the loop runs only once. Use `SPEED` in the loop.
- Before a competition, save or undo the changes, close the panel and run once more.

## Plan a route

1. Click on the name of the robot in the field, and enter its size and where its wheels are.
2. Press the route button. Click on the places where the robot should go.
3. Drag the white knob of a stop to turn there. The right mouse button makes a compass turn, to a direction on the field.
4. What's red doesn't fit. Move the stop, or turn somewhere else.
5. *Add as comments* puts the steps in your program:

   ```python
   # Route push balls:
   # drive forward 570 mm
   # turn 90°
   ```

Write the code for the steps below, with your own functions. *Open* brings the steps back onto the field.

## Use the match clock

The clock is in the field and starts with your program. If the program waits for a button first, print `start` when it
really begins:

```python
print("start")
```

The dice button draws the time of a match and where the balls are. After a run, *Enter the score* saves it in `runs.csv`.

## Find things with a camera

1. In the options of the field, open *Camera mapping*.
2. Open a picture from the camera, with the field in it.
3. Click a point in the picture, and the same point on the field. Do that for at least four points.
4. *Save in program* adds `camera_to_field(u, v)` and `camera_column(u)` to your program.

It only works for things on the ground. If the camera moves, do it again.

## Pictures, videos and melodies

They are in *Settings → Tools*, and the pictures are for the 5×5 lights of the SPIKE Prime hub.

- **Pixel art:** click to draw. Add frames to make it move.
- **Video:** in *Pixel art*, press *Open* and choose *Video*. Each light gets its own brightness. The hub plays the first 25
  seconds, without sound. Only 25 lights are left of the picture, so use a video with large shapes that move.
- **Melody:** click to add a note, and drag to make it longer.

*Try on the hub* shows it right away. *Save in program* adds it to your program, and tells you the line that plays it. For a
video, that is:

```python
hub.display.animate(VIDEO, 100)
```

It plays in the background, over and over. To stop it, use `hub.display.off()`.

## Work as a team

- **Main program:** right-click a file to make it the one that *Run* starts, whichever file is open.
- **Git:** if the project is a git repository, commit, pull and push are below the files. Robots, runs and the camera are
  files in the project, so your team gets them too.
- **Test programs** in *Settings → Tools* check ports, motors, wheels and colors, without touching your project.

## When the hub doesn't connect

1. Turn the hub on. It needs [Pybricks](https://pybricks.com), which you can install in the settings.
2. Close Whybricks, Pybricks Code and the LEGO app on other computers. Only one can use the hub.
3. Turn the hub off and on.

If the robot drives out of reach, the app connects again by itself. If the app crashes, it lets go of the hub.

## Let an AI assistant help

Whybricks has an MCP server. With it, assistants such as Claude can check your programs, look things up in the Pybricks
documentation and the WRO rules, plan routes, and run a program on the hub to see what it prints. How to set it up is in the
[README](https://github.com/gr4phite/whybricks#ai-assistants).

Disconnect the hub in the app before the assistant uses it. And put the robot on the floor first, not on the table.
