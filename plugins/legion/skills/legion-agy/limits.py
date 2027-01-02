from __future__ import annotations

import json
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


def probe_command(command: AccountCommand, _deadline: float) -> list[str]:
    from legion.core._run import native_command  # noqa: PLC0415
    from legion.services.limits.limit_probes._stdio import MAX_REPLY  # noqa: PLC0415

    usage = native_command(str(command.program), [*command.prefix, *ARGUMENTS])
    return [sys.executable, "-I", __file__, str(MAX_REPLY), json.dumps(usage)]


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
    return Measurement(rows, time.time(), {})


def read_bounded(stream: IO[bytes], process: subprocess.Popen[bytes], limit: int) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        process.kill()
        sys.exit(1)
    return data


if __name__ == "__main__":
    limit = int(sys.argv[1])
    with subprocess.Popen(json.loads(sys.argv[2]), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:  # noqa: S603 - Selected tool and fixed arguments.
        assert process.stdout is not None
        assert process.stderr is not None
        # Drain both pipes together so a full warning stream cannot block the reply.
        with ThreadPoolExecutor(max_workers=1) as reader:
            warnings = reader.submit(read_bounded, process.stderr, process, limit)
            output = read_bounded(process.stdout, process, limit)
            error = warnings.result()
        code = process.wait()
        if code == 1 and b"Please sign in to view account usage" in error:
            print('{"signedIn":false}')
        elif code:
            print('{"status":"ERROR"}')
        else:
            sys.stdout.buffer.write(b" ".join(output.splitlines()) + b"\n")
