import json
import os
import sys
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal

from pydantic import BaseModel, Field, ValidationError


LEGION_SERVER = [
    "-c",
    'mcp_servers.legion.command="legion"',
    "-c",
    'mcp_servers.legion.args=["mcp"]',
]


class MemberOptions(BaseModel):
    mode: Literal["Full access", "Limited"] = Field("Full access", title="Mode", description="What a member may write on this computer.")


def read_request() -> dict:
    try:
        request = json.load(sys.stdin)
    except ValueError:
        sys.exit("request is not valid JSON")
    if not isinstance(request, dict) or request.get("call") != "start":
        sys.exit("expected a start call")
    return request


def start(request: dict, options: MemberOptions) -> dict:
    # A member never loads the Legion server.
    without_legion = [*LEGION_SERVER, "-c", "mcp_servers.legion.enabled=false"]
    run = request["run"]
    windows = not run.startswith("/")
    folder = PureWindowsPath(run) if windows else PurePosixPath(run)
    last = str(folder / "out" / "report.md.last.md")
    model = ["-m", request["model"]] if request["model"] else []
    level = request.get("effort")
    effort = ["-c", f'model_reasoning_effort="{level}"'] if level else []
    writable = request["writable"] if options.mode == "Limited" else None
    rights = ["--dangerously-bypass-approvals-and-sandbox"]
    if writable is not None:
        roots = json.dumps([PureWindowsPath(place).as_posix() for place in writable] if windows else writable, ensure_ascii=False)
        without_legion.extend(
            [
                "-c",
                'sandbox_mode="workspace-write"',
                "-c",
                'approval_policy="never"',
                "-c",
                'windows.sandbox="mxc"' if windows else "sandbox_workspace_write.exclude_slash_tmp=true",
                "-c",
                "sandbox_workspace_write.network_access=true",
                "-c",
                f"sandbox_workspace_write.writable_roots={roots}",
            ]
        )
        rights = []
    if request["resume"]:
        args = [*without_legion, "exec", "resume", *model, *effort, *rights, "-o", last, request["resume"], "-"]
    else:
        args = [*without_legion, "exec", *model, *effort, *rights, "-C", str(folder / "repo"), "-o", last, "-"]
    answer = {"args": args, "stdin": "brief", "fallback": "last"}
    if request["resume"]:
        answer["session"] = request["resume"]
    if writable is not None:
        command = ["/usr/bin/true"]
        if windows:
            system = PureWindowsPath(os.environ.get("SYSTEMROOT") or r"C:\Windows") / "System32"
            command = [str(system / "cmd.exe"), "/d", "/c", "exit", "0"]
        answer["check"] = [*without_legion, "sandbox", "--", *command]
        answer["limited"] = True
    return answer


if __name__ == "__main__":
    request = read_request()
    try:
        options = MemberOptions.model_validate(request.get("options"))
    except ValidationError:
        sys.exit("invalid member options")
    print(json.dumps(start(request, options)))
