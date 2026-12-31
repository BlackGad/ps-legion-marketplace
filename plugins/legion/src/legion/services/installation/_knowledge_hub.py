import json
import shutil
from os.path import lexists
from pathlib import Path
from typing import Literal

from legion.core import _files
from legion.core._backup import move_to_backup
from legion.core._home import (
    full_path,
    home_path,
    is_reparse,
    owner_path_safe,
    resolve_directory,
    same_path,
)
from legion.core._run import RunResult, run_command
from legion.core._validate import read_text

HUB_PATH = "~/.legion/knowledge"
UNSAFE_HUB = "Legion cannot safely prepare the knowledge hub."
HUB_FILES = {
    "wikis.json": '{\n  "default": "<HUB>",\n  "wikis": {"hub": {"path": "<HUB>", "description": "Global knowledge base"}},\n  "local_wikis": []\n}\n',
    "_index.md": "# Knowledge hub\n\n| Wiki | Description |\n| --- | --- |\n",
    "log.md": "# Knowledge hub log\n",
}


class KnowledgeError(ValueError):
    pass


class KnowledgeGitError(KnowledgeError):
    def __init__(self, operation: str, result: RunResult) -> None:
        super().__init__(f"git failed: {result.error.strip()}")
        self.operation = operation
        self.exit_code = result.exit_code


def is_repository(home: Path) -> bool:
    return (home_path(HUB_PATH, home) / ".git").exists()


def hub_status(home: Path) -> Literal["ready", "missing", "invalid"]:
    hub = home_path(HUB_PATH, home)
    if not hub.exists():
        return "missing"
    if registry_status(home) == "ready" and _hub_files_ready(hub):
        return "ready"
    return "invalid"


def _hub_files_ready(hub: Path) -> bool:
    return (hub / "topics").is_dir() and all((hub / name).is_file() for name in HUB_FILES)


def registry_status(home: Path) -> Literal["ready", "missing", "damaged", "unavailable"]:
    path = home_path(HUB_PATH, home) / "wikis.json"
    try:
        registry = json.loads(read_text(path))
    except FileNotFoundError:
        return "missing"
    except (ValueError, RecursionError):
        return "damaged"
    except OSError:
        return "unavailable"
    return "ready" if isinstance(registry, dict) and isinstance(registry.get("wikis"), dict) else "damaged"


def can_prepare_hub(home: Path) -> bool:
    hub = home_path(HUB_PATH, home)
    folders = [hub, hub / "topics"]
    return (
        registry_status(home) != "unavailable"
        and all(owner_path_safe(path, home) and (not lexists(path) or path.is_dir()) for path in folders)
        and all(owner_path_safe(hub / name, home) and (not lexists(hub / name) or (hub / name).is_file()) for name in HUB_FILES)
    )


def _pointer(path: Path) -> dict[str, object]:
    try:
        data = json.loads(read_text(path))
    except FileNotFoundError:
        return {}
    except ValueError as error:
        raise KnowledgeError(str(error)) from error
    if not isinstance(data, dict):
        raise KnowledgeError("llm-wiki config must be a JSON object")
    return data


def _hub_value(data: dict[str, object]) -> object:
    return data.get("hub_path") or data.get("resolved_path")


def needs_initialization(home: Path, *, repair_registry: bool) -> bool:
    hub = home_path(HUB_PATH, home)
    registry = registry_status(home)
    if not _hub_files_ready(hub) or registry == "unavailable" or (registry == "damaged" and repair_registry):
        return True
    if not can_prepare_hub(home):
        return False
    try:
        if not _hub_value(_pointer(home / ".config/llm-wiki/config.json")):
            return True
        if shutil.which("git") is None:
            return False
        return not (_is_own_repository(hub) and _has_head(hub))
    except (OSError, KnowledgeError):
        return True


def _matches(value: object, home: Path, *, follow_links: bool = True) -> bool:
    resolve = resolve_directory if follow_links else full_path
    return isinstance(value, str) and same_path(resolve(home_path(value, home)), resolve(home_path(HUB_PATH, home)))


def _write_pointer(path: Path, data: dict[str, object], previous: dict[str, object]) -> None:
    _files.write_bytes(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), verify=lambda: _pointer(path) == previous)


def _git(hub: Path, *args: str) -> RunResult:
    return run_command(shutil.which("git") or "git", args, cwd=hub)


