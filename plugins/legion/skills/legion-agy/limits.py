from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from legion.core._settings_models import Agent
    from legion.services.accounts._account_command import AccountCommand
    from legion.services.limits._models import LimitRow
    from legion.services.limits.limit_probes import Measurement
    from legion.services.limits.limit_probes._stdio import Stdio


LABEL, TITLE, ICON = "Antigravity", "Antigravity CLI", "🟢"
BAR_WINDOWS = (("5h",), ("weekly",), None)
BAR_SCOPES = {}
ARGUMENTS = ("usage", "--json")
FRAMED = False


def bar_scope(rows: list[LimitRow]) -> str | None:
    # Groups arrive together. Keep the first group on a tie.
    group = None
    lowest = 101
    for row in rows:
        left = row.left
        if left.endswith("%") and (percent := int(left[:-1])) < lowest:
            lowest = percent
            group = row.limit_id
    return group


def local_preflight(agent: Agent, home: Path) -> str | None:
    from legion.core import _run  # noqa: PLC0415
    from legion.services.accounts._account_command import account_command  # noqa: PLC0415
    from legion.services.accounts._launchers import LauncherError  # noqa: PLC0415

    try:
        command = account_command(agent, home)
        words = command.words(["login", "--status"])
        with tempfile.TemporaryDirectory(prefix="legion-login-") as folder:
            status = subprocess.run(  # noqa: S603 - The account program and fixed login arguments.
                _run._native_command(words[0], words[1:]),
                cwd=folder,
                env=command.environment(probe=Path(folder)),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=_run.hidden_creation_flags(),
                check=False,
            ).returncode
    except (LauncherError, OSError, ValueError, subprocess.SubprocessError):
        status = None
    if status == 1:
        return f"{agent.id} is signed out. Run legion account signin {agent.id}"
    if status != 0:
        return f"{agent.id} login status unknown"
    return None


def probe_command(command: AccountCommand, deadline: float) -> list[str]:
    from legion.core import _run  # noqa: PLC0415
    from legion.services.dispatch._security import SecurityError  # noqa: PLC0415
    from legion.services.dispatch._tool_version import require_local_member_version  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import MAX_REPLY, ProbeError  # noqa: PLC0415

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ProbeError("check timed out")
    try:
        with _run.bound_commands(remaining):
            require_local_member_version(command.tool, command.program)
    except SecurityError:
        if time.monotonic() >= deadline:
            raise ProbeError("check timed out") from None
        raise ProbeError("could not prepare the probe") from None
    if time.monotonic() >= deadline:
        raise ProbeError("check timed out")
    usage = _run._native_command(str(command.program), [*command.prefix, *ARGUMENTS])
    return [sys.executable, "-I", __file__, str(MAX_REPLY), json.dumps(usage)]


def read_pipe(pipe: Stdio) -> Measurement:
    from legion.services.limits._models import LimitRow  # noqa: PLC0415
    from legion.services.limits.limit_probes._shared import Measurement, identified, instant, number, object_fields  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import ProbeError  # noqa: PLC0415

    root = pipe.receive()
    if root.get("status") != "SUCCESS":
        raise ProbeError("check rejected by the tool")
    command = object_fields(root.get("command"))
    groups = object_fields(command.get("data")).get("groups")
    if not isinstance(groups, list):
        raise ProbeError("unreadable reply")

    rows = []
    names = set()
    for group in groups:
        fields = object_fields(group)
        name = fields.get("name")
        buckets = fields.get("buckets")
        if not identified(name) or not name.isprintable() or name in names or not isinstance(buckets, list):
            raise ProbeError("unreadable reply")
        names.add(name)
        windows = set()
        for bucket in buckets:
            fields = object_fields(bucket)
            window = fields.get("window")
            if not identified(window) or window in windows:
                raise ProbeError("unreadable reply")
            if window not in ("5h", "weekly"):
                continue
            windows.add(window)
            fraction = number(fields.get("remaining_fraction"))
            if fraction is None or not 0 <= fraction <= 1:
                raise ProbeError("unreadable reply")
            used = 100 - round(100 * fraction)
            rows.append(LimitRow(limit_id=name, window=window, used=f"{used}%", reset_at=instant(fields.get("reset_time"))))
    return Measurement(rows, time.time(), {})


if __name__ == "__main__":
    # Keep the CLI in the supervised process group. Publish one reply only after a successful exit.
    limit = int(sys.argv[1])
    with subprocess.Popen(json.loads(sys.argv[2]), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as process:  # noqa: S603 - The account program and fixed usage arguments.
        assert process.stdout is not None
        output = process.stdout.read(limit + 1)
        if len(output) > limit:
            process.kill()
            sys.exit(1)
        if process.wait():
            print('{"status":"ERROR"}')
        else:
            # Validate the entire document before joining lines, preserving decimal precision.
            json.loads(output)
            sys.stdout.buffer.write(b" ".join(output.splitlines()) + b"\n")
