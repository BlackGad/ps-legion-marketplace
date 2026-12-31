from pathlib import Path

from legion.core import _files
from legion.core._plugin import PLUGIN_ROOT

FORMAT_FILE = "post-format.txt"


def parse_format(data: bytes) -> int:
    text = data.partition(b"\n")[0].strip()
    if not text.isdigit() or not 0 < (version := int(text)) <= 2**31 - 1:
        raise ValueError("Invalid Post store format")
    return version


def read_plugin_format(root: Path) -> int | None:
    try:
        return parse_format(_files.read_bytes(root / FORMAT_FILE))
    except FileNotFoundError:
        return None


STORE_FORMAT = parse_format((PLUGIN_ROOT / FORMAT_FILE).read_bytes())  # file-ok: Legion's own package
