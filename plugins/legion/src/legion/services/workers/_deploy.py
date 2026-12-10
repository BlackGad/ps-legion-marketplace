# Plan and apply the host's SSH deployment step.

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4

from legion.core import _settings_io
from legion.core._apply import Say
from legion.core._plugin import PLUGIN_ROOT
from legion.core._settings_models import PersonalisationSettings, Worker, resolve_worker
from legion.services.dispatch import DispatchError, dispatch_lock, read_dispatches
from legion.services.dispatch._journal import unsettled
from legion.services.installation import _uv_tool
from legion.services.installation._update import compare_versions
from legion.services.workers import WorkerError, _setup, _ssh

TOOL_NAMES = {"claude": "Claude Code", "codex": "Codex"}
_PART_NAMES = {"uv": "uv", "python": "Python", "legion": "Legion", "git": "Git", "plugin": "Legion", **TOOL_NAMES}
_STEP = re.compile(
    rb"legion-step (guard|admin|identity|runs|policy|uv|python|legion|git|plugin|claude|codex) "
    rb"(installed|updated|skip|ready|missing|refused|failed)(?: ([0-9]{1,9}(?:\.[0-9]{1,9}){1,4}(?:-[a-zA-Z0-9.-]{1,40})?))?"
)
_LOCKED = "another deploy or dispatch is being admitted on this machine; try again when it ends."
_HOLDING = "worker {w} still holds runs; collect them from the host that started them, then run this again."
_POLICY = "worker {w}: Windows blocked Legion's installer (execution policy or application control); ask its administrator to allow it for this login."
_INCOMPLETE = "worker {w}: preparation stopped before it finished; run the same command again."


@dataclass(frozen=True)
class Prepared:
    hello: _setup.Hello
    installed_components: bool


@dataclass(frozen=True)
class Target:
    alias: str
    probe: _ssh.SystemProbe
    before: _setup.Hello
    record: Worker | None
    accounts: dict[str, str]
    tools: list[str]
    ref: str

    @property
    def protocol(self) -> int | None:
        return self.before.protocol

    def binding(self) -> list[str]:
        return [json.dumps([asdict(self.probe), asdict(self.before), self.record.model_dump() if self.record else None, self.accounts, self.tools, self.ref], sort_keys=True)]

    def needs_prepare(self, tool: str) -> bool:
        version = self.before.version
        return (
            self.record is None
            or self.record.os is None
            or self.protocol != int(_setup.PROTOCOL)
            or version is None
            or compare_versions(version, _uv_tool.plugin_version(PLUGIN_ROOT)) < 0
            or not self.before.programs.get(tool)
        )

    def summary(self, prepared: Prepared | None = None) -> str:
        before = self.before
        after = prepared.hello if prepared is not None else before
        targets = ["legion", *self.tools]
        versions = {"legion": before.version, **before.versions}
        current = {"legion": after.version, **after.versions}
        versions_match = all(current.get(key) is not None and versions.get(key) == current.get(key) for key in targets)
        if prepared is None or (versions_match and before.protocol == after.protocol and not prepared.installed_components):
            labels = [f"{_PART_NAMES[key]} {current.get(key) or 'version unavailable'}" for key in targets]
            return f"skip: worker {self.alias} (already current: {', '.join(labels)})"
        legion = f"Legion {before.version or 'unavailable'} → {after.version} (protocol {after.protocol})"
        tools = [f"{TOOL_NAMES[key]} {versions.get(key) or 'unavailable'} → {current.get(key) or 'unavailable'}" for key in self.tools]
        return f"worker {self.alias} updated: {', '.join([legion, *tools])}."

    def line(self) -> str:
        before = self.before
        if before.version is None:
            action = f"Prepare {self.alias} for its login: install uv, Python and Legion ({self.ref} track)"
        else:
            action = f"Refresh Legion ({self.ref} track)"
            if self.accounts:
                action += f" and the plugin in accounts {', '.join(self.accounts)}"
        if before.version is None and self.probe.git_version is not None:
            action += f"; Git {self.probe.git_version} is there"
        elif self.probe.system == "windows" and not before.programs.get("git"):
            action += "; install Git (MinGit, user folder)"
        for tool in self.tools:
            verb = "reinstall" if before.programs.get(tool) else "install"
            action += f"; {verb} {TOOL_NAMES[tool]} with its official installer"
        return action + ". Dispatches on this machine wait until this step ends."

    @contextmanager
    def locked(self, home: Path, tools: list[str]) -> Iterator[None]:
        try:
            with dispatch_lock(home):
                current = inspect(home, _settings_io.load_or_empty(home), self.alias, tools, self.ref, locked=True)
                if current != self:
                    raise WorkerError("The add plan changed. Review the current plan before applying.")
                yield
        except DispatchError as error:
            if str(error) == "another dispatch is being admitted; try again":
                raise WorkerError(_LOCKED) from None
            raise

    def prepare(self, home: Path, say: Say) -> Prepared:
        # Apply inside the dispatch lock. A lost reply leaves admission disabled.
        alias, record = self.alias, self.record
        system = self.probe.system
        script = (PLUGIN_ROOT / "bootstrap" / ("install.ps1" if system == "windows" else "install.sh")).read_text(encoding="utf-8")
        pending = Worker.model_validate({"id": alias, "identity": record.identity if record is not None else uuid4().hex})
        _record(home, self, record, pending)
        say(f"Preparing {alias} (this can take several minutes)...")
        reply = _ssh.send_bootstrap(alias, system, script, pending.identity, "verify" if self.accounts else "enroll", self.tools, self.ref)
        installed = _read_reply(self, reply, say)
        try:
            after = _setup.deploy_hello(alias, system, recorded=True)
        except WorkerError:
            raise WorkerError(_INCOMPLETE.format(w=alias)) from None
        if after.protocol != int(_setup.PROTOCOL) or after.identity != pending.identity or after.version is None or not all(after.programs.get(tool) for tool in ["git", *self.tools]):
            raise WorkerError(_INCOMPLETE.format(w=alias))
        _record(home, self, pending, pending.model_copy(update={"os": system}))
        if record is None or record.os is None:
            say(f"enrolled: worker {alias}")
        return Prepared(after, installed)


