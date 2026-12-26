import re
from collections.abc import Collection

from legion.services.post._clean_text import one_line
from legion.services.post._safe import SafeLockedError, SafeMissingError


class ChannelError(Exception):
    pass


class KeyRefusedError(ChannelError):
    pass


NO_SAFE = "This channel needs a safe. This computer has no safe that Legion can use."
LOCKED = "Waiting for the safe"
REFUSED = "The key was refused. Change the key."
FAILED = "The channel could not connect. Try again."
CONNECTING = "Connecting"
INSTALLING = "Installing packages…"
SKILL_MISSING = "Install the channel skill"
UNSUPPORTED_MODE = "Choose a supported mode"


def hide_secrets(text: str, secrets: Collection[str]) -> str:
    if not secrets:
        return text
    pattern = "|".join(re.escape(value) for value in sorted(secrets, key=len, reverse=True))
    return re.sub(pattern, "[hidden]", text)


def plain(text: str, secrets: Collection[str]) -> str:
    return one_line(hide_secrets(text, secrets))[:500]


def problem(error: Exception, secrets: Collection[str] = (), *, pairing: bool = False) -> str:
    # Never include provider diagnostics. Even a request address can contain the key.
    if isinstance(error, SafeMissingError):
        return NO_SAFE
    if isinstance(error, SafeLockedError):
        return LOCKED
    if isinstance(error, KeyRefusedError):
        return "The key was refused. Start again with a different key." if pairing else REFUSED
    if isinstance(error, ChannelError):
        return plain(str(error), secrets) or FAILED
    return FAILED
