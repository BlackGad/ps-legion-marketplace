import os
import shutil
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

from legion.core import _validate
from legion.core import _files
from legion.core._home import (
    REQUIRED_FILES,
)
from legion.core._launch_record import GuardianLaunch
from legion.core._place import find_place
from legion.core._plugin import PLUGIN_ROOT
from legion.core._run import run_command
from legion.core._text import (
    OVERRIDES_HEADING,
    RULES_FILE_CHOICE,
    decode_text,
    encode_text,
    imports_rules,
)
from legion.services.context._context import read_prompt, required_reads
from legion.services.sessions._launch_session import current_guardian_launch
from legion.services.sessions._session_removed import SessionRemovedError
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores

PROJECT_FILE = Path(".legion/configuration/project.json")
REV_PARSE_SECONDS = 5
MISSING_REPOSITORY_SETUP = "This folder has no usable .legion setup. In a Git repository, legion repository setup creates it."
GENERATED_FILES = (
    *REQUIRED_FILES,
    "scripts/check-task.ps1",
    "state/history/.gitkeep",
)
SCAFFOLD_FOLDERS = ("docs/plans", "temp")
RULES_HEADING = "## legion orchestration"
SHARED_IGNORE_LINES = (".legion/temp/", ".legion/docs/")
EXCLUDE_LINE = ".legion/"
EDITS_FILE = ".legion/configuration/repository-edits.json"
RepositoryMode = Literal["none", "Private", "Shared"]


class RepositoryError(RuntimeError):
    pass


class ExternalEdit(BaseModel):
    appended: str
    created: bool = False


class RepositoryEdits(BaseModel):
    files: dict[str, list[ExternalEdit]] = Field(default_factory=dict)
    exclude: list[ExternalEdit] = Field(default_factory=list)


def repository_edits(repo: Path) -> RepositoryEdits:
    path = repo / EDITS_FILE
    refuse_links(repo, path)
    try:
        return RepositoryEdits.model_validate_json(read_optional(path)) if path.exists() else RepositoryEdits()
    except ValueError:
        raise RepositoryError("Cannot read the external edits recorded by repository setup") from None


def exclude_path(repo: Path) -> Path:
    name = git(repo, "rev-parse", "--git-path", "info/exclude", failure="Cannot find the repository exclude file", timeout=REV_PARSE_SECONDS).strip()
    path = Path(os.path.normpath(repo / name))
    refuse_links(path.parent.parent, path)
    return path


def contained_file(repo: Path, name: str) -> Path:
    path = Path(os.path.normpath(repo / name))
    if path == repo or not path.is_relative_to(repo):
        raise RepositoryError("The rules file must be inside the repository")
    return path


def git(repo: Path, *arguments: str, failure: str, timeout: float | None = None) -> str:
    result = run_command("git", ["--literal-pathspecs", "-C", str(repo), *arguments], timeout=timeout)
    if result.exit_code:
        raise RepositoryError(failure)
    return result.output


def read_optional(path: Path) -> str:
    return _validate.read_text(path) if path.exists() else ""


def reference(name: str) -> str:
    path = PLUGIN_ROOT / "skills/legion-overseer/references" / name
    if not path.is_file():
        raise RepositoryError(f"Required repository template is missing: {name}")
    text = _validate.read_text(path)
    if not text.strip():
        raise RepositoryError(f"Required repository template is empty: {name}")
    return text.replace("\r\n", "\n").replace("\r", "\n")


# `original` is what the caller read, or None for an absent file; a file that changed since is refused.
# An existing owner file keeps its BOM, encoding and newlines and is replaced whole; a new file is created with the umask's permissions.
def write_text(path: Path, text: str, original: bytes | None) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    if original is None:
        data = text.encode("utf-8")
        with path.open("xb") as stream:
            stream.write(data)
    else:
        data = encode_text(text, decode_text(original)[1], normalize_newlines=True)
        _files.write_bytes(path, data, verify=_files.unchanged(path, original))
    return data


def refuse_links(root: Path, path: Path) -> None:
    # A lexical walk is needed: resolve() would hide the link that redirects a write.
    # Path's stdlib predicates cover both symlinks and Windows junctions.
    for current in (path, *path.parents):
        if current == root:
            break
        if current.is_symlink() or current.is_junction():
            name = os.path.relpath(current, root)
            raise RepositoryError(f"{name} is a link; setup does not write through links")


def _check_links(repo: Path, destinations: list[Path], exclude: Optional[Path]) -> None:
    for destination in destinations:
        refuse_links(repo, destination)
    # In a linked worktree the exclude file lives outside the code tree.
    if exclude:
        refuse_links(exclude.parent.parent, exclude)


def rules_files() -> set[tuple[str, str | None]]:
    return {(name, tool.hooks.import_prefix) for tool in _validate.load_descriptors() if (name := tool.hooks.rules_file)}


