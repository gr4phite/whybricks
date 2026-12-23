"""Adds the app to the applications menu on Linux."""

import shutil
import sys
from pathlib import Path

from whybricks.constants import APP_ID, APP_NAME, IS_PACKAGED, RESOURCES

DATA = Path.home() / ".local" / "share"
ENTRY = DATA / "applications" / f"{APP_ID}.desktop"
ICON = DATA / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"


def escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", "\\n")


def quote(path: str) -> str:
    """For the Exec line, where some characters mean something."""
    for char in '\\"`$':
        path = path.replace(char, f"\\{char}")
    return escape(f'"{path}"').replace("%", "%%")


def can_install() -> bool:
    return sys.platform == "linux" and not ENTRY.exists()


def install() -> None:
    ICON.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(RESOURCES / "icons" / "app.svg", ICON)
    ENTRY.parent.mkdir(parents=True, exist_ok=True)
    ENTRY.write_text(
        f"""[Desktop Entry]
Type=Application
Name={APP_NAME}
Comment=Python editor for WRO robots with Pybricks
Keywords=WRO;Robot;Olympiad;LEGO;Pybricks;
Exec={quote(sys.executable)}{"" if IS_PACKAGED else f" -m {APP_ID}"}
Path={escape(str(Path(__file__).resolve().parent.parent))}
Icon={APP_ID}
Categories=Development;IDE;
StartupWMClass={APP_ID}
"""
    )
