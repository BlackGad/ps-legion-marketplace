import json
from pathlib import Path

from filelock import FileLock


def append_json_line(path: Path, record: object) -> None:
    line = json.dumps(record) + "\n"
    # Keep the lock through close, when the buffered append reaches the file.
    with FileLock(path.with_name(path.name + ".lock")), path.open("a", encoding="utf-8") as log:
        log.write(line)
