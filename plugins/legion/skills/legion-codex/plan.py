"""
Dispatch plan for Legion: reads the request JSON on stdin, prints the {args, stdin, fallback} plan.

Standard library only. It never starts the tool and never sees credentials.
"""

import json
import sys

TEXT_FIELDS = ("brief", "report", "worktree")


def read_request() -> dict:
    try:
        request = json.load(sys.stdin)
    except ValueError:
        sys.exit("request is not valid JSON")
    if not isinstance(request, dict):
        sys.exit("request must be a JSON object")
    for name in TEXT_FIELDS:
        if not isinstance(request.get(name), str) or not request[name]:
            sys.exit(f"{name} must be a non-empty string")
    for name in ("model", "resume"):
        if name not in request:
            sys.exit(f"{name} is required (a non-empty string or null)")
        value = request[name]
        if value is not None and (not isinstance(value, str) or not value):
            sys.exit(f"{name} must be a non-empty string or null")
    return request


def plan(request: dict) -> dict:
    last = request["report"] + ".last.md"
    model = ["-m", request["model"]] if request["model"] else []
    if request["resume"]:
        args = ["exec", "resume", *model, "--dangerously-bypass-approvals-and-sandbox", "-o", last, request["resume"], "-"]
    else:
        args = ["exec", *model, "--dangerously-bypass-approvals-and-sandbox", "-C", request["worktree"], "-o", last, "-"]
    return {"args": args, "stdin": "brief", "fallback": last}


print(json.dumps(plan(read_request())))
