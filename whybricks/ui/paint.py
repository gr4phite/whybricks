"""Painting that can't take the app down."""

import functools
import logging
import time
import traceback
from collections.abc import Callable

logger = logging.getLogger(__name__)

QUIET_TIME = 30
_last: dict[str, float] = {}


def paints(function: Callable) -> Callable:
    """For everything that paints. Qt crashes if a painter is left open by an error."""

    @functools.wraps(function)
    def paint(*arguments: object) -> None:
        try:
            function(*arguments)
        except Exception as e:
            now = time.monotonic()
            # it is painted again and again
            if now - _last.get(function.__qualname__, -QUIET_TIME) >= QUIET_TIME:
                _last[function.__qualname__] = now
                logger.error("painting failed in %s", function.__qualname__, exc_info=e)
            # the painter has to go before the widget, also if somebody keeps the error
            traceback.clear_frames(e.__traceback__)

    return paint
