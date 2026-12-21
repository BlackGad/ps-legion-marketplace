import logging
from contextlib import closing, suppress
from logging.handlers import RotatingFileHandler

from legion.host._host import HomePaths


class ServiceLog:
    def __init__(self, paths: HomePaths) -> None:
        self.path = paths.log

    def __call__(self, message: str) -> None:
        with suppress(OSError), closing(RotatingFileHandler(self.path, maxBytes=64 * 1024, backupCount=1, encoding="utf-8")) as handler:
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            handler.handle(logging.LogRecord("legion.host", logging.INFO, "", 0, message, (), None))
