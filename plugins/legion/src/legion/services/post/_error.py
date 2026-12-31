import errno
import sqlite3
from typing import Literal


type PostCode = Literal["invalid", "missing", "conflict", "full", "unavailable", "unauthorized", "forbidden", "rate", "backlog"]


class PostError(ValueError):
    def __init__(self, message: str, *, code: PostCode = "invalid") -> None:
        super().__init__(message)
        self.code: PostCode = code


def storage_error(error: OSError | sqlite3.Error) -> PostError:
    full = (
        error.errno in {errno.ENOSPC, errno.EDQUOT} or getattr(error, "winerror", None) in {39, 112} if isinstance(error, OSError) else getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL
    )
    if full:
        return PostError("Post storage is full", code="full")
    return PostError("Post storage is unavailable", code="unavailable")
