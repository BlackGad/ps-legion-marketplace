import json
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from uuid import uuid4

from pydantic import BaseModel, ValidationError


class MemberOptions(BaseModel):
    pass


def read_request() -> dict:
    try:
        request = json.load(sys.stdin)
    except ValueError:
        sys.exit("request is not valid JSON")
    if not isinstance(request, dict):
        sys.exit("request must be a JSON object")
    if request.get("call") != "start":
        sys.exit("expected a start call")
    if not isinstance(request.get("run"), str) or not request["run"]:
        sys.exit("run must be a non-empty string")
    try:
        MemberOptions.model_validate(request.get("options"))
    except ValidationError:
        sys.exit("invalid member options")
    for name in ("model", "resume"):
        if name not in request:
            sys.exit(f"{name} is required (a non-empty string or null)")
        value = request[name]
        if value is not None and (not isinstance(value, str) or not value):
            sys.exit(f"{name} must be a non-empty string or null")
    return request


def start(request: dict) -> dict:
    resume = request["resume"]
    session = resume or str(uuid4())
    if resume:
        descriptor = json.loads(Path(__file__).with_name("tool.json").read_bytes())
        session_arg = descriptor["memberResume"]["argumentPrefix"] + session
    else:
        session_arg = f"--session-id={session}"
    model = ["--model", request["model"]] if request["model"] else []
    run = request["run"]
    folder = PurePosixPath(run) if run.startswith("/") else PureWindowsPath(run)
    words = f"Read the staged brief at {folder / 'brief.md'} to the end and follow its task. If a read is refused, name the refused path in the report at {folder / 'out' / 'report.md'}."
    if resume:
        words = "This reopened session has a new task and a new staged brief. " + words
    directories = [f"--add-dir={path}" for path in [request["run"], *request.get("member_skills", [])]]
    args = [session_arg, *model, "-p", words, "-s", "--allow-all-tools", "--deny-tool=shell(git push)", *directories, "--disable-mcp-server", "legion"]
    return {"args": args, "stdin": "none", "fallback": "stdout", "session": session}


if __name__ == "__main__":
    print(json.dumps(start(read_request())))
