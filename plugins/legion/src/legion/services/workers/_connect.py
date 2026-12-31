# Interactive HOST setup for a dedicated SSH worker login.

import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import click

from legion.core import _files
from legion.core._apply import approved
from legion.core._home import is_reparse, resolve_directory, same_path
from legion.core._launch_record import is_member
from legion.core._run import hidden_creation_flags
from legion.core._settings_models import NAME_PATTERN, WorkerSystem
from legion.services.workers import WorkerError, _ssh

_SOURCE = "https://raw.githubusercontent.com/BlackGad/ps-legion-marketplace/main"
_SYSTEMS = ("windows", "linux", "macos")
_ADDRESS = re.compile(r"[A-Za-z0-9:][A-Za-z0-9:.-]*")
_USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
_WINDOWS_USER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,19}")
_PUBLIC_KEY = re.compile(rb"(ssh-ed25519|ssh-rsa)[ \t]+([A-Za-z0-9+/]+={0,2})(?:\s|$)")
_DIRECTIVE = re.compile(r"^\s*([a-zA-Z][a-zA-Z0-9]*)\s*=?\s*(.+)$")


@dataclass(frozen=True)
class Host:
    address: str
    user: str
    identity: str

    def block(self, alias: str) -> str:
        return f"Host {alias}\n    HostName {self.address}\n    User {self.user}\n    IdentityFile {self.identity}\n    IdentitiesOnly yes\n"


@dataclass
class Changes:
    made: bool = False


def config_path() -> Path:
    return Path.home() / ".ssh/config"


def _config_bytes(path: Path) -> bytes:
    try:
        return _files.read_bytes(path)
    except FileNotFoundError:
        return b""


def _entry(config: bytes, alias: str) -> dict[str, str] | None:
    entry = None
    active = False
    for line in config.decode("utf-8", errors="replace").splitlines():
        match = _DIRECTIVE.fullmatch(line)
        if match is None:
            continue
        name = match[1].lower()
        if name not in ("host", "match", "hostname", "user", "identityfile"):
            continue
        lexer = shlex.shlex(match[2], posix=True)
        lexer.whitespace_split = True
        lexer.escape = ""
        values = list(lexer)
        if name in ("host", "match"):
            active = name == "host" and alias in [value.lower() for value in values]
            if active and entry is None:
                entry = {}
        elif active and entry is not None and values:
            entry.setdefault(name, values[0])
    return entry


def missing_alias_hint(alias: str) -> str:
    try:
        if _entry(_config_bytes(config_path()), alias) is None:
            return f" Run legion remote setup {alias} to connect this machine to the worker."
    except (OSError, ValueError):
        pass
    return ""


def _ask(prompt: str) -> str:
    click.echo(prompt)
    answer = sys.stdin.readline()
    if not answer:
        raise WorkerError("Input closed. Run setup again in your own terminal.")
    return answer.strip()


def _system() -> WorkerSystem:
    system = _ask("REMOTE system (windows, linux or macos)?").lower()
    if system not in _SYSTEMS:
        raise WorkerError("Choose windows, linux or macos, then run setup again.")
    return cast(WorkerSystem, system)


def _skip(step: str) -> None:
    click.echo(f"skip: {step} (already done)")


