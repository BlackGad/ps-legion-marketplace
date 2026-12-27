import json
import os
import sys
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal

from pydantic import BaseModel, Field, ValidationError


LEGION_SERVER = (
    "-c",
    'mcp_servers.legion.command="legion"',
    "-c",
    'mcp_servers.legion.args=["mcp"]',
)


class MemberOptions(BaseModel):
    mode: Literal["Full rights", "Limited"] = Field("Full rights", title="Mode", description="What a member may write on this computer.", json_schema_extra={"platforms": ["win32"]})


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
    folder = PurePosixPath(run) if run.startswith("/") else PureWindowsPath(run)
    last = str(folder / "out" / "report.md.last.md")
    model = ["-m", request["model"]] if request["model"] else []
    writable = request["writable"] if options.mode == "Limited" else None
    rights = ["--dangerously-bypass-approvals-and-sandbox"]
    if writable is not None:
        roots = json.dumps([PureWindowsPath(place).as_posix() for place in writable], ensure_ascii=False)
        without_legion.extend(
            [
                "-c",
                'sandbox_mode="workspace-write"',
                "-c",
                'approval_policy="never"',
                "-c",
                'windows.sandbox="mxc"',
                "-c",
                "sandbox_workspace_write.network_access=true",
                "-c",
                f"sandbox_workspace_write.writable_roots={roots}",
            ]
        )
        rights = []
    if request["resume"]:
        args = [*without_legion, "exec", "resume", *model, *rights, "-o", last, request["resume"], "-"]
    else:
        args = [*without_legion, "exec", *model, *rights, "-C", str(folder / "repo"), "-o", last, "-"]
    answer = {"args": args, "stdin": "brief", "fallback": "last"}
    if request["resume"]:
        answer["session"] = request["resume"]
    if writable is not None:
        system = PureWindowsPath(os.environ.get("SYSTEMROOT") or r"C:\Windows") / "System32"
        answer["check"] = [*without_legion, "sandbox", "--", str(system / "cmd.exe"), "/d", "/c", "exit", "0"]
        answer["commits"] = "legion"
    return answer


if __name__ == "__main__":
    request = read_request()
    try:
        options = MemberOptions.model_validate(request.get("options"))
    except ValidationError:
        sys.exit("invalid member options")
    print(json.dumps(start(request, options)))