def _has_identity(hub: Path) -> bool:
    return all(_git(hub, "config", key).output.strip() for key in ("user.name", "user.email"))


def _run(hub: Path, *args: str) -> None:
    result = _git(hub, *args)
    if result.exit_code != 0:
        raise KnowledgeGitError(args[0], result)


def _is_own_repository(hub: Path) -> bool:
    result = _git(hub, "rev-parse", "--show-toplevel")
    return result.exit_code == 0 and same_path(resolve_directory(Path(result.output.strip())), resolve_directory(hub))


def _has_head(hub: Path) -> bool:
    return _git(hub, "rev-parse", "--verify", "HEAD").exit_code == 0


def _track(home: Path, hub: Path, lines: list[str]) -> bool:
    if shutil.which("git") is None:
        lines.append("knowledge: git is not installed, so the hub has no history yet (knowledge still works)")
        return False
    own = _is_own_repository(hub)
    if own and _has_head(hub):
        lines.append("skip: knowledge hub git repository (already done)")
        return False
    if not own:
        _run(hub, "init")
    ignore = hub / ".gitignore"
    if not owner_path_safe(ignore, home):  # Git does not follow a linked ignore file, and replacing it would drop the link.
        raise KnowledgeError(UNSAFE_HUB)
    original = _files.read_if_present(ignore)
    existing = original or b""
    if b".sessions/" not in existing.splitlines():
        separator = b"" if not existing or existing.endswith(b"\n") else b"\n"
        _files.write_bytes(ignore, existing + separator + b".sessions/\n", new_mode=0o644, verify=_files.unchanged(ignore, original))
    if not _has_identity(hub):
        _run(hub, "config", "user.name", "legion")
        _run(hub, "config", "user.email", "legion@localhost")
    _run(hub, "add", "-A")
    _run(hub, "commit", "-m", "chore: start the knowledge hub history")
    lines.append("done: knowledge hub git repository")
    return True


def initialize(home: Path, lines: list[str], *, repair_registry: bool = False) -> bool:
    hub = home_path(HUB_PATH, home)
    if not can_prepare_hub(home):
        raise KnowledgeError(UNSAFE_HUB)
    changed = not (hub / "topics").is_dir()
    (hub / "topics").mkdir(parents=True, exist_ok=True)
    if repair_registry and registry_status(home) == "damaged":
        registry = hub / "wikis.json"
        backup = move_to_backup(home, registry)
        try:
            _files.write_bytes(registry, HUB_FILES[registry.name].encode("utf-8"), verify=_files.unchanged(registry, None))
        except OSError:
            if not lexists(registry):
                _files.move(backup, registry)
            raise
        changed = True
    for name, content in HUB_FILES.items():
        try:
            with (hub / name).open("x", encoding="utf-8") as stream:
                stream.write(content)
            changed = True
        except FileExistsError:
            pass
    lines.append("done: knowledge hub" if changed else "skip: knowledge hub (already done)")

    tracked = _track(home, hub, lines)

    path = home / ".config/llm-wiki/config.json"
    data = _pointer(path)
    value = _hub_value(data)
    if not value:
        _write_pointer(path, {**data, "hub_path": HUB_PATH}, data)
        lines.append("done: llm-wiki hub pointer")
        changed = True
    elif _matches(value, home):
        lines.append("skip: llm-wiki hub pointer (already done)")
    else:
        lines.append(f"knowledge: keeping the existing llm-wiki hub pointer to {value}")
    return changed or tracked


def purge(home: Path, lines: list[str]) -> None:
    hub = home_path(HUB_PATH, home)
    if is_reparse(hub.parent):
        return  # Handover removes the parent link, leaving the hub in place.
    follow_links = not is_reparse(hub)
    path = home / ".config/llm-wiki/config.json"
    try:
        data = _pointer(path)
        if _matches(_hub_value(data), home, follow_links=follow_links):
            remaining = {key: value for key, value in data.items() if key not in ("hub_path", "resolved_path") or not _matches(value, home, follow_links=follow_links)}
            if remaining:
                _write_pointer(path, remaining, data)
            else:
                _files.delete_file(path, missing_ok=True, verify=lambda: _pointer(path) == data)
    except (OSError, KnowledgeError) as error:
        lines.append(f"knowledge: could not clean up the llm-wiki pointer: {error}")