def _keygen(program: str, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run([program, *args], env=env, stdin=subprocess.DEVNULL, capture_output=True, creationflags=hidden_creation_flags(), timeout=30, check=False)
    except subprocess.TimeoutExpired:
        raise WorkerError("ssh-keygen did not finish. Check your SSH key files and run setup again.") from None


def _public_key(identity: str) -> str:
    path = Path(f"{Path(identity).expanduser()}.pub")
    if not is_reparse(path) and path.is_file() and path.stat().st_nlink == 1:
        with _files.open_read(path) as public:
            if match := _PUBLIC_KEY.match(public.readline(16384)):
                return f"{match[1].decode('ascii')} {match[2].decode('ascii')}"
    raise WorkerError("The matching SSH public key file is missing or invalid. Check the .pub file and run setup again.")


def _choose_key(folder: Path, program: str, env: dict[str, str], changes: Changes) -> str:
    for name in ("id_ed25519", "legion_ed25519"):
        key = folder / name
        identity = f"~/.ssh/{name}"
        if key.is_file():
            check = _keygen(program, env, "-y", "-P", "", "-f", str(key))
            if check.returncode == 0:
                if b" ".join(check.stdout.split(None, 2)[:2]) != _public_key(identity).encode("ascii"):
                    raise WorkerError(f"The public key for {identity} does not match. Correct its .pub file and run setup again.")
                _skip(f"SSH key {identity}")
                return identity
        public = key.with_suffix(".pub")
        if any(os.path.lexists(path) for path in (key, public)):
            continue
        click.echo(f"Create an SSH key at {identity} with an empty passphrase.")
        if not approved():
            raise WorkerError("SSH key creation declined.")
        if is_reparse(folder):
            raise WorkerError("Your .ssh directory is a link. Create the key yourself, then run setup again.")
        folder.mkdir(mode=0o700, exist_ok=True)
        if any(os.path.lexists(path) for path in (key, public)):
            raise WorkerError("An SSH key file appeared during setup. Run setup again.")
        changes.made = True
        if _keygen(program, env, "-q", "-t", "ed25519", "-N", "", "-f", str(key)).returncode:
            raise WorkerError("ssh-keygen could not create the key. Check your .ssh directory and run setup again.")
        return identity
    raise WorkerError("Neither setup key is usable without a passphrase. Choose a key and configure the SSH alias yourself.")


def _remote_line(system: WorkerSystem, user: str, identity: str) -> str:
    key = _public_key(identity)
    if system == "windows":
        return f"& ([scriptblock]::Create((irm {_SOURCE}/remote.ps1))) -Install -UserName {user} -PublicKey '{key}'"
    return f"curl -fsSL {_SOURCE}/remote.sh | sudo sh -s -- --install --user {user} --key '{key}'"


def _check_effective(alias: str, host: Host, *, new: bool) -> None:
    values = _ssh.effective_config(alias)
    identity = resolve_directory(Path(host.identity).expanduser())
    identities = values.get("identityfile", [])
    checks = {
        "HostName": values.get("hostname", [""])[0].lower() == host.address.lower(),
        "User": values.get("user", [""])[0] == host.user,
        "IdentityFile": bool(identities) and same_path(resolve_directory(Path(identities[0]).expanduser()), identity),
    }
    if new:
        checks["IdentitiesOnly"] = values.get("identitiesonly") == ["yes"]
    for setting, matches in checks.items():
        if not matches:
            raise WorkerError(f"Another entry in your SSH config sets {setting} for {alias} first. Move Host {alias} above it.")


def _append(path: Path, alias: str, host: Host, changes: Changes) -> None:
    block = host.block(alias)
    click.echo(f"Add this entry to ~/.ssh/config:\n{block.rstrip()}")
    if not approved():
        raise WorkerError("SSH config change declined.")
    if is_reparse(path) or is_reparse(path.parent):
        raise WorkerError("Your SSH config or its directory is a link. Add the entry yourself, then run setup again.")
    current = _config_bytes(path)
    existing = _entry(current, alias)
    if existing is not None:
        expected = {"HostName": host.address, "User": host.user, "IdentityFile": host.identity}
        descriptions = {"HostName": "address", "User": "user", "IdentityFile": "key"}
        for setting, value in expected.items():
            if existing.get(setting.lower()) != value:
                raise WorkerError(f"Host {alias} in ~/.ssh/config uses another {descriptions[setting]}; edit its {setting} line or choose another alias.")
        _skip(f"SSH config entry for {alias}")
        return
    path.parent.mkdir(mode=0o700, exist_ok=True)
    changes.made = True
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "wb") as config:
        config.write((b"\n" if current else b"") + block.encode("ascii"))


def _existing(alias: str, entry: dict[str, str]) -> Host:
    host = Host(entry.get("hostname", ""), entry.get("user", ""), entry.get("identityfile", ""))
    if not _ADDRESS.fullmatch(host.address) or not any(_valid_user(host.user, system) for system in ("windows", "linux")):
        raise WorkerError(f"Add a plain HostName and User to Host {alias} in ~/.ssh/config, or choose another alias.")
    if not host.identity or not Path(host.identity).expanduser().is_absolute():
        raise WorkerError(f"Set IdentityFile to the key for Host {alias} in ~/.ssh/config, or choose another alias.")
    return host


