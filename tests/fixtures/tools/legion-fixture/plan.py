"""Sample client formats used by the fourth-tool rehearsal."""

import json
import sys
from pathlib import Path


def profile(folder: Path) -> tuple[Path, str]:
    return folder / "profile.ini", "[workspace]\nlogin_store=file\n"


def resume_arguments(session: str) -> list[str]:
    return ["reopen", session]


def plan(request: dict[str, str | None]) -> dict[str, object]:
    args = resume_arguments(request["resume"]) if request["resume"] else ["work"]
    return {"args": [*args, "--brief", request["brief"]], "stdin": "none", "fallback": f"{request['report']}.txt"}


if __name__ == "__main__":
    print(json.dumps(plan(json.load(sys.stdin))))
