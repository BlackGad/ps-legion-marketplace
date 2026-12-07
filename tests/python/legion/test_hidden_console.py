import os
import sys
import time
from pathlib import Path

import pytest

from legion.core._detach import spawn_detached
from legion.services.workers import _lifetime

PROBE = Path(__file__).with_name("console_probe.py")


# A console window of its own is what flashes on the owner's desktop: every process of a hidden run must have none.
@pytest.mark.skipif(sys.platform != "win32", reason="Windows console windows")
@pytest.mark.integration
@pytest.mark.parametrize("start", ["runner", "worker"])
def test_member_like_tree_owns_no_console_window(tmp_path: Path, start: str) -> None:
    out, done = tmp_path / "consoles", tmp_path / "done"
    command = [sys.executable, "-I", str(PROBE), "runner", str(out), str(done)]
    if start == "runner":
        spawn_detached(command, cwd=tmp_path, stdin=None, stdout=None, stderr=None, environment=os.environ)
    else:
        _lifetime.start_detached(command, cwd=tmp_path, env=os.environ)
    deadline = time.monotonic() + 30
    while not done.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert done.exists()
    assert out.read_text(encoding="utf-8").splitlines() == ["runner=False", "member=False"]
