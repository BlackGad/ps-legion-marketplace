import subprocess
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Optional

import pytest
from waiting import eventually

from legion.core._run import native_command


# Start the timeout being tested only after the child publishes readiness. A separate watchdog
# fails with the scaled deadline. run_command cleans up the tree when the error propagates.
# With `command`, a program and its arguments, only that exact call is gated and keeps its short limit. The others get time for a slow start.
# `earlier_calls` lets that many calls pass with the same time for a slow start, and gates the next one.
def timeout_after_ready(monkeypatch: pytest.MonkeyPatch, marker: Path, command: Sequence[str] = (), *, earlier_calls: int = 0) -> list[float]:
    communicate = subprocess.Popen.communicate
    ready: list[float] = []
    startup_checked = False
    stalled = native_command(command[0], command[1:]) if command else None

    def wait(process: subprocess.Popen[bytes], input: Optional[bytes] = None, timeout: Optional[float] = None) -> tuple[bytes, bytes]:
        nonlocal startup_checked, earlier_calls
        if earlier_calls or (command and process.args != stalled):
            earlier_calls = max(earlier_calls - 1, 0)
            return communicate(process, input=input, timeout=None if timeout is None else max(timeout, 60))
        if not startup_checked:
            if command and (timeout is None or timeout > 60):
                pytest.fail(f"{command} got no short time limit: {timeout}")
            startup_checked = True
            eventually(marker.is_file, f"child readiness marker {marker.name}")
            ready.append(time.monotonic())
        return communicate(process, input=input, timeout=timeout)

    monkeypatch.setattr(subprocess.Popen, "communicate", wait)
    return ready