def _contact(alias: str, host: Host, system: WorkerSystem | None, changes: Changes) -> _ssh.SystemProbe:
    click.echo("If OpenSSH asks about the host key, type yes only if its fingerprint matches the one REMOTE printed.")
    failure = _ssh.first_contact(alias)
    if failure == "host key changed":
        raise WorkerError(f"REMOTE's host key differs from the one this machine trusts. If REMOTE was reinstalled, compare the new fingerprint, then run ssh-keygen -R {host.address} and setup again.")
    if failure == "host key not trusted":
        raise WorkerError("The host key was not accepted. Compare it with the fingerprint REMOTE printed, then run setup again.")
    if failure in ("connection timeout", "cannot connect"):
        windows = " On Windows, check the Public network hint REMOTE setup printed." if system in (None, "windows") else ""
        raise WorkerError(f"REMOTE did not answer at {host.address}. Check the address, that REMOTE is awake, and its firewall.{windows}")
    if failure is None or failure == "key rejected":
        changes.made = True  # OpenSSH may have added the accepted key to known_hosts.
    if failure == "key rejected":
        line = _remote_line(system or _system(), host.user, host.identity)
        raise WorkerError(f"REMOTE rejected the key. Run this on REMOTE as administrator, then run setup again:\n{line}")
    if failure:
        raise WorkerError(f"SSH to {alias} failed. Check your SSH config and run setup again.")
    click.echo(f"Testing SSH to {alias}.")
    return _ssh.probe(alias)


def _setup(alias: str, changes: Changes) -> None:
    env = _ssh.environment()
    keygen = _ssh.find_client("ssh-keygen", env)
    if keygen is None or _ssh.find_client("ssh", env) is None:
        hint = (
            "Open Optional Features and add OpenSSH Client."
            if sys.platform == "win32"
            else "Restore the OpenSSH client supplied with macOS."
            if sys.platform == "darwin"
            else "Use your package manager to add the OpenSSH client package."
        )
        raise WorkerError(f"Add the OpenSSH client on this machine, then run setup again. {hint}")
    path = config_path()
    entry = _entry(_config_bytes(path), alias)
    system = None
    if entry is not None:
        host = _existing(alias, entry)
        _check_effective(alias, host, new=False)
        _skip(f"SSH key {host.identity}")
        _skip(f"SSH config entry for {alias}")
        click.echo(f"Testing SSH to {alias}.")
        try:
            probe = _ssh.probe(alias)
        except _ssh.ProbeConnectionError:
            probe = _contact(alias, host, system, changes)
        else:
            for step in ("REMOTE setup", "host key check", "SSH sign-in test"):
                _skip(step)
    else:
        effective = _ssh.effective_config(alias)
        if effective.get("hostname", [alias])[0].lower() != alias:
            raise WorkerError(f"Host {alias} is set in another SSH config file; use it or choose another alias.")
        identity = _choose_key(path.parent, keygen, env, changes)
        system = _system()
        user = _ask("Worker user name (press Enter for legion)?") or "legion"
        if not _valid_user(user, system):
            raise WorkerError("Choose a worker user name using letters, digits, underscores or hyphens, then run setup again.")
        click.echo("Run this on REMOTE as administrator:")
        click.echo(_remote_line(system, user, identity))
        if system == "macos":
            click.echo("Use Command Line Tools for Git. If macOS blocks Remote Login in the terminal, turn it on in System Settings.")
        _ask("Press Enter after REMOTE setup finishes.")
        address = _ask("Address of REMOTE?")
        if not _ADDRESS.fullmatch(address):
            raise WorkerError("Use the address printed on REMOTE, then run setup again.")
        host = Host(address, user, identity)
        _append(path, alias, host, changes)
        _check_effective(alias, host, new=True)
        probe = _contact(alias, host, system, changes)
    if system is not None and probe.system != system:
        raise WorkerError(f"{alias} answers as {probe.system}, not {system}. Check the address, then run setup again.")
    click.echo(f"SSH to {alias} works ({probe.system}, user {host.user}).")
    click.echo(f"Next: legion account add <tool> --remote {alias}")


def _valid_user(user: str, system: WorkerSystem) -> bool:
    if system == "windows":
        return bool(_WINDOWS_USER.fullmatch(user)) and not user.endswith(".")
    return bool(_USER.fullmatch(user)) and user not in ("root", "sudo", "wheel", "admin")


def setup(alias: str) -> int:
    changes = Changes()
    try:
        if not re.fullmatch(NAME_PATTERN, alias):
            raise WorkerError("Use lowercase letters, digits and hyphens for the alias, starting with a letter.")
        if is_member(os.environ) or sys.stdin is None or sys.stdin.closed or not sys.stdin.isatty():
            raise WorkerError(f"Run legion remote setup {alias} in your own terminal; it asks you questions.")
        _setup(alias, changes)
    except (WorkerError, OSError, ValueError) as error:
        click.echo(str(error) if isinstance(error, WorkerError) else "Could not read or write SSH setup files. Check ~/.ssh and run setup again.")
        if not changes.made:
            click.echo("Nothing changed.")
        return 1
    return 0
