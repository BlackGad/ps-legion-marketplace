import json
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError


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
    resume = request["resume"]
    session = resume or str(uuid4())
    if resume:
        descriptor = json.loads(Path(__file__).with_name("tool.json").read_bytes())
        session_arg = descriptor["memberResume"]["argumentPrefix"] + session
    else:
        session_arg = f"--session-id={session}"
    model = ["--model", request["model"]] if request["model"] else []
    effort = ["--reasoning-effort", request["effort"]] if request.get("effort") else []
    run = request["run"]
    folder = PurePosixPath(run) if run.startswith("/") else PureWindowsPath(run)
    words = f"Read the staged brief at {folder / 'brief.md'} to the end and follow its task. If a read is refused, name the refused path in the report at {folder / 'out' / 'report.md'}."
    # Copilot asks before a command enters a folder that is not there yet, and nobody can answer.
    words += " Create a folder and enter it in two separate commands."
    if resume:
        words = "This reopened session has a new task and a new staged brief. " + words
    writable = request["writable"] if options.mode == "Limited" else None
    readable = request["readable"] if writable is not None else None
    # The run folder grant also makes the staged brief and inbox readable.
    directories = [f"--add-dir={path}" for path in [run, *(writable or []), *(readable or []), *request.get("member_skills", [])]]
    limits = ["--sandbox", "--no-ask-user"] if writable is not None else []
    args = [session_arg, *model, *effort, "-p", words, "-s", "--allow-all-tools", "--deny-tool=shell(git push)", *limits, *directories, "--disable-mcp-server", "legion"]
    answer = {"args": args, "stdin": "none", "fallback": "stdout", "session": session}
    if writable is not None:
        answer["limited"] = True
    return answer


if __name__ == "__main__":
    request = read_request()
    try:
        options = MemberOptions.model_validate(request.get("options"))
    except ValidationError:
        sys.exit("invalid member options")
    print(json.dumps(start(request, options)))
