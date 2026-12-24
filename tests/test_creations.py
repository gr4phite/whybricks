import pytest
from PySide6.QtGui import QColor, QImage

from whybricks.constants import VENDOR
from whybricks.creations import (
    EMPTY,
    EXAMPLE_TUNES,
    MAX_FRAMES,
    Note,
    Picture,
    Tune,
    built_in_icons,
    example_tune,
    find_creations,
    put_in_program,
    read_notes,
    write_code,
    write_notes,
    write_test,
)
from whybricks.python.modules import compile_mpy
from whybricks.ui.sounds import RATE, make_tune
from whybricks.ui.video import make_frames, shrink

DOT = (*EMPTY[:2], (0, 0, 50, 0, 0), *EMPTY[3:])


def test_notes_and_back():
    tune = Tune((Note(0, 4, 0), Note(4, 5, 13), Note(12, 16, 35)))
    texts = write_notes(tune)
    assert texts == ["C4/4", "C#5/4_", "C#5/16", "R/8.", "B6/1"]
    assert read_notes(texts) == tune
    # the same note twice is not one long note
    assert read_notes(["C4/4", "C4/4"]).notes == (Note(0, 4, 0), Note(4, 4, 0))
    assert read_notes(["Bb4/8"]) == read_notes(["A#4/8"])


@pytest.mark.parametrize(
    "texts", [["H4/4"], ["C4/3"], ["C2/4"], ["C4/4_", "D4/4"], ["C4/1"] * 5, ["R/4"], ["x"]]
)
def test_notes_that_cannot_be_drawn(texts):
    assert read_notes(texts) is None


def test_one_note_at_a_time():
    tune = Tune((Note(0, 8, 5),))
    assert tune.put(Note(2, 2, 7)).notes == (Note(0, 2, 5), Note(2, 2, 7))
    assert tune.put(Note(0, 2, 7)).notes == (Note(0, 2, 7), Note(2, 6, 5))
    assert tune.put(Note(0, 9, 7)).notes == (Note(0, 9, 7),)


def test_put_in_program():
    source = '"""Doc"""\nfrom pybricks.tools import (\n    wait,\n)\n\nwait(1)\n'
    text, line = put_in_program(source, "DOT", Picture((DOT,)))
    assert text.split("\n")[line - 1] == "DOT = ["
    assert text.endswith("]\n\nwait(1)\n")
    assert find_creations(text)["DOT"].creation == Picture((DOT,))

    # what was there is replaced, also where the program sets the speed
    text += "hub.display.animate(DOT, 100)\n"
    text, _ = put_in_program(text, "DOT", Picture((DOT, EMPTY), 80))
    assert text.count("DOT =") == 1 and "animate(DOT, 80)" in text
    assert find_creations(text)["DOT"].creation == Picture((DOT, EMPTY), 80)
    with pytest.raises(SyntaxError):
        put_in_program("a b", "DOT", Picture())


def test_long_animations_are_short_code():
    frames = tuple(((i % 101,) * 5,) * 5 for i in range(MAX_FRAMES))
    code = write_code("VIDEO", Picture(frames, 100))
    assert len(code.split("\n")) == MAX_FRAMES + 2
    assert find_creations(code)["VIDEO"].creation.frames == frames
    text = "from pybricks.parameters import Matrix\n" + write_code("VIDEO", Picture(frames, 100), True)
    assert find_creations(text)["VIDEO"].is_matrix
    assert compile_mpy("test.py", write_test(Picture(frames, 100), "PrimeHub"))


def test_brightness_of_a_video():
    # the whole range gets used, with everything in between
    (frame,) = make_frames([[100, 125, 150, 175, 200] * 5])
    assert frame == ((0, 25, 50, 75, 100),) * 5
    # noise in a dark picture stays dark
    assert make_frames([[3, 5] * 12 + [3]])[0][0] == (1, 2, 1, 2, 1)
    # the middle of a wide picture
    image = QImage(300, 100, QImage.Format.Format_RGB32)
    image.fill(0)
    for x in range(100, 200):
        for y in range(100):
            image.setPixelColor(x, y, QColor(200, 200, 200))
    assert set(shrink(image)) == {200}


def test_matrix_stays_matrix():
    row = "[0, 0, 0, 0, 0]"
    source = f"X = Matrix([{', '.join([row] * 5)}])\nY = Matrix([[1]])\nZ = Matrix(a)\n"
    assert list(find_creations(source)) == ["X"]
    text, _ = put_in_program(source, "X", Picture((DOT,)))
    assert text.startswith("X = Matrix([\n    [0, 0, 0, 0, 0],")
    assert find_creations(text)["X"].creation.frames == (DOT,)


@pytest.mark.parametrize("creation", [Picture((DOT,)), Picture((DOT, EMPTY)), example_tune("done")])
def test_programs_to_try_compile(creation):
    assert compile_mpy("test.py", write_test(creation, "PrimeHub"))
    assert find_creations(write_code("A", creation))["A"].creation.__class__ is creation.__class__


def test_examples():
    assert all(example_tune(name) for name in EXAMPLE_TUNES)
    if VENDOR.exists():
        icons = built_in_icons()
        assert len(icons) > 25 and icons["HAPPY"].frames[0][3] == (100, 0, 0, 0, 100)


def test_sound_has_the_right_length():
    tune = Tune((Note(4, 4, 9), Note(8, 4, 9)), 120)
    assert len(make_tune(tune)) / RATE == pytest.approx(1.5, abs=0.01)
    assert not any(make_tune(tune)[: int(RATE * 0.49)])