def _accounts(settings: PersonalisationSettings, alias: str) -> dict[str, str]:
    return {agent.id: agent.tool for agent in settings.agents if resolve_worker(settings, agent.worker).alias == alias}


def _refuse_runs(home: Path, alias: str, accounts: dict[str, str], *, locked: bool) -> None:
    if not accounts:
        return
    runs = {row.id for row in read_dispatches(home, include_finished=True) if row.account in accounts}
    if locked:
        runs.update(run for account in accounts for run in unsettled(home, account=account))
    if runs:
        raise WorkerError(f"worker {alias} has runs to settle: {', '.join(sorted(runs))}; collect them, then run this again.")


def inspect(home: Path, settings: PersonalisationSettings, alias: str, tools: list[str], ref: str = "release", *, locked: bool = False) -> Target:
    _ssh._checked_worker(alias)
    record = _setup.enrolled_worker(settings, alias)
    if record is not None and any(worker.id != alias and worker.identity == record.identity for worker in settings.workers or ()):
        raise WorkerError(_setup.OTHER_HOST.format(w=alias))
    accounts = _accounts(settings, alias)
    _refuse_runs(home, alias, accounts, locked=locked)
    probe = _ssh.probe(alias)
    if record is not None and record.os is not None and record.os != probe.system:
        raise WorkerError(_setup.DIFFERENT_MACHINE.format(w=alias))
    if probe.system != "windows" and probe.git_version is None:
        raise WorkerError(_setup.NO_GIT.format(w=alias))
    before = _setup.deploy_hello(alias, probe.system, recorded=record is not None)
    if before.protocol is not None and before.protocol > int(_setup.PROTOCOL):
        raise WorkerError(f"worker {alias} speaks exchange protocol {before.protocol}; update Legion on this machine first, then run this again.")
    if before.protocol is not None:
        if record is None and before.identity is not None:
            raise WorkerError(_setup.OTHER_HOST.format(w=alias))
        if record is not None and before.identity != record.identity and (before.identity is not None or record.os is not None or accounts):
            raise WorkerError(_setup.DIFFERENT_MACHINE.format(w=alias))
    return Target(alias, probe, before, record, accounts, sorted(set(accounts.values()) | set(tools)), ref)


def _record(home: Path, target: Target, previous: Worker | None, entry: Worker) -> None:
    with _settings_io.writer(home, require_existing=False):
        settings = _settings_io.load_or_empty(home)
        if _setup.enrolled_worker(settings, target.alias) != previous or _accounts(settings, target.alias) != target.accounts:
            raise WorkerError(f"worker {target.alias} changed; preview again.")
        if any(worker.id != entry.id and worker.identity == entry.identity for worker in settings.workers or ()):
            raise WorkerError(_setup.OTHER_HOST.format(w=target.alias))
        if previous != entry:
            settings.workers = [worker for worker in settings.workers or () if worker.id != entry.id] + [entry]
            _settings_io.save_locked(home, settings)


def _read_reply(target: Target, reply: _ssh.Reply, say: Say) -> bool:
    alias = target.alias
    if len(reply.out) > 1024 * 1024:
        raise WorkerError(_INCOMPLETE.format(w=alias))
    if reply.policy_blocked and target.probe.system == "windows":
        raise WorkerError(_POLICY.format(w=alias))
    installed = False
    lines = reply.out.splitlines()
    for match in filter(None, map(_STEP.fullmatch, lines)):
        part, status = match[1].decode(), match[2].decode()
        if status == "refused":
            reason = {"admin": _setup.ADMIN, "guard": _INCOMPLETE, "identity": _setup.DIFFERENT_MACHINE if target.record else _setup.OTHER_HOST, "runs": _HOLDING, "policy": _POLICY}.get(part)
            if reason is not None:
                raise WorkerError(reason.format(w=alias))
        if part == "git" and status == "missing":
            raise WorkerError(_setup.NO_GIT.format(w=alias))
        name = _PART_NAMES.get(part)
        if name is None:
            continue
        if status == "failed":
            raise WorkerError(f"worker {alias}: a download failed ({name}); check HTTPS access from there, then run this again.")
        installed |= part in ("uv", "git", "plugin") and status in ("installed", "updated")
        if part == "legion" and match[3] is None:
            continue
        version = f" {match[3].decode()}" if match[3] is not None else ""
        if part == "git" and status == "ready" and target.probe.git_version:
            say(f"{alias}: skip: Git {target.probe.git_version} (already there)")
        elif status == "skip":
            say(f"{alias}: skip: {name}{version} (already done)")
        elif status in ("installed", "updated", "ready"):
            say(f"{alias}: {name}{version} {status}")
    if not re.search(rb"(?m)^legion-deploy done\r?\n", reply.out) or reply.code or reply.failure is not None:
        raise WorkerError(_INCOMPLETE.format(w=alias))
    return installed
