"""Downloads the rules and game mats that WRO publishes, to have them without internet."""

import logging
import os
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from whybricks.constants import APP_NAME

logger = logging.getLogger(__name__)

BASE_URL = "https://wro-association.org/wp-content/uploads/WRO-{season}-{name}.pdf"
MAX_SIZE = 100_000_000
# a file that is there after everything was downloaded
COMPLETE = "complete"

RULES = {
    "tennis": "RoboSports-Double-Tennis-General-Rules",
    "mission": "RoboMission-General-Rules",
    "elementary": "RoboMission-Elementary-Game-Rules",
    "junior": "RoboMission-Junior-Game-Rules",
    "senior": "RoboMission-Senior-Game-Rules",
    # these come out later in the season
    "elementary-extra": "RoboMission-Elementary-Extra-Task",
    "junior-extra": "RoboMission-Junior-Extra-Task",
    "senior-extra": "RoboMission-Senior-Extra-Task",
}
MATS = {
    "elementary": "GameMat-Elementary-Printing-File",
    "junior": "GameMat-Junior-Printing-File",
    "senior": "GameMat-Senior-Printing-File",
}


class NotPublishedError(Exception):
    pass


def _folder() -> Path:
    if folder := os.environ.get("WHYBRICKS_WRO"):
        return Path(folder)
    data = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    return Path(data) / APP_NAME.lower() / "wro"


def season() -> int | None:
    """The newest one that was downloaded."""
    try:
        years = [int(p.name) for p in _folder().iterdir() if p.name.isdecimal() and any(p.glob("*.pdf"))]
    except FileNotFoundError:
        return None
    return max(years, default=None)


def find(name: str) -> Path | None:
    path = _folder() / str(season()) / f"{name}.pdf"
    return path if path.exists() else None


def has_rules() -> bool:
    """If all rules of the season were downloaded, not only what comes with a mat."""
    return (_folder() / str(season()) / COMPLETE).exists()


class _OnlyHttps(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, address):
        if not address.startswith("https://"):
            raise urllib.error.URLError("redirected to an address without encryption")
        return super().redirect_request(request, response, code, message, headers, address)


OPENER = urllib.request.build_opener(_OnlyHttps)


def _download(year: int, name: str) -> Path:
    url = BASE_URL.format(season=year, name=name)
    request = urllib.request.Request(url, headers={"User-Agent": APP_NAME})
    try:
        # the address always starts with https, and redirects have to stay there
        with OPENER.open(request, timeout=30) as response:
            data = response.read(MAX_SIZE)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NotPublishedError(name) from e
        raise
    if not data.startswith(b"%PDF"):
        raise NotPublishedError(name)
    path = _folder() / str(year) / f"{name}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_bytes(data)
    part.replace(path)
    return path


def _newest_season() -> int:
    """New rules come out in the middle of January."""
    this_year = date.today().year
    try:
        _download(this_year, RULES["mission"])
        return this_year
    except NotPublishedError:
        _download(this_year - 1, RULES["mission"])
        return this_year - 1


def download_rules() -> None:
    year = _newest_season()
    for name in RULES.values():
        try:
            if name != RULES["mission"]:
                _download(year, name)
        except NotPublishedError:
            logger.info("%s is not published for %s", name, year)
    (_folder() / str(year) / COMPLETE).touch()


def download_mat(name: str) -> Path:
    return _download(_newest_season(), MATS[name])
