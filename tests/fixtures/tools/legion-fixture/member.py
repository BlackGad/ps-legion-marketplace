import json
import sys
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal

from pydantic import BaseModel, Field


class MemberOptions(BaseModel):
    format: Literal["plain", "compact"] = Field("plain", title="Format", description="How the sample client prints its answer.")


if __name__ == "__main__":
    request = json.load(sys.stdin)
    if request["call"] != "start":
        sys.exit("expected a start call")
    options = MemberOptions.model_validate(request["options"])
    run = request["run"]
    folder = PurePosixPath(run) if run.startswith("/") else PureWindowsPath(run)
    session = request["resume"]
    args = ["reopen", session] if session else ["work"]
    if options.format == "compact":
        args.append("--compact")
    print(json.dumps({"args": [*args, "--brief", str(folder / "brief.md")], "stdin": "none", "fallback": "stdout", **({"session": session} if session else {})}))
