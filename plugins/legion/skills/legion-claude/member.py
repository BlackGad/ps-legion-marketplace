import json
import sys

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
    model = ["--model", request["model"]] if request["model"] else []
    resume = ["--resume", request["resume"]] if request["resume"] else []
    args = [
        "-p",
        *model,
        "--permission-mode",
        "bypassPermissions",
        "--strict-mcp-config",
        "--output-format",
        "stream-json",
        "--verbose",
        *resume,
    ]
    return {"args": args, "stdin": "brief", "fallback": "stdout", **({"session": request["resume"]} if resume else {})}


if __name__ == "__main__":
    print(json.dumps(start(read_request())))
