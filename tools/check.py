import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UV = ["uv", "run", "--project", "plugins/legion", "--frozen", "--extra", "mcp", "--group", "dev"]
RUFF_PATHS = ["plugins/legion/src", "tests/python", "tests/integration", "tools", "tests/playground"]


def main(pytest_args: list[str]) -> int:
    env = os.environ.copy()
    env.setdefault("UV_PROJECT_ENVIRONMENT", str(REPO / ".legion/temp/python/env-gate"))
    if "LEGION_TEST_PWSH" not in env:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            print(f"FAILED to find pwsh in {REPO}", flush=True)
            return 1
        env["LEGION_TEST_PWSH"] = pwsh

    steps = (
        ("ruff check", [*UV, "ruff", "check", *RUFF_PATHS]),
        ("ruff format check", [*UV, "ruff", "format", "--check", *RUFF_PATHS]),
        ("pyright", [*UV, "pyright", "--project", "pyproject.toml"]),
        ("pytest", [*UV, "pytest", *pytest_args]),
        ("tests/run.ps1", [env["LEGION_TEST_PWSH"], "-NoProfile", "-File", "tests/run.ps1"]),
    )
    for name, command in steps:
        print(f"== {name}", flush=True)
        try:
            result = subprocess.run(command, cwd=REPO, env=env, check=False)  # noqa: S603 - The caller chooses PowerShell and pytest arguments.
        except OSError as error:
            print(error, file=sys.stderr, flush=True)
            print(f"FAILED at {name} (exit 1) in {REPO}", flush=True)
            return 1
        if result.returncode:
            print(f"FAILED at {name} (exit {result.returncode}) in {REPO}", flush=True)
            return result.returncode

    print(f"PASSED all checks in {REPO}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