def _rules_name(repo: Path, requested: Optional[str]) -> Optional[str]:
    if requested:
        return contained_file(repo, requested).relative_to(repo).as_posix()
    formats = rules_files()
    present = sorted({name for name, _ in formats if (repo / name).exists()})
    if len(present) < 2:
        return present[0] if present else None
    imports: set[tuple[str, str]] = set()
    for name, prefix in formats:
        if name not in present:
            continue
        refuse_links(repo, repo / name)
        text = read_optional(repo / name)
        for target in present:
            if prefix and target != name and imports_rules(text, prefix, target):
                imports.add((name, target))
    if len(targets := {target for _, target in imports}) == 1 and len(imports) == len(present) - 1:
        return targets.pop()
    raise RepositoryError("choose --rules-file: " + ", ".join(present))


def _status(repo: Path, path: Path) -> str:
    return git(repo, "status", "--porcelain", "-z", "--untracked-files=all", "--", str(path), failure=f"Cannot read the Git status of {path}")[:2]


def _missing_ignore(path: Path, lines: tuple[str, ...]) -> list[str]:
    return [line for line in lines if line not in read_optional(path).splitlines()]


def _append(path: Path, original: bytes | None, suffix: str) -> ExternalEdit:
    content = _content(original)
    if content and not content.endswith("\n"):
        suffix = "\n" + suffix
    write_text(path, content + suffix, original)
    return ExternalEdit(appended=suffix.replace("\r\n", "\n"), created=original is None)


def _content(original: bytes | None) -> str:
    return "" if original is None else decode_text(original)[0]


def _add_ignore(path: Path, lines: tuple[str, ...]) -> ExternalEdit | None:
    original = _files.read_if_present(path)
    present = _content(original).splitlines()
    missing = [line for line in lines if line not in present]
    return _append(path, original, "\n".join(missing) + "\n") if missing else None


def require_launch(launch: GuardianLaunch | None, place: Path | None = None) -> GuardianLaunch:
    if launch is None:
        message = f"no Guardian launch for {place}" if place is not None else "no Guardian launch"
        raise RepositoryError(f"{message}. Pass your call ID as `session`. If you lost it, call `overseer` with your short session ID to continue the same session and read its handoff.")
    return launch


def recheck_launch(sessions: SessionStore, launch: GuardianLaunch, place: Path | None) -> GuardianLaunch:
    try:
        if launch.open_chat:
            if sessions.session_removed(launch.session_id):
                raise SessionRemovedError(launch.session_id)
            return launch
        current = current_guardian_launch(sessions, launch)
    except ValueError as error:
        raise RepositoryError(str(error)) from None
    return require_launch(current, place)


def require_guardian(repo: Path | None, stores: Stores, caller: GuardianLaunch | None) -> GuardianLaunch:
    launch = recheck_launch(stores.sessions, require_launch(caller, repo), repo)
    require_context(repo, stores, launch)
    return launch


def require_context(repo: Path | None, stores: Stores, launch: GuardianLaunch) -> None:
    try:
        calls = required_reads(stores, launch, [find_place(repo, stores.home)] if repo is not None else [])
    except ValueError as error:
        raise RepositoryError(str(error)) from None
    if calls:
        raise RepositoryError(read_prompt(calls))


def _has_rules(path: Path) -> bool:
    return RULES_HEADING in read_optional(path).splitlines()


def _update_rules(path: Path) -> ExternalEdit | None:
    original = _files.read_if_present(path)
    content = _content(original)
    if RULES_HEADING in content.splitlines():
        return None
    return _append(path, original, ("\n" if content else "") + reference("rules-file-lines.md").rstrip() + "\n")


def _no_edits(repo: Path, path: Path) -> None:
    if _status(repo, path):
        raise RepositoryError(f"{path.relative_to(repo)} has uncommitted edits; commit or stash them before setup")


def _no_deleted(repo: Path, paths: list[Path]) -> None:
    for path in paths:
        status = _status(repo, path)
        if status and (status[0] in "DR" or status[1] == "D"):
            raise RepositoryError(f"{path.relative_to(repo)} was deleted and the deletion is not committed; commit or restore it before setup")


def _check_pending(repo: Path, generated: list[Path], ignore: Path, ignore_lines: tuple[str, ...], rules: Optional[Path]) -> None:
    if _missing_ignore(ignore, ignore_lines):
        _no_edits(repo, ignore)
    if rules and not _has_rules(rules):
        _no_edits(repo, rules)
    _no_deleted(repo, generated)


def _gate_text(command: str) -> str:
    return f"# Gate for this repository: one command, run after each task.\n$ErrorActionPreference = 'Stop'\n{command}\nexit $LASTEXITCODE\n"


