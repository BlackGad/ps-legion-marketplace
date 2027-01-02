import json
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class MemberOptions(BaseModel):
    mode: Literal["Full access", "Limited"] = Field("Full access", title="Mode", description="A Limited member cannot run commands. Use it for reviews and small edits.")


def start(request: dict, options: MemberOptions) -> dict:
    run = Path(request["run"])
    skills = request["member_skills"]
    files = ", ".join(f"`{Path(folder) / 'SKILL.md'}`" for folder in skills)
    prompt = f"Read the staged brief at {run / 'brief.md'} to the end and follow its task. Name every refused action in your report. Read the skills named in the brief at {files}."
    limited = options.mode == "Limited"
    if limited:
        prompt = f"Write files only under repo, out and tmp in {run}. Any other write ends the run without a report. {prompt}"
    args = ["-p", prompt, "--output-format", "stream-json", "--no-server"]
    session = request["resume"]
    if session is not None:
        args.extend(["--conversation", session])
    if request["model"]:
        args.extend(["--model", request["model"]])
    if request.get("effort"):
        args.extend(["--effort", request["effort"]])

    settings: dict = {"useG1Credits": False}
    special = "*?[]{}(),\"'" + ("\\" if sys.platform != "win32" else "")

    def literal(path: str) -> bool:
        return path.isprintable() and not any(char in path for char in special)

    if limited:
        reads = [str(run), *skills]
        folders = {run / name for name in ("repo", "out", "tmp")}
        writes = [path for path in request["writable"] if Path(path) in folders]
        if not all(map(literal, [*reads, *writes])):
            sys.exit(
                "Antigravity CLI needs literal folder names for Limited permissions. "
                "Use folders without quotes or permission pattern characters for the run and packaged skills, or choose another member tool."
            )

        settings.update(
            # Select Default mode because Auto can create files outside the write grants.
            agentMode="",
            toolPermission="request-review",
            allowNonWorkspaceAccess=False,
            permissions={
                "allow": [*(f"read_file({path})" for path in reads), *(f"write_file({path})" for path in writes)],
                "ask": [],
                "deny": ["command(*)", "mcp(*)", "read_url(*)", "execute_url(*)"],
            },
        )
    else:
        args.extend(["--add-dir", str(run), "--dangerously-skip-permissions"])
        settings["permissions"] = {"allow": [f"read_file({path})" for path in skills if literal(path)]}
    args.extend(["--settings", json.dumps(settings)])
    plan = {"args": args, "stdin": "none", "fallback": "report", "limited": limited}
    if session is not None:
        plan["session"] = session
    return plan


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        if not isinstance(request, dict) or request.get("call") != "start":
            sys.exit("expected a start call")
        reply = start(request, MemberOptions.model_validate(request["options"]))
    except (KeyError, ValueError, TypeError):
        sys.exit("invalid start request")
    json.dump(reply, sys.stdout)
