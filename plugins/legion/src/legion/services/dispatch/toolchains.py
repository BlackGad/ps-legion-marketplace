import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from legion.core import _home, _settings_io
from legion.core._atomic_write import atomic_write_bytes
from legion.core._run import is_member
from legion.services.dispatch import _contained_git, _security
from legion.services.dispatch._journal import DispatchError

_RECIPE = "Dockerfile.legion"
_STOCK = "stock"
_DIGEST = r"[0-9a-f]{64}"
_NAME = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_REGISTRY = r"(?:[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?"
_TAG = r":[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"
_FROM = re.compile(rf"FROM ((?:{_REGISTRY}/)?(?:{_NAME}/)*{_NAME}(?:{_TAG})?@sha256:{_DIGEST})")
_MISMATCH = "Contained toolchain differs from the owner lock. Review the recipe and run legion lock-toolchain on the host."
_ROOT = "Use the Git repository root to check the toolchain."
_CLEAN = f"Commit {_RECIPE} and keep its index and checkout clean."
# Control characters other than tab, CR and LF, and the characters that reorder text, can hide recipe lines.
_HIDING = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


class ToolchainError(DispatchError):
    pass


# Git runs with Legion's fixed settings, not the owner's system or global configuration.
def _checked(repo: Path, *args: str, failure: str) -> str:
    return _contained_git._checked(repo, *args, failure=failure, isolated=True)


@dataclass(frozen=True)
class ToolchainRecipe:
    blob: bytes
    base_image: str
    script: str

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.blob).hexdigest()


def _parse(blob: bytes) -> ToolchainRecipe:
    try:
        text = blob.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise ToolchainError(f"Save {_RECIPE} as UTF-8.") from None
    if "\r" in text:
        raise ToolchainError(f"Use LF or CRLF text in {_RECIPE}.")
    if _HIDING.search(text):
        raise ToolchainError(f"Remove control and text direction characters from {_RECIPE}.")
    first, _, script = text.partition("\n")
    match = _FROM.fullmatch(first)
    if match is None:
        raise ToolchainError(f"Start {_RECIPE} with FROM <image>@sha256:<64 lowercase hex digits>.")
    return ToolchainRecipe(blob, match[1], script)


def _checkout_mode(path: Path) -> int | None:
    if _home.is_reparse(path):
        raise ToolchainError(f"Use a regular, unlinked {_RECIPE} file.")
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    except OSError:
        raise ToolchainError(f"Make {_RECIPE} readable.") from None
    if not stat.S_ISREG(mode):
        raise ToolchainError(f"Use a regular, unlinked {_RECIPE} file.")
    return mode


def _clean_checkout(repo: Path, path: Path, blob: bytes, mode: str, checkout_mode: int) -> None:
    try:
        checkout = path.read_bytes()
    except OSError:
        raise ToolchainError(f"Make {_RECIPE} readable.") from None
    if checkout.replace(b"\r\n", b"\n") != blob.replace(b"\r\n", b"\n"):
        raise ToolchainError(_CLEAN)
    if bool(checkout_mode & stat.S_IXUSR) != (mode == "100755"):
        filemode = _checked(repo, "config", "--type=bool", "--default=true", "--get", "core.filemode", failure=_CLEAN)
        if filemode.strip() != "false":
            raise ToolchainError(_CLEAN)
    # The committed attributes decide, not a working-tree .gitattributes. Nothing here runs a filter.
    attributes = _checked(repo, "check-attr", "--cached", "-z", "filter", "--", _RECIPE, failure=_CLEAN).split("\0")
    if attributes not in ([_RECIPE, "filter", "unspecified", ""], [_RECIPE, "filter", "unset", ""]):
        raise ToolchainError(f"Remove the Git filter on {_RECIPE} and commit the recipe as text.")


