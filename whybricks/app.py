"""Starts the app."""

import argparse
import logging
import signal
import sys

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication

from whybricks import __version__
from whybricks.constants import APP_ID, APP_NAME, VENDOR


def main() -> None:
    parser = argparse.ArgumentParser(prog=APP_ID, description="Native Python editor for Pybricks hubs.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--debug", action="store_true", help="log everything, including Bluetooth traffic")
    arguments, qt_arguments = parser.parse_known_args()
    logging.basicConfig(
        level=logging.DEBUG if arguments.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    for noisy in ("dbus_fast", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.INFO)

    if not (VENDOR / "docs").exists():
        sys.exit("Some files are missing. Run this first: python scripts/fetch_assets.py")

    # needed to load the web view for the docs later
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication([sys.argv[0], *qt_arguments])
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(APP_NAME)
    app.setDesktopFileName(APP_ID)
    app.setStyle("Fusion")
    font = app.font()
    font.setPixelSize(14)
    app.setFont(font)

    from whybricks.files import FileStorage
    from whybricks.hub.runner import AsyncRunner
    from whybricks.ui.main_window import MainWindow, app_icon
    from whybricks.ui.projects import last_project
    from whybricks.ui.theme import theme

    settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, APP_ID, APP_ID)
    theme.load(settings)
    app.setWindowIcon(app_icon())
    runner = AsyncRunner()
    window = MainWindow(settings, FileStorage(last_project(settings)), runner)
    window.show()
    QTimer.singleShot(0, window.start)

    # lets Python handle Ctrl+C, so that the hub gets disconnected
    signal.signal(signal.SIGINT, lambda *_: window.close())
    signal.signal(signal.SIGTERM, lambda *_: window.close())
    wake_up = QTimer(interval=300)
    wake_up.timeout.connect(lambda: None)
    wake_up.start()

    code = app.exec()
    runner.stop()
    sys.exit(code)
