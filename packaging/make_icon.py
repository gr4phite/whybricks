"""Draws the icon of the app as build/icon.png, for the packages."""

import os
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication  # noqa: E402

from whybricks.ui.theme import app_pixmap  # noqa: E402

app = QApplication([])
path = Path("build/icon.png")
path.parent.mkdir(exist_ok=True)
app_pixmap(512).save(str(path))
