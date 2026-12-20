import base64
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

if sys.platform != "win32":
    import pty
    import termios

SH = shutil.which("sh")

# SSH public wire format with synthetic key bytes. No private key is used.
KEY_BLOB = base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + bytes(32)).decode("ascii")
KEY = f"ssh-ed25519 {KEY_BLOB} host"
KEY_WITH_COMMENT = KEY + " a'b\"$(touch pwned)`x`;y"

# Give the shell a controlling terminal while its stdin is still the script pipe.
START_SHELL = """
import fcntl, os, sys, termios

terminal = int(sys.argv[1])
os.setsid()
fcntl.ioctl(terminal, termios.TIOCSCTTY, 0)
os.close(terminal)
os.execv(sys.argv[2], sys.argv[2:])
"""


def run_remote(root: Path, source: str, *options: str, answers: str, **settings: str) -> subprocess.CompletedProcess[str]:
    if sys.platform == "win32" or not SH:
        pytest.skip("requires a POSIX terminal")
    master, terminal = pty.openpty()
    try:
        # macOS waits for unread echo when the shell closes its terminal, so turn echo off.
        attributes = termios.tcgetattr(terminal)
        attributes[3] &= ~termios.ECHO
        termios.tcsetattr(terminal, termios.TCSANOW, attributes)
        # An explicit terminal EOF lets a mistaken extra prompt fail without hanging.
        os.write(master, (answers + "\x04").encode("ascii"))
        return subprocess.run(
            [sys.executable, "-c", START_SHELL, str(terminal), SH, "-s", "--", *options],
            pass_fds=(terminal,),
            input=source,
            cwd=root,
            env={**os.environ, "PATH": str(root / "bin"), "FAKE_ROOT": str(root), **settings},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    finally:
        os.close(terminal)
        os.close(master)
