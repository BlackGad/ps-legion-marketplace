from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, IO

if TYPE_CHECKING:
    from legion.services.accounts._account_command import AccountCommand
    from legion.services.limits.limit_probes import Measurement
    from legion.services.limits.limit_probes._stdio import Stdio

LABEL = "Antigravity"
GROUP_BY_LIMIT_ID = True
TABLE_WINDOWS = [["5h"], ["weekly"], []]
WINDOW_SCOPES = {"Gemini Models": None, "Third-Party Models": None}
ARGUMENTS = ("usage", "--json")
FRAMED = False
OUTPUT_STREAM = "stream.py"


def probe_command(command: AccountCommand, _deadline: float) -> list[str]:
    from legion.core._run import native_command  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import MAX_REPLY  # noqa: PLC0415

    usage = native_command(str(command.program), [*command.prefix, *ARGUMENTS])
    status = native_command(str(command.program), [*command.prefix, "login", "--status"])
    return [sys.executable, "-I", __file__, str(MAX_REPLY), json.dumps(usage), json.dumps(status)]


def read_pipe(pipe: Stdio) -> Measurement:
    from legion.services.limits.limit_probes import LimitRow, Measurement, ProbeError  # noqa: PLC0415
    from legion.services.limits.limit_probes._shared import identified, instant, number, object_fields  # noqa: PLC0415

    reply = pipe.receive()
    if reply.get("signedIn") is False:
        raise ProbeError("not signed in")
    if reply.get("status") != "SUCCESS":
        raise ProbeError("check rejected by the tool")
    command = object_fields(reply.get("command"))
    groups = object_fields(command.get("data")).get("groups")
    if not isinstance(groups, list):
        raise ProbeError("unreadable reply")

    rows = []
    for group in groups:
        fields = object_fields(group)
        name = fields.get("name")
        buckets = fields.get("buckets")
        if not identified(name) or not name.isprintable():
            raise ProbeError("unreadable reply")
        if name == "Third-Party Models" and buckets == []:
            continue
        if not isinstance(buckets, list):
            buckets = []
        group_rows = []
        for bucket in buckets:
            fields = object_fields(bucket)
            window = fields.get("window")
            if window not in ("5h", "weekly"):
                continue
            fraction = number(fields.get("remaining_fraction"))
            if fraction is None or not 0 <= fraction <= 1:
                group_rows.append(LimitRow(limit_id=name, window=window, status="no readable percentage", reset_at=instant(fields.get("reset_time"))))
                continue
            used = 100 - round(100 * fraction)
            group_rows.append(LimitRow(limit_id=name, window=window, used=f"{used}%", reset_at=instant(fields.get("reset_time"))))
        if not group_rows and name in WINDOW_SCOPES:
            group_rows = [LimitRow(limit_id=name, window=window, status="no readable windows") for window in ("5h", "weekly")]
        rows.extend(group_rows)
    account = reply.get("account")
    return Measurement(rows, time.time(), {}, identity=[account] if identified(account) else None)


def read_bounded(stream: IO[bytes], process: subprocess.Popen[bytes], limit: int) -> bytes | None:
    data = stream.read(limit + 1)
    if len(data) > limit:
        process.kill()
        return None
    return data


def capture(command: list[str], limit: int) -> subprocess.CompletedProcess[bytes]:
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:  # noqa: S603 - Selected tool and fixed arguments.
        assert process.stdout is not None
        assert process.stderr is not None
        # Drain both pipes together so a full warning stream cannot block the reply.
        with ThreadPoolExecutor(max_workers=1) as reader:
            warnings = reader.submit(read_bounded, process.stderr, process, limit)
            output = read_bounded(process.stdout, process, limit)
            error = warnings.result()
        if output is None or error is None:
            return subprocess.CompletedProcess(command, 1, b"", b"")
        return subprocess.CompletedProcess(command, process.wait(), output, error)


if __name__ == "__main__":
    limit = int(sys.argv[1])
    usage = capture(json.loads(sys.argv[2]), limit)
    if usage.returncode == 1 and b"Please sign in to view account usage" in usage.stderr:
        print('{"signedIn":false}')
    elif usage.returncode:
        print('{"status":"ERROR"}')
    else:
        reply = json.loads(usage.stdout)
        status = capture(json.loads(sys.argv[3]), limit)
        text = status.stdout.decode("utf-8", errors="replace")
        account = re.search(r"^Signed in as ([\w.+%-]+@[\w.-]+)(?: \([^\r\n()]+\)\.)?\r?$", text, re.MULTILINE)
        reply["account"] = account[1].rstrip(".").lower() if status.returncode == 0 and account else None
        print(json.dumps(reply))
