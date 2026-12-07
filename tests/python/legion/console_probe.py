# Report whether each process of a member-like tree owns a console window; Windows only.

import ctypes
import sys
import tempfile
from pathlib import Path

from legion.core._run import _native_command
from legion.services.workers import _lifetime


def report(out: Path, name: str) -> None:
    assert sys.platform == "win32"
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.GetConsoleWindow.restype = ctypes.c_void_p
    with out.open("a", encoding="utf-8") as file:
        file.write(f"{name}={bool(kernel32.GetConsoleWindow())}\n")


# The runner starts the member as a .cmd shim, the way an agent CLI starts, and the shim starts a console program.
def runner(out: Path, done: Path) -> None:
    report(out, "runner")
    with tempfile.TemporaryDirectory() as folder:
        shim = Path(folder) / "member.cmd"
        shim.write_text(f'@"{sys.executable}" "{__file__}" report "{out}" member\n', encoding="utf-8")
        with _lifetime.own(_native_command(str(shim), [])) as owned:
            _lifetime.wait_bounded(owned, timeout=20)
    done.touch()


if __name__ == "__main__":
    if sys.argv[1] == "report":
        report(Path(sys.argv[2]), sys.argv[3])
    else:
        runner(Path(sys.argv[2]), Path(sys.argv[3]))
