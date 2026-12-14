"""
Dispatch plan for Legion: reads the request JSON on stdin, prints the {args, stdin, fallback} plan.

Standard library only. It never starts the tool and never sees credentials.
"""

import json
import sys

TEXT_FIELDS = ("brief", "report", "worktree", "run")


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
    resume = [f"--resume={request['resume']}"] if request["resume"] else []
    model = ["--model", request["model"]] if request["model"] else []
    words = f"Read and follow the task in {request['brief']}. If a read is refused, name the refused path in the report at {request['report']}."
    args = [*resume, *model, "-p", words, "-s", "--allow-all-tools", "--deny-tool=shell(git push)", f"--add-dir={request['run']}"]
    return {"args": args, "stdin": "none", "fallback": request["report"] + ".stdout.md"}


print(json.dumps(plan(read_request())))
