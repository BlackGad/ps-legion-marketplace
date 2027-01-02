import json
import re

from conftest import REPO

PLUGIN = REPO / "plugins/legion"
SOURCE = PLUGIN / "src/legion"
PACKED_LIBRARIES = {"mermaid.min.js", "swagger-ui-bundle.js"}
ALLOWED_COUNTS = {
    "cli/_tool_commands.py": 1,
    "core/_exchange_tools.py": 3,
    "core/_member_mode.py": 1,
    "host/_api.py": 10,
    "reports/_proofs.py": 1,
    "services/accounts/_launchers.py": 1,
    "services/installation/_handover.py": 3,
    "services/lifecycle/_targets.py": 2,
    "services/runs/_named_run.py": 1,
    "services/workers/_deploy.py": 3,
    "services/workers/_ssh.py": 6,
}


def test_general_code_does_not_add_tool_names() -> None:
    names: set[str] = set()
    for path in (PLUGIN / "skills").glob("*/tool.json"):
        tool = json.loads(path.read_bytes())
        names.update(name.lower() for name in (tool["id"], tool["command"], tool["displayName"].split()[0]))
    # Match across underscores and digits. Names inside one word, including CamelCase, are outside this check.
    pattern = re.compile(r"(?<![a-z])(?:" + "|".join(map(re.escape, sorted(names))) + r")(?![a-z])", re.IGNORECASE | re.ASCII)
    counts = {}
    for path in SOURCE.rglob("*"):
        if path.suffix not in {".py", ".js", ".html", ".css"} or path.name in PACKED_LIBRARIES:
            continue
        if count := len(pattern.findall(path.read_text(encoding="utf-8-sig"))):
            counts[path.relative_to(SOURCE).as_posix()] = count
    changes = [
        f"{path}: expected {ALLOWED_COUNTS.get(path, 0)}, found {counts.get(path, 0)}" for path in sorted(counts.keys() | ALLOWED_COUNTS.keys()) if counts.get(path, 0) != ALLOWED_COUNTS.get(path, 0)
    ]
    advice = "Move new tool names into the tool's skill. If an existing reference was removed, lower its allowed count. If a listed file moved, move its count to the new path."
    assert not changes, "\n".join([advice, *changes])
