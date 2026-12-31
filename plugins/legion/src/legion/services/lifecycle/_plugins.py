# Apply and inspect plugin registrations using the tools catalog.

import json
import os
import re
import shutil
import tempfile
from collections import deque
from collections.abc import Callable
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from pathlib import Path

from legion.core._apply import Say
from legion.core._home import (
    is_reparse,
    owner_path_safe,
    resolve_directory,
    same_path,
)
from legion.core._plugin import DEFAULT_SOURCE, packaged_skills
from legion.core._run import (
    CommandTimeoutError,
    display_command,
    run_command,
    tool_environment,
)
from legion.core._settings_models import (
    CatalogTool,
    Plugin,
    PluginManifest,
    PluginPin,
)
from legion.core._skill_limits import load_skill
from legion.core._validate import load_tool_descriptor, read_text
from legion.services.accounts._launchers import command_prefix
from legion.services.lifecycle import _targets
from legion.services.lifecycle._targets import (
    LEGION_MARKETPLACE,
    LEGION_PLUGIN,
    MarketplaceOrigin,
    PluginCopy,
    PluginError,
    UpdateTarget,
)

COMMAND_SECONDS = 180.0


@dataclass(frozen=True)
class Installation:
    existing_copy: PluginCopy | None
    commands: list[list[str]]
    destination: Path | MarketplaceOrigin | None = None


@dataclass(frozen=True)
class PluginState:
    listed: bool
    enabled: bool
    version: str | None
    shared_marketplace: bool


@dataclass(frozen=True)
class Source:
    location: str | Path
    ref: str
    explicit: bool = False
    checkout: Path | None = None
    digest: str | None = None

    @classmethod
    def resolve(cls, location: str | Path, ref: str, explicit: bool) -> "Source":
        folder = Path(location)
        checkout = resolve_directory(folder) if folder.is_dir() else None
        return cls(location, ref, explicit, checkout, _targets.plugin_digest(checkout / _targets.LEGION_PATH) if checkout else None)

    @property
    def repairs_origin(self) -> bool:
        return self.checkout is not None or self.explicit or self.ref == "main"

    def matches_origin(self, origin: Path | MarketplaceOrigin | None) -> bool:
        if self.checkout:
            return isinstance(origin, Path) and same_path(self.checkout, origin)
        if self.explicit or self.ref == "main":
            return origin == MarketplaceOrigin(str(self.location), "main" if self.ref == "main" else "stable")
        return isinstance(origin, Path) or (isinstance(origin, MarketplaceOrigin) and origin.source.lower() == DEFAULT_SOURCE.lower())


def _execute(entry: CatalogTool, arguments: list[str], folder: Path, listing: bool = False, progress: Callable[[str], None] | None = None, *, quiet: bool = False) -> str:
    command = entry.command if Path(entry.command).is_absolute() else shutil.which(entry.command) or entry.command
    program, prefix = command_prefix(Path(command))
    tool = load_tool_descriptor(entry.id)
    with ExitStack() as scope:
        scratch = None
        if tool is not None and tool.identity_environment is not None and tool.identity_environment.directory:
            scratch = Path(scope.enter_context(tempfile.TemporaryDirectory(prefix=f"legion-{tool.id}-")))
        env = tool_environment(os.environ, tool, empty_config=scratch)
        if entry.config_env:
            env[entry.config_env] = str(folder)
        if listing:
            env.update(entry.plugin.listing_env or {})
        result = run_command(str(program), [*prefix, *arguments], env=env, cwd=Path(tempfile.gettempdir()), progress=progress)
    if result.exit_code:
        detail = result.error.strip() or result.output.strip()
        if quiet:
            if re.search(
                r"(local (path|folder|directory|source|marketplace)|filesystem|directory source).{0,80}(not supported|unsupported|not allowed|not permitted|cannot|refus|rejected)",
                " ".join(detail.split()),
                re.IGNORECASE,
            ):
                raise PluginError("this tool does not support this local marketplace. Use its published source")
            raise PluginError(f"the tool exited with code {result.exit_code}. Check that it works for this folder, then retry")
        message = f"{entry.command} {'listing ' if listing else ''}exited {result.exit_code}" + (f"\n{detail}" if detail else "")
        raise PluginError(message)
    return result.output


