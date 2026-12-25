from legion.core._plugin import PLUGIN_ROOT

FORMAT_FILE = "post-format.txt"


def parse_format(data: bytes) -> int:
    text = data.partition(b"\n")[0].strip()
    if not text.isdigit() or not 0 < (version := int(text)) <= 2**31 - 1:
        raise ValueError("Invalid Post store format")
    return version


STORE_FORMAT = parse_format((PLUGIN_ROOT / FORMAT_FILE).read_bytes())
