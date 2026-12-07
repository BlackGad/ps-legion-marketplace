from contextlib import suppress
from email.utils import parsedate_to_datetime


def retry_after_time(header: str, now: float) -> float | None:
    if header.isascii() and header.isdecimal() and len(header) < 12:
        return now + seconds if (seconds := int(header)) else None
    with suppress(OverflowError, OSError, ValueError):
        parsed = parsedate_to_datetime(header)
        if parsed.tzinfo is not None:
            return at if (at := parsed.timestamp()) > now else None
    return None
