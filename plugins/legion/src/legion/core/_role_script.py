import json
import os
import subprocess
import sys
from pathlib import Path

from pydantic import BaseModel

from legion.core._plugin import tool_file
from legion.core._run import hidden_creation_flags


def run_role_script[Reply: BaseModel](tool: str, name: str, cwd: Path, payload: dict[str, object], reply: type[Reply]) -> Reply:
    script = tool_file(tool, name)
    environment = {}
    if sys.platform == "win32" and "SYSTEMROOT" in os.environ:
        environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    failure = f"{tool} plan failed"
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", str(script)],
            input=json.dumps(payload).encode("ascii"),
            capture_output=True,
            cwd=cwd,
            env=environment,
            timeout=10,
            creationflags=hidden_creation_flags(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ValueError(f"{failure}: timed out") from None
    except OSError as error:
        raise ValueError(f"{failure}: {error}") from None
    if result.returncode:
        lines = result.stderr.decode("utf-8", errors="replace").splitlines()
        detail = "".join(char if char.isprintable() else " " for char in lines[0][:200]) if lines else f"exit {result.returncode}"
        raise ValueError(f"{failure}: {detail}")
    try:
        return reply.model_validate_json(result.stdout)
    except ValueError:
        raise ValueError(f"{failure}: invalid plan") from None