def _workflow(rules: Optional[str], has_gate: bool, private: bool) -> str:
    choices = [
        RULES_FILE_CHOICE + (f"`{rules}`" if rules else "none"),
        "- Plans: `.legion/docs/plans`",
        "- Delivery: `merge-request`",
    ]
    if has_gate:
        choices.append("- Gate: `check-task.ps1`")
    text = reference("workflow-template.md").rstrip() + "\n\n" + "\n".join(choices) + "\n"
    if private:
        text += "\n" + reference("rules-file-lines.md").rstrip() + "\n"
        text += f"\n## {OVERRIDES_HEADING}\n"
    return text


def _index(has_gate: bool, command: Optional[str]) -> str:
    text = reference("scripts-index-template.md")
    example = next((line for line in text.splitlines() if line.startswith("| `check-task.ps1` |")), None)
    if example is None:
        raise RepositoryError("Required repository template is malformed: scripts-index-template.md")
    if not has_gate:
        return "\n".join(line for line in text.split("\n") if line.rstrip("\r") != example)
    runs = f"Runs `{command}`" if command else "Runs the gate script"
    return text.replace(example, f"| `check-task.ps1` | after each task | {runs} | none | exit code of the command |")


def _scaffold(legion: Path, mode: str, rules: Optional[str], gate: Optional[str], changed: list[Path]) -> list[str]:
    lines: list[str] = []
    kept: list[str] = []

    def create(name: str, text: str, note: str = "") -> None:
        path = legion / name
        if path.exists():
            kept.append(name)
        else:
            write_text(path, text, None)
            changed.append(path)
            lines.append(f"created .legion/{name}{note}")

    gate_path = legion / "scripts/check-task.ps1"
    matches_gate = bool(gate and (not gate_path.exists() or read_optional(gate_path) == _gate_text(gate)))
    if gate and not matches_gate:
        lines.append("skip: .legion/scripts/check-task.ps1 (exists; --gate not applied, edit the script to change the gate)")
    elif gate:
        create("scripts/check-task.ps1", _gate_text(gate), f" (gate: {gate})")
    elif gate_path.exists():
        kept.append("scripts/check-task.ps1")
    # Only the supplied command can describe the gate; never recover it by parsing a script.
    has_gate = gate_path.exists()
    create("configuration/project.json", reference("project-template.json"))
    create("configuration/workflow.md", _workflow(rules, has_gate, mode == "private"))
    create("scripts/index.md", _index(has_gate, gate if matches_gate else None))
    create("state/history/.gitkeep", "")
    for folder in SCAFFOLD_FOLDERS:
        (legion / folder).mkdir(parents=True, exist_ok=True)
    if changed:
        lines += [f"skip: .legion/{name} (already done)" for name in kept]
    return lines


def _pending(repo: Path, paths: list[Path], written: list[Path]) -> list[Path]:
    pending = []
    for path in paths:
        status = _status(repo, path)
        if not status:
            continue
        untracked = status == "??"
        staged = not untracked and status[0] != " "
        modified = not untracked and status[1] != " "
        if staged and modified:
            raise RepositoryError(f"{path.relative_to(repo)} has staged and unstaged changes; stage all of it or none before setup")
        if untracked or staged or path in written:
            pending.append(path)
    return pending


def _commit(repo: Path, identity_repo: Path, paths: list[Path]) -> None:
    names = [str(path) for path in paths]
    git(repo, "add", "--", *names, failure="Cannot stage setup files")
    identity = []
    for key in ("user.name", "user.email"):
        value = run_command("git", ["-C", str(identity_repo), "config", key])
        if not value.exit_code and value.output.strip():
            identity += ["-c", f"{key}={value.output.strip()}"]
    git(repo, *identity, "commit", "--quiet", "-m", "Set up legion orchestration", "--", *names, failure="Cannot commit setup files")


def _check_file_destinations(repo: Path, paths: list[Path]) -> None:
    for path in paths:
        if path.exists() and not path.is_file():
            raise RepositoryError(f"{path.relative_to(repo)} is not a regular file")


def _check_templates() -> None:
    for name in ("project-template.json", "workflow-template.md", "scripts-index-template.md", "rules-file-lines.md"):
        reference(name)
    _index(False, None)


def _check_shared_ignore(repo: Path, paths: list[Path]) -> None:
    for path in paths:
        tracked = git(repo, "ls-files", "--", str(path), failure="Cannot check tracked orchestration files")
        if tracked:
            continue
        ignored = run_command("git", ["-C", str(repo), "check-ignore", "-v", "--", str(path)])
        if ignored.exit_code == 0:
            raise RepositoryError(f"{path.relative_to(repo)} is ignored by {ignored.output.strip()}; remove the conflicting ignore rule before setup")


