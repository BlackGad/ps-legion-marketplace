import json
import os
import re
import sys
from pathlib import Path
from uuid import uuid4


def main() -> int:
    launch = os.environ.get("LEGION_LAUNCH_ID", "")
    profile = Path(os.environ.get("CLAUDE_CONFIG_DIR", ""))
    if (
        not re.fullmatch(r"[0-9a-f]{32}", launch)
        or os.environ.get("LEGION_OVERSEER_WINDOW") != launch
        or os.environ.get("LEGION_ROLE", "").lower() == "member"
        or os.environ.get("LEGION_TASK")
        or os.environ.get("LEGION_PAIRING")
        or not profile.is_absolute()
    ):
        return 0

    path = profile / f".legion-wake-{launch}"
    pending = path.with_suffix(".pending")
    try:
        event = json.load(sys.stdin)
        match event["hook_event_name"]:
            case "SessionStart":
                path.touch(mode=0o600)
                print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "watchPaths": [str(path)]}}))
            case "SessionEnd":
                path.unlink(missing_ok=True)
                pending.unlink(missing_ok=True)
            case "FileChanged":
                if Path(event["file_path"]).resolve() != path.resolve():
                    return 0
                claimed = path.with_suffix(f".{uuid4().hex}")
                pending.rename(claimed)
                try:
                    signal = json.loads(claimed.read_text(encoding="utf-8"))
                finally:
                    claimed.unlink(missing_ok=True)
                if signal["thread"] == event["session_id"] and signal["message"]:
                    print(signal["message"], file=sys.stderr)
                    return 2
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
