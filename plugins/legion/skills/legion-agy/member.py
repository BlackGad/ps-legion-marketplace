import json
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class MemberOptions(BaseModel):
    mode: Literal["Full access", "Limited"] = Field("Full access", title="Mode", description="A Limited member cannot run commands. Use it for reviews and small edits.")


def start(request: dict, options: MemberOptions) -> dict:
    if request["resume"] is not None:
        sys.exit("Antigravity CLI members cannot resume a session. Start a fresh task.")
    run = Path(request["run"])
    skills = request["member_skills"]
    files = ", ".join(f"`{Path(folder) / 'SKILL.md'}`" for folder in skills)
    prompt = f"Read the staged brief at {run / 'brief.md'} to the end and follow its task. Name every refused action in your report. Read the skills named in the brief at {files}."
    limited = options.mode == "Limited"
    if limited:
        prompt = f"Write files only under repo, out and tmp in {run}. Any other write ends the run without a report. {prompt}"
    args = ["-p", prompt, "--output-format", "json", "--no-server"]
    if request["model"]:
        args.extend(["--model", request["model"]])

    settings: dict = {"useG1Credits": False}
    if limited:
        reads = [str(run), *skills]
        folders = {run / name for name in ("repo", "out", "tmp")}
        writes = [path for path in request["writable"] if Path(path) in folders]
        special = "*?[]{}()," + ("\\" if sys.platform != "win32" else "")
        if any(not path.isprintable() or any(char in path for char in special) for path in [*reads, *writes]):
            sys.exit("Antigravity CLI needs literal folder names for Limited permissions.")

        deny = ["command(*)", "mcp(*)", "read_url(*)", "execute_url(*)"]
        if sys.platform in ("darwin", "linux"):
            for folder in ("/tmp", "/private/tmp"):  # noqa: S108 - Deny these paths.
                if not run.is_relative_to(folder):
                    deny.append(f"write_file({folder})")

        settings.update(
            toolPermission="request-review",
            allowNonWorkspaceAccess=False,
            permissions={
                "allow": [*(f"read_file({path})" for path in reads), *(f"write_file({path})" for path in writes)],
                "ask": [],
                "deny": deny,
            },
        )
    else:
        args.extend(["--add-dir", str(run), "--dangerously-skip-permissions"])
    args.extend(["--settings", json.dumps(settings)])
    return {"args": args, "stdin": "none", "fallback": "report", "limited": limited}


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        if not isinstance(request, dict) or request.get("call") != "start":
            sys.exit("expected a start call")
        reply = start(request, MemberOptions.model_validate(request["options"]))
    except (KeyError, ValueError, TypeError):
        sys.exit("invalid start request")
    json.dump(reply, sys.stdout)
