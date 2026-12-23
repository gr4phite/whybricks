"""Packages the app with PyInstaller: uv run --group package pyinstaller packaging/whybricks.spec"""

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))

from whybricks import __version__  # noqa: E402

datas = [
    (str(path), str(path.parent.relative_to(ROOT)))
    for path in (ROOT / "whybricks" / "resources").rglob("*")
    # the firmware of LEGO may only be shared by LEGO and Pybricks
    if path.is_file() and not (path.parent.name == "official" and path.suffix == ".bin")
]
datas += [(str(ROOT / name), ".") for name in ("LICENSE", "THIRD_PARTY.md")]
binaries, hidden = [], []
for package in ("mpy_cross_v5", "mpy_cross_v6", "jedi", "parso"):
    data, binary, modules = collect_all(package)
    datas += data
    binaries += binary
    hidden += [m for m in modules if ".test" not in m and "third_party" not in m]
hidden += collect_submodules("bleak") + collect_submodules("usb.backend") + collect_submodules("pyflakes")
hidden += ["hid", "docstring_parser", "typing_extensions", "serial.tools.list_ports"]
hidden += ["PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtMultimedia", "PySide6.QtWebEngineWidgets"]
# their licenses are shown in the app
for package in ("bleak", "docstring-parser", "hidapi", "jedi", "mpy-cross-v5", "mpy-cross-v6", "parso",
                "PySide6", "pyserial", "pyusb", "shiboken6", "typing-extensions"):  # fmt: skip
    datas += copy_metadata(package)


def analyze(script: str) -> Analysis:
    return Analysis(
        [str(ROOT / "packaging" / script)],
        pathex=[str(ROOT)],
        datas=datas,
        binaries=binaries,
        hiddenimports=hidden,
        excludes=["tkinter", "pytest", "IPython", "numpy", "PIL"],
    )


def make_exe(analysis: Analysis, name: str, console: bool) -> EXE:
    return EXE(
        PYZ(analysis.pure),
        analysis.scripts,
        exclude_binaries=True,
        name=name,
        console=console,
        icon=str(ROOT / "build" / "icon.png"),
    )


app = analyze("app.py")
# code completion runs in its own process, which needs its own program
worker = analyze("worker.py")
folder = COLLECT(
    make_exe(app, "whybricks", console=False),
    make_exe(worker, "whybricks-worker", console=True),
    app.binaries,
    app.datas,
    worker.binaries,
    worker.datas,
    name="whybricks",
)
if sys.platform == "darwin":
    BUNDLE(
        folder,
        name="Whybricks.app",
        icon=str(ROOT / "build" / "icon.png"),
        bundle_identifier="io.github.gr4phite.whybricks",
        version=__version__,
        info_plist={
            "NSBluetoothAlwaysUsageDescription": "To connect to your hub.",
            "NSCameraUsageDescription": "To show your robot next to the program.",
            "NSHighResolutionCapable": True,
        },
    )