def _read_recipe(repo: Path) -> ToolchainRecipe | None:
    top = _checked(repo, "rev-parse", "--show-toplevel", failure=_ROOT).rstrip("\r\n")
    if not _home.same_path(_home.resolve_directory(Path(top)), repo):
        raise ToolchainError(_ROOT)
    commit = _checked(repo, "rev-parse", "--verify", "HEAD^{commit}", failure="Commit the repository before checking its toolchain.").strip()
    path = repo / _RECIPE
    checkout_mode = _checkout_mode(path)
    tree = _checked(repo, "ls-tree", "-z", commit, "--", _RECIPE, failure=_CLEAN)
    index = _checked(repo, "ls-files", "-v", "--stage", "-z", "--", _RECIPE, failure=_CLEAN)
    if not tree and not index and checkout_mode is None:
        return None
    if not tree or checkout_mode is None:
        raise ToolchainError(_CLEAN)
    mode, kind, oid = tree.split("\t", 1)[0].split()
    if kind != "blob" or mode not in ("100644", "100755"):
        raise ToolchainError(f"Commit {_RECIPE} as a regular, unlinked file.")
    if index != f"H {mode} {oid} 0\t{_RECIPE}\0":
        raise ToolchainError(_CLEAN)
    # Contained Git preserves undecodable bytes with surrogateescape.
    blob = _checked(repo, "cat-file", "blob", oid, failure=_CLEAN).encode("utf-8", errors="surrogateescape")
    _clean_checkout(repo, path, blob, mode, checkout_mode)
    return _parse(blob)


def _lock_path(repo: Path, home: Path, worktree: Path | None) -> Path:
    key = hashlib.sha256(os.fsencode(os.path.normcase(str(repo)))).hexdigest()
    path = _home.full_path(_home.toolchain_locks(home) / f"{key}.json")
    if not _home.owner_path_safe(path, Path(path.anchor)):
        raise ToolchainError("Use a real file and folders for the toolchain lock.")
    _security.check_toolchain_lock_location(home, repo, *([_home.resolve_directory(worktree)] if worktree else []))
    return path


def _read_lock(path: Path) -> str | None:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ToolchainError("Use a regular file for the toolchain lock.")
        selection = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        # Some filesystems report a non-directory ancestor as a missing child.
        for parent in path.parents:
            if parent.exists() and not parent.is_dir():
                raise ToolchainError("Use real folders for the toolchain lock.") from None
        return None
    except (OSError, ValueError, RecursionError):
        raise ToolchainError("The toolchain lock is unreadable or invalid; repair the owner lock file.") from None
    if not isinstance(selection, str) or (selection != _STOCK and not re.fullmatch(_DIGEST, selection)):
        raise ToolchainError("The toolchain lock is invalid; repair the owner lock file.")
    return selection


def _selection(repo: Path, home: Path, worktree: Path | None = None) -> tuple[ToolchainRecipe | None, Path, str | None]:
    try:
        repo = _home.resolve_directory(repo)
        recipe = _read_recipe(repo)
        path = _lock_path(repo, home, worktree)
        return recipe, path, _read_lock(path)
    except ToolchainError:
        raise
    except (DispatchError, _security.SecurityError, _settings_io.SettingsError) as error:
        raise ToolchainError(str(error)) from None
    except (OSError, RuntimeError):
        raise ToolchainError("Could not check the repository and its owner toolchain lock.") from None


def approved_toolchain(repo: Path, home: Path, worktree: Path | None = None) -> ToolchainRecipe | None:
    # None selects the stock image. The host repository supplies the recipe; an imported result lands in the worktree,
    # so the lock store must stay out of both.
    recipe, _, locked = _selection(repo, home, worktree)
    if recipe is None and locked in (None, _STOCK):
        return None
    if recipe is not None and recipe.digest == locked:
        return recipe
    raise ToolchainError(_MISMATCH)


def lock_toolchain(repo: Path, home: Path) -> str:
    if is_member(os.environ):
        raise ToolchainError("The owner runs legion lock-toolchain on the host.")
    recipe, path, locked = _selection(repo, home)
    selection, label = (recipe.digest, "repository toolchain") if recipe is not None else (_STOCK, "stock toolchain")
    if selection == locked:
        return f"skip: {label} (already done)"
    try:
        atomic_write_bytes(path, (json.dumps(selection) + "\n").encode("utf-8"), keep_mode=False)
    except OSError:
        raise ToolchainError("Could not write the owner toolchain lock.") from None
    return f"locked: {label}"
