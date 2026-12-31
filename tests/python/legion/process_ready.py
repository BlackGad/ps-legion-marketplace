import re
import subprocess
import time
from pathlib import Path
from typing import Optional

import pytest
from waiting import eventually


# Start the timeout being tested only after the child publishes readiness. A separate watchdog
# fails with the scaled deadline. run_command cleans up the tree when the error propagates.
# With `command`, only that CLI command is gated and keeps its short limit. The others get time for a slow start.
def timeout_after_ready(monkeypatch: pytest.MonkeyPatch, marker: Path, command: str = "") -> list[float]:
    communicate = subprocess.Popen.communicate
    ready: list[float] = []
    startup_checked = False

    def wait(process: subprocess.Popen[bytes], input: Optional[bytes] = None, timeout: Optional[float] = None) -> tuple[bytes, bytes]:
        nonlocal startup_checked
        if command not in " ".join(re.findall(r"[\w-]+", str(process.args))):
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
