import stat
import sys
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes, retry_busy
from legion.core._home import hint_needs_home


def write_generated(path: Path, text: str | bytes, executable: bool) -> bool:
    path = path.resolve()
    data = text.encode("utf-8") if isinstance(text, str) else text
    same = path.is_file() and retry_busy(path.read_bytes) == data
    if not same:
        atomic_write_bytes(path, data, add_mode=stat.S_IXUSR if executable and sys.platform != "win32" else 0)
    changed = not same
    if executable and sys.platform != "win32" and not path.stat().st_mode & stat.S_IXUSR:
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        changed = True
    return changed


def shell_literal(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def owner_shell_literal(value: str) -> str:
    # Windows shows PowerShell, whose single-quoted text doubles a quote.
    return "'" + value.replace("'", "''") + "'" if sys.platform == "win32" else shell_literal(value)


def legion_hint(home: Path, *, explicit: bool = False) -> str:
    return f"legion --home {owner_shell_literal(str(home))}" if hint_needs_home(home, explicit=explicit) else "legion"
