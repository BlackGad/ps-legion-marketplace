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
    if not isinstance(request, dict) or request.get("call") != "start":
        sys.exit("expected a start call")
    return request


def start(request: dict, options: MemberOptions) -> dict:  # noqa: ARG001 - This tool has no member options yet.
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
    request = read_request()
    try:
        options = MemberOptions.model_validate(request.get("options"))
    except ValidationError:
        sys.exit("invalid member options")
    print(json.dumps(start(request, options)))