def code_root(repo: Path) -> Path:
    root = git(repo, "rev-parse", "--show-toplevel", failure="Repository setup needs a Git working tree", timeout=REV_PARSE_SECONDS).removesuffix("\n").removesuffix("\r")
    repo = Path(root).resolve()
    if os.path.normcase(repo.name) == os.path.normcase(".legion"):
        root = git(repo.parent, "rev-parse", "--show-toplevel", failure="Repository setup needs a Git working tree", timeout=REV_PARSE_SECONDS).removesuffix("\n").removesuffix("\r")
        repo = Path(root).resolve()
    return repo


def repository_mode(repo: Path) -> RepositoryMode:
    legion = repo / ".legion"
    if any(not (legion / file).is_file() for file in REQUIRED_FILES):
        return "none"
    private = (legion / ".git").exists()
    root = legion if private else repo
    paths = REQUIRED_FILES if private else [f".legion/{file}" for file in REQUIRED_FILES]
    executable = shutil.which("git")
    if executable is None:
        return "none"
    try:
        result = run_command(executable, ["-C", str(root), "ls-files", "--error-unmatch", "--", *paths], timeout=5)
    except OSError:
        return "none"
    if result.exit_code != 0:
        return "none"
    return "Private" if private else "Shared"


def _setup(repo: Path, mode: Literal["private", "shared"], gate: Optional[str], rules_file: Optional[str]) -> list[str]:
    repo = code_root(repo)
    legion = repo / ".legion"
    inner = legion / ".git"
    shared = mode == "shared"
    if shared and inner.exists():
        raise RepositoryError("This layout already has Private Git history")
    if not shared and git(repo, "ls-files", "--", ".legion", failure="Cannot check tracked orchestration files").strip():
        raise RepositoryError("The code repo already shares .legion (Shared)")
    rules = _rules_name(repo, rules_file)
    if shared and not rules:
        raise RepositoryError("Shared needs a rules file: choose --rules-file <file>")
    rules_path = repo / rules if rules else None
    ignore = (repo if shared else legion) / ".gitignore"
    ignore_lines = SHARED_IGNORE_LINES if shared else ("temp/", "docs/")
    generated = [legion / name for name in GENERATED_FILES]
    exclude = None if shared else exclude_path(repo)
    receipt = repo / EDITS_FILE
    files = [ignore, receipt, *generated, *([rules_path] if rules_path else [])]
    destinations = [legion, inner, *files, *(legion / folder for folder in SCAFFOLD_FOLDERS)]
    _check_links(repo, destinations, exclude)
    _check_file_destinations(repo, files)
    _check_templates()
    if shared:
        _check_shared_ignore(repo, [*generated, ignore, receipt])
    owner = repo if shared else legion
    if shared or inner.exists():
        _check_pending(owner, generated, ignore, ignore_lines, rules_path if shared else None)
    changed: list[Path] = []
    recorded = _files.read_if_present(receipt)
    edits = repository_edits(repo)

    def record(history: list[ExternalEdit], edit: ExternalEdit) -> None:
        nonlocal recorded
        history.append(edit)
        recorded = write_text(receipt, edits.model_dump_json(indent=2) + "\n", recorded)
        changed.append(receipt)

    lines = _scaffold(legion, mode, rules, gate, changed)
    issues = _validate.project_issues(repo / PROJECT_FILE)
    if issues:
        raise RepositoryError("project.json is not valid: " + "; ".join(issues))
    prepared = False
    if exclude and (edit := _add_ignore(exclude, (EXCLUDE_LINE,))):
        record(edits.exclude, edit)
        prepared = True

    ignored = _add_ignore(ignore, ignore_lines)
    changed.extend([ignore] if ignored else [])
    if shared and ignored:
        record(edits.files.setdefault(".gitignore", []), ignored)
    paths = [*generated, ignore, receipt]
    if shared and rules_path and rules:
        if edit := _update_rules(rules_path):
            record(edits.files.setdefault(rules, []), edit)
            changed.append(rules_path)
            lines.append(f"updated {rules_path.name}")
        paths.append(rules_path)
    if not shared and not inner.exists():
        git(repo, "init", "--quiet", str(legion), failure="Cannot initialize Private history")
        prepared = True
    pending = _pending(owner, paths, changed)
    if pending:
        _commit(owner, repo, pending)
        prepared = True
    label = mode.title()
    lines.append(f"prepared: {label} orchestration" if prepared else f"skip: {label} orchestration (already done)")
    return lines


def setup(repo: Path, mode: Literal["private", "shared"], gate: Optional[str], rules_file: Optional[str]) -> list[str]:
    try:
        return _setup(repo, mode, gate, rules_file)
    except (OSError, ValueError) as error:
        raise RepositoryError(" ".join(str(error).split())) from error
