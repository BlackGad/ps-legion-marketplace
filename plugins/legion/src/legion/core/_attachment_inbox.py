# Attachment names and delivery diagnostics shared with the stock guest helper.

import re

INBOX = "inbox"
DELIVERY_FAILED = "Could not deliver the attachment inbox to the member."
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._ -]{0,127}")
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])", re.IGNORECASE)


def windows_device_name(name: str) -> bool:
    return bool(_DEVICE.fullmatch(name.partition(".")[0].rstrip()))


def portable_name(name: str) -> bool:
    return bool(_NAME.fullmatch(name) and not name.endswith((".", " ")) and not windows_device_name(name))