def _listing(entry: CatalogTool, folder: Path, kind: str, arguments: list[str], collection: str | None, target: UpdateTarget | None) -> list[dict[str, object]]:
    if not folder.is_dir():
        return []
    if target is None:
        output = _execute(entry, arguments, folder, listing=True)
    else:
        action = f"checking {target.tool} {kind}s for {target.name}"
        target.say(f"Checking {target.tool} {kind}s for {target.name}...")
        try:
            output = _execute(entry, arguments, folder, listing=True, quiet=True)
        except CommandTimeoutError:
            raise CommandTimeoutError(f"Update failed while {action} (timed out).") from None
        except (PluginError, OSError) as error:
            reason = error.strerror if isinstance(error, OSError) else str(error)
            raise PluginError(f"{action}: {reason or 'could not start the tool'}") from None
    try:
        items = json.loads(output or "[]")
        for key in collection.split(".") if collection and output else ():
            items = items[key]
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise TypeError("expected an array of objects")
        return items
    except (ValueError, TypeError, KeyError) as error:
        raise PluginError(f"{entry.id} {kind} listing returned invalid JSON") from error


def _marketplace_item(entry: CatalogTool, folder: Path, name: str, target: UpdateTarget | None = None) -> dict[str, object]:
    listing = entry.plugin.marketplace_listing
    matches = [item for item in _listing(entry, folder, "marketplace", entry.plugin.marketplace_list, listing.collection_field, target) if item.get(listing.name_field) == name]
    if len(matches) > 1:
        raise PluginError(f"{entry.id} marketplace listing is ambiguous for {name}")
    return matches[0] if matches else {}


def _plugin_state(entry: CatalogTool, folder: Path, plugin_id: str, target: UpdateTarget | None = None) -> PluginState:
    name, _, marketplace = plugin_id.partition("@")
    arguments = [word.replace("{marketplace}", marketplace) for word in entry.plugin.list_command]
    listing = entry.plugin.listing
    field = listing.marketplace_field
    matches = []
    shared_marketplace = False
    for item in _listing(entry, folder, "plugin", arguments, listing.collection_field, target):
        item_id = item.get(listing.id_field)
        if not isinstance(item_id, str):
            continue
        item_marketplace = item.get(field) if field else item_id.partition("@")[2]
        if item_marketplace != marketplace:
            continue
        if any(key in item and item[key] != value for key, value in listing.required_fields.items()):
            shared_marketplace = True
        elif item_id == (name if field else plugin_id):
            matches.append(item)
    if len(matches) > 1:
        raise PluginError(f"{entry.id} plugin listing is ambiguous for {plugin_id}")
    if not matches:
        return PluginState(False, False, None, shared_marketplace)
    enabled, version = matches[0].get(listing.enabled_field), matches[0].get("version")
    if not isinstance(enabled, bool):
        raise PluginError(f"{entry.id} plugin listing returned invalid JSON")
    return PluginState(True, enabled, version if isinstance(version, str) else None, shared_marketplace)


def command_line(entry: CatalogTool, arguments: list[str], folder: Path) -> str:
    program, prefix = command_prefix(Path(entry.command))
    profile = f"{entry.config_env}={display_command([str(folder)])} " if entry.config_env else ""
    return profile + display_command([str(program), *prefix, *arguments])


def run_step(entry: CatalogTool, arguments: list[str], folder: Path, dry_run: bool, say: Say, *, quiet: bool = False) -> None:
    if not quiet:
        say(command_line(entry, arguments, folder))
    if dry_run:
        return
    tail: deque[str] = deque(maxlen=5)

    def progress(line: str) -> None:
        tail.append(line)
        say(line)

    try:
        _execute(entry, arguments, folder, progress=None if quiet else progress, quiet=quiet)
    except CommandTimeoutError:
        if not quiet:
            raise
        raise CommandTimeoutError("the tool timed out. Run legion update again") from None
    except OSError as error:
        if not quiet:
            raise
        raise PluginError(error.strerror or "could not start the tool") from None
    except PluginError as error:
        detail = "\n".join(tail).strip()
        if detail:
            raise PluginError(f"{error}\n{detail}") from error
        raise


def remove(entry: CatalogTool, folder: Path, arguments: list[list[str]], dry_run: bool, say: Say) -> str:
    for command in arguments:
        run_step(entry, command, folder, dry_run, say)
    return "previewed" if dry_run else "removed"


def registered_copy(entry: CatalogTool, folder: Path, *, source: Source, target: UpdateTarget | None = None) -> PluginCopy | None:
    state = _plugin_state(entry, folder, LEGION_PLUGIN, target)
    if not state.enabled:
        return None
    item = _marketplace_item(entry, folder, LEGION_MARKETPLACE, target)
    if not item:
        return None
    origin = _marketplace_origin(entry, folder, item, LEGION_MARKETPLACE)
    if not source.matches_origin(origin):
        if source.repairs_origin:
            return None
        raise PluginError(f"{entry.id} marketplace origin could not be verified")
    return _targets.plugin_copy(folder, entry, version=state.version, origin=origin)


