import json
import sys
from pathlib import PurePosixPath, PureWindowsPath

from pydantic import BaseModel, ValidationError


LEGION_SERVER = (
    "-c",
    'mcp_servers.legion.command="legion"',
    "-c",
    'mcp_servers.legion.args=["mcp"]',
)


class MemberOptions(BaseModel):
    pass


def read_request() -> dict:
    try:
        request = json.load(sys.stdin)
    except ValueError:
        sys.exit("request is not valid JSON")
    if not isinstance(request, dict) or request.get("call") != "start":
        sys.exit("expected a start call")
    return request


def start(request: dict, options: MemberOptions) -> dict:  # noqa: ARG001 - This tool has no member options yet.
    # A member never loads the Legion server.
    without_legion = [*LEGION_SERVER, "-c", "mcp_servers.legion.enabled=false"]
    run = request["run"]
    folder = PurePosixPath(run) if run.startswith("/") else PureWindowsPath(run)
    last = str(folder / "out" / "report.md.last.md")
    model = ["-m", request["model"]] if request["model"] else []
    if request["resume"]:
        args = [*without_legion, "exec", "resume", *model, "--dangerously-bypass-approvals-and-sandbox", "-o", last, request["resume"], "-"]
    else:
        args = [*without_legion, "exec", *model, "--dangerously-bypass-approvals-and-sandbox", "-C", str(folder / "repo"), "-o", last, "-"]
    return {"args": args, "stdin": "brief", "fallback": "last", **({"session": request["resume"]} if request["resume"] else {})}


if __name__ == "__main__":
    request = read_request()
    try:
        options = MemberOptions.model_validate(request.get("options"))
    except ValidationError:
        sys.exit("invalid member options")
    print(json.dumps(start(request, options)))
