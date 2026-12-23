"""Names, places and links that are used in several places."""

import sys
from pathlib import Path

APP_NAME = "Whybricks"
APP_ID = "whybricks"

# if this is a packaged app, without a Python of its own
IS_PACKAGED = getattr(sys, "frozen", False)

RESOURCES = Path(__file__).parent / "resources"
VENDOR = RESOURCES / "vendor"

# version of the firmware pinned in scripts/fetch_assets.py
FIRMWARE_VERSION = "4.1.3"

LEGO = "LEGO®"
MINDSTORMS = "LEGO® MINDSTORMS®"

URL_WEBSITE = "https://pybricks.com"
URL_LEARN = "https://pybricks.com/learn/"
URL_COMMUNITY = "https://github.com/orgs/pybricks/discussions"
URL_BLUETOOTH_HELP = "https://github.com/pybricks/support/discussions/270"
URL_WRO_QUESTIONS = "https://wro-association.org/competition/questions-answers/"
