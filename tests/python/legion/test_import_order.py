import json
import subprocess
import sys
from pathlib import Path

import legion

PACKAGE = Path(legion.__file__).parent

# Imports each module first, dropping every legion module from sys.modules before each one.
PROBE = """
import importlib
import json
import sys

failures = {}
for name in json.loads(sys.argv[1]):
    for loaded in [module for module in sys.modules if module == "legion" or module.startswith("legion.")]:
        del sys.modules[loaded]
    try:
        importlib.import_module(name)
    except Exception as error:
        failures[name] = f"{type(error).__name__}: {error}"
print(json.dumps(failures))
"""


def command_module_names() -> list[str]:
    names = []
    for source in (PACKAGE / "cli").rglob("*.py"):
        parts = source.relative_to(PACKAGE.parent).with_suffix("").parts
        if parts[-1] == "__main__":  # An entry point runs its program when imported.
            continue
        names.append(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
    return sorted(names)


def test_each_command_module_imports_first_in_a_fresh_interpreter() -> None:
    result = subprocess.run(
        [sys.executable, "-c", PROBE, json.dumps(command_module_names())],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    assert json.loads(result.stdout) == {}
