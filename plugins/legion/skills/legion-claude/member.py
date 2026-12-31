import json
import sys
from pathlib import PureWindowsPath
from typing import Literal

from pydantic import BaseModel, Field, ValidationError


class MemberOptions(BaseModel):
    mode: Literal["Full access", "Limited"] = Field("Full access", title="Mode", description="On Windows, Limited restricts file edits. Shell commands keep full access.")


def read_request() -> dict:
    try:
        request = json.load(sys.stdin)
    except ValueError:
        sys.exit("request is not valid JSON")
    if not isinstance(request, dict) or request.get("call") != "start":
        sys.exit("expected a start call")
    return request


def limit_settings(run: str, writable: list[str]) -> dict:
    if not run.startswith("/"):
        folder = PureWindowsPath(run)
        git = f"//{folder.drive[0].lower()}/{'/'.join(folder.parts[1:])}/repo/.git"
        return {"permissions": {"blockWritesOutsideWorkingDirectories": True, "deny": [f"Edit({git}/**)"]}}
    git = f"/{run}/repo/.git"
    return {
        "permissions": {"blockWritesOutsideWorkingDirectories": True, "deny": [f"Edit({git}/config)", f"Edit({git}/hooks/**)"]},
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": True,
            "filesystem": {"allowWrite": writable},
            "network": {"allowLocalBinding": True},
        },
    }


def start(request: dict, options: MemberOptions) -> dict:
    model = ["--model", request["model"]] if request["model"] else []
    effort = request.get("effort")
    if effort is not None and effort not in ("low", "medium", "high", "xhigh", "max"):
        sys.exit("Claude Code effort must be low, medium, high, xhigh or max.")
    resume = ["--resume", request["resume"]] if request["resume"] else []
    writable = request["writable"] if options.mode == "Limited" else None
    limits = []
    if writable is not None:
        limits = ["--settings", json.dumps(limit_settings(request["run"], writable))]
        for place in writable:
            limits.extend(["--add-dir", place])
    args = [
        "-p",
        *model,
        *(["--effort", effort] if effort else []),
        "--permission-mode",
        "bypassPermissions",
        "--strict-mcp-config",
        *limits,
        "--output-format",
        "stream-json",
        "--verbose",
        *resume,
    ]
    answer = {"args": args, "stdin": "brief", "fallback": "stdout", **({"session": request["resume"]} if resume else {})}
    if writable is not None:
        answer.update(limited=True, minimum_version="2.1.314")
    return answer


if __name__ == "__main__":
    request = read_request()
    try:
        options = MemberOptions.model_validate(request.get("options"))
    except ValidationError:
        sys.exit("invalid member options")
    print(json.dumps(start(request, options)))
