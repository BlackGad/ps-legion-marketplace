from pathlib import Path

from legion.core._run import run_command


def export_constraints(plugin: Path, uv: str, *, extras: list[str]) -> str:
    arguments = ["export", "--frozen", "--no-default-groups", "--no-emit-project", "--no-hashes"]
    for extra in extras:
        arguments.extend(["--extra", extra])
    result = run_command(uv, arguments, cwd=plugin, timeout=60)
    if result.exit_code != 0:
        raise RuntimeError(f"uv export failed for {plugin}: {result.error.strip()}")
    return result.output