def installation_steps(
    entry: CatalogTool,
    folder: Path,
    source: Source,
    *,
    pin: PluginPin | None = None,
    updating: bool = False,
    target: UpdateTarget | None = None,
) -> Installation:
    checkout = source.checkout
    plugin = _wiki_recipe(entry.plugin, pin) if pin else entry.plugin
    marketplace = pin.marketplace if pin else LEGION_MARKETPLACE
    plugin_id = pin.plugin_id if pin else LEGION_PLUGIN
    branch = pin.tag if pin else "main" if source.ref == "main" else "stable"
    template = plugin.marketplace_add if checkout else plugin.marketplace_add_ref
    location = checkout.as_posix() if checkout else str(source.location)
    add = [word.replace("{source}", location).replace("{ref}", branch) for word in template]

    item = _marketplace_item(entry, folder, marketplace, target)
    state = _plugin_state(entry, folder, plugin_id, target)
    registered = bool(item)
    origin = _marketplace_origin(entry, folder, item, marketplace) if registered else None
    matching = origin == MarketplaceOrigin(pin.source, pin.tag) if pin else source.matches_origin(origin)
    if registered and not matching and not (pin or source.repairs_origin):
        raise PluginError(f"{entry.id} marketplace origin could not be verified")
    before = _targets.plugin_copy(folder, entry, version=state.version, origin=origin) if state.listed and not pin and (not registered or origin is not None) else None
    ready = matching and (pin is not None or before is not None)
    if checkout and not pin:
        if ready and before and _targets.plugin_digest(before.root) == source.digest:
            return Installation(before, [] if state.enabled else [plugin.install])
        matching = False
    if not matching and registered and state.shared_marketplace:
        reason = f"{entry.id} marketplace {marketplace} has plugins in other scopes."
        if updating or pin is not None:
            raise PluginError(f"{reason} To update {plugin_id}, remove this marketplace's installs in the other scopes, then run legion update again.")
        raise PluginError(f"{reason} Run legion update to use the registered marketplace.")
    steps = _removal_steps(plugin, state.listed, registered) if not matching and (registered or checkout or pin) else []
    if steps:
        ready = registered = False
    if ready and state.enabled:
        if updating and not (isinstance(origin, Path) and before and _targets.plugin_digest(origin / _targets.LEGION_PATH) == _targets.plugin_digest(before.root)):
            destination = origin / _targets.LEGION_PATH if isinstance(origin, Path) else origin
            return Installation(before, [args for args in (plugin.marketplace_update, plugin.update) if args], destination)
        return Installation(before, [])
    if not registered:
        steps.append(add)
    if plugin.marketplace_update and not checkout:
        steps.append(plugin.marketplace_update)
    steps.append(plugin.install)
    destination = origin if registered else checkout or MarketplaceOrigin(str(source.location), branch)
    if isinstance(destination, Path):
        destination = destination / _targets.LEGION_PATH
    return Installation(before, steps, destination)


@dataclass(frozen=True)
class InstallResult:
    copy: PluginCopy | None
    summary: str


def install(
    entry: CatalogTool,
    folder: Path,
    source: Source,
    say: Callable[[str], None],
    *,
    pin: PluginPin | None = None,
    updating: bool = False,
    prepared: Installation | None = None,
    target: UpdateTarget | None = None,
) -> InstallResult:
    prepared = prepared or installation_steps(entry, folder, source, pin=pin, updating=updating, target=target)
    before = prepared.existing_copy
    if not prepared.commands and (label := pin.plugin_id if pin else f"legion {before.version}" if before else None):
        if target is None:
            say(f"skip: {label} in {folder} (already done)")
        return InstallResult(before, "already done")

    before_digest = None
    before_hooks = {}
    folder.mkdir(parents=True, exist_ok=True)
    if updating and before:
        before_digest = _targets.plugin_digest(before.root)
        if entry.hooks.hint:
            before_hooks = _hook_files(entry, before)
    for arguments in prepared.commands:
        run_step(entry, arguments, folder, False, say, quiet=target is not None)
    if pin:
        item = _marketplace_item(entry, folder, pin.marketplace, target)
        if _marketplace_origin(entry, folder, item, pin.marketplace) != MarketplaceOrigin(pin.source, pin.tag):
            raise PluginError(f"llm-wiki marketplace could not be verified at {pin.tag}")
        return InstallResult(None, "ready")

    after = registered_copy(entry, folder, source=source, target=target)
    if after is None:
        raise PluginError(f"{entry.id} legion copy is missing after {'update' if updating else 'install'}")
    if source.digest is not None and _targets.plugin_digest(after.root) != source.digest:
        raise PluginError(f"{entry.id} did not install the checkout contents in {folder}")
    if updating and before:
        if entry.hooks.hint and before_hooks != _hook_files(entry, after):
            say(entry.hooks.hint)
        return InstallResult(after, _update_result(entry, before, after, before_digest, prepared.commands))
    if entry.hooks.hint:
        say(entry.hooks.hint)
    return InstallResult(after, f"installed legion {after.version}")


