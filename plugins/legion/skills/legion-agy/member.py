import json
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class MemberOptions(BaseModel):
    mode: Literal["Full access", "Limited"] = Field("Full access", title="Mode", description="Only Full access works. Antigravity CLI cannot keep a Limited member inside its folders yet.")


def start(request: dict, options: MemberOptions) -> dict:
    if request["resume"] is not None:
        sys.exit("Antigravity CLI members cannot resume a session. Start a fresh task.")
    if options.mode == "Limited":
        sys.exit("Antigravity CLI cannot run a Limited member. Choose another tool, or Full access for Antigravity CLI.")

    run = Path(request["run"])
    skills = request["member_skills"]
    files = ", ".join(f"`{Path(folder) / 'SKILL.md'}`" for folder in skills)
    prompt = f"Read the staged brief at {run / 'brief.md'} to the end and follow its task. Name every refused action in your report. Read the skills named in the brief at {files}."
    args = ["-p", prompt, "--output-format", "json", "--no-server", "--add-dir", str(run), "--dangerously-skip-permissions"]
    if request["model"]:
        args.extend(["--model", request["model"]])
    args.extend(["--settings", json.dumps({"useG1Credits": False})])
    return {"args": args, "stdin": "none", "fallback": "report"}


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        if not isinstance(request, dict) or request.get("call") != "start":
            sys.exit("expected a start call")
        reply = start(request, MemberOptions.model_validate(request["options"]))
    except (KeyError, ValueError, TypeError):
        sys.exit("invalid start request")
    json.dump(reply, sys.stdout)
