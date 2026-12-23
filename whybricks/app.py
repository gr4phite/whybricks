"""Starts the app."""

import argparse
import logging
import os
import signal
import sys
import tempfile
import time
import warnings
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import QApplication

from whybricks import __version__, crash
from whybricks.constants import APP_ID, APP_NAME, VENDOR


def smoke_test() -> int:
    """Checks that a packaged app has everything that it needs. Used for the builds."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication(sys.argv[:1])

    from whybricks.files import FileStorage
    from whybricks.hub.runner import AsyncRunner
    from whybricks.python.completion import CompletionStatus
    from whybricks.python.modules import compile_mpy, compile_multi_mpy
    from whybricks.ui.main_window import MainWindow
    from whybricks.ui.theme import theme

    folder = Path(tempfile.mkdtemp())
    (folder / "main.py").write_text("from pybricks.tools import wait\nwait(1)\nwiat(2)\n", "utf-8")
    settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
    theme.load(settings)
    runner = AsyncRunner()
    window = MainWindow(settings, FileStorage(folder), runner)
    window.show()
    window.start()
    window.editor_panel.open("main.py")

    def wait_for(what: str, is_done) -> bool:
        deadline = time.monotonic() + 90
        while not is_done():
            if time.monotonic() > deadline:
                print("FAILED:", what, file=sys.stderr)
                return False
            app.processEvents()
            time.sleep(0.01)
        return True

    text = window.editor_panel.text
    is_good = wait_for("completion", lambda: window.engine.status == CompletionStatus.READY)
    is_good = is_good and wait_for("analysis", lambda: window.editor_panel.editor.problems)
    is_good = is_good and bool(compile_multi_mpy("main.py", text, {}.get)) and bool(compile_mpy("a", text, 5))
    is_good = is_good and (VENDOR / "docs" / "index.html").exists() and not window.grab().isNull()
    window.close()
    runner.stop()
    return 0 if is_good else 1


def main() -> None:
    parser = argparse.ArgumentParser(prog=APP_ID, description="Native Python editor for Pybricks hubs.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--debug", action="store_true", help="log everything, including Bluetooth traffic")
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    arguments, qt_arguments = parser.parse_known_args()
    if arguments.smoke_test:
        sys.exit(smoke_test())
    logging.basicConfig(
        level=logging.DEBUG if arguments.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    crash.start_log()
    # these are about the programs that people write
    warnings.filterwarnings("ignore", category=SyntaxWarning)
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
    crash.install_hooks(window.show_error)
    collector = crash.GarbageCollector()
    window.show()
    QTimer.singleShot(0, window.start)

    # lets Python handle Ctrl+C, so that the hub gets disconnected
    signal.signal(signal.SIGINT, lambda *_: window.close())
    signal.signal(signal.SIGTERM, lambda *_: window.close())
    wake_up = QTimer(interval=300)
    wake_up.timeout.connect(lambda: None)
    wake_up.start()

    code = app.exec()
    collector.deleteLater()
    runner.stop()
    sys.exit(code)
