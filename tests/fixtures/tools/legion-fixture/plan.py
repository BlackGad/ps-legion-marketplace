"""Sample client formats used by the fourth-tool rehearsal."""

import json
import sys
from pathlib import Path


def profile(folder: Path) -> tuple[Path, str]:
    return folder / "profile.ini", "[workspace]\nlogin_store=file\n"


def resume_arguments(session: str) -> list[str]:
    return ["reopen", session]


if __name__ == "__main__":
    request = json.load(sys.stdin)
    args = resume_arguments(request["resume"]) if request["resume"] else ["work"]
    print(json.dumps({"args": [*args, "--brief", request["brief"]], "stdin": "none", "fallback": request["report"] + ".txt"}))