def _hook_files(entry: CatalogTool, copy: PluginCopy) -> dict[Path, bytes]:
    files: dict[Path, bytes] = {}
    with suppress(OSError, ValueError, RecursionError):
        manifest = copy.root / (entry.hooks.approval_manifest or entry.plugin.manifest_path)
        if not owner_path_safe(manifest, copy.root):
            return files
        data = json.loads(read_text(manifest))
        if isinstance(data, dict) and isinstance(hooks := data.get("hooks"), str):
            for relative in (Path(hooks), Path("hooks/session_start.py")):
                path = copy.root / relative
                if owner_path_safe(path, copy.root) and path.is_file():
                    files[relative] = path.read_bytes()
    return files


def _update_result(entry: CatalogTool, before: PluginCopy, after: PluginCopy, before_digest: str | None, steps: list[list[str]]) -> str:
    if before.version == after.version:
        update_steps = [args for args in (entry.plugin.marketplace_update, entry.plugin.update) if args]
        if steps == update_steps and before_digest == _targets.plugin_digest(after.root):
            return "already done"
    if before.version != after.version:
        return f"{before.version} -> {after.version}"
    return f"installed legion {after.version}"


def _wiki_recipe(plugin: Plugin, pin: PluginPin) -> Plugin:
    names = _targets.plugin_names(pin)
    return plugin.model_copy(
        update={
            "install": [names.get(word, word) for word in plugin.install],
            "uninstall": [names.get(word, word) for word in plugin.uninstall],
            "marketplace_remove": [names.get(word, word) for word in plugin.marketplace_remove],
            "marketplace_update": [],
        }
    )


def _marketplace_origin(entry: CatalogTool, folder: Path, item: dict[str, object], marketplace: str) -> Path | MarketplaceOrigin | None:
    field = entry.plugin.marketplace_listing.root_field
    root = item.get(field or "root")
    nested = item.get("marketplaceSource") or item.get("source")
    details = nested if isinstance(nested, dict) else item
    source = details.get("repo") or details.get("url") or details.get("source")
    value = details.get("path") or source or root
    local = Path(value.removeprefix("Local: ").removeprefix("Directory: ")) if isinstance(value, str) else Path()
    required_root = Path(root) if isinstance(root, str) else Path()
    if field and not required_root.is_absolute():
        return None
    for candidate in {local, required_root if field else local}:
        if not candidate.is_absolute():
            continue
        if not candidate.is_dir():
            return None
        if is_reparse(candidate):
            raise PluginError(f"{entry.id} marketplace root contains a link")
    if local.is_absolute():
        manifest = local / _targets.LEGION_PATH / entry.plugin.manifest_path
        with suppress(OSError, ValueError):
            if owner_path_safe(manifest, local) and PluginManifest.model_validate_json(read_text(manifest)).name == "legion":
                return resolve_directory(local)
        return None
    if not isinstance(source, str):
        return None
    source, _, source_ref = source.partition("#")
    source = source.removeprefix("GitHub: ").removesuffix(".git").removeprefix("https://github.com/").removeprefix("git@github.com:")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", source):
        return None
    ref = details.get("ref") or item.get("ref") or source_ref
    if not ref and entry.id in packaged_skills():
        read_ref = getattr(load_skill(entry.id, "account.py"), "marketplace_ref", None)
        if read_ref:
            with suppress(OSError, ValueError, TypeError, KeyError):
                ref = read_ref(folder, marketplace)
    return MarketplaceOrigin(source, ref or None)


def _removal_steps(plugin: Plugin, listed: bool, registered: bool) -> list[list[str]]:
    return [arguments for present, arguments in ((listed, plugin.uninstall), (registered, plugin.marketplace_remove)) if present]


def removal_steps(entry: CatalogTool, folder: Path, pin: PluginPin | None = None) -> list[list[str]]:
    plugin = _wiki_recipe(entry.plugin, pin) if pin else entry.plugin
    state = _plugin_state(entry, folder, pin.plugin_id if pin else LEGION_PLUGIN)
    registered = bool(_marketplace_item(entry, folder, pin.marketplace if pin else LEGION_MARKETPLACE))
    return _removal_steps(plugin, state.listed, registered and not state.shared_marketplace)
