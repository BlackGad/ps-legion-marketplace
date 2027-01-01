import json
import sys
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal

from pydantic import BaseModel, Field


class MemberOptions(BaseModel):
    format: Literal["plain", "compact"] = Field("plain", title="Format", description="How the sample client prints its answer.")
    mode: Literal["Full access", "Limited"] = Field("Full access", title="Mode", description="What a member may write on this computer.")


def start(request: dict, options: MemberOptions) -> dict:
    run = request["run"]
    folder = PurePosixPath(run) if run.startswith("/") else PureWindowsPath(run)
    session = request["resume"]
    args = ["reopen", session] if session else ["work"]
    if effort := request.get("effort"):
        args.extend(["--effort", effort])
    if options.format == "compact":
        args.append("--compact")
    answer = {"args": [*args, "--brief", str(folder / "brief.md")], "stdin": "none", "fallback": "stdout", **({"session": session} if session else {})}
    if options.mode == "Limited" and request["writable"] is not None:
        answer["limited"] = True
    return answer


if __name__ == "__main__":
    request = json.load(sys.stdin)
    if request["call"] != "start":
        sys.exit("expected a start call")
    print(json.dumps(start(request, MemberOptions.model_validate(request["options"]))))
