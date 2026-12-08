# Teams binding and OS vault access. The settings target is only the binding key.

import ctypes
import os
import re
import subprocess
import sys
from contextlib import closing, contextmanager
from enum import IntEnum
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated

from pydantic import StringConstraints

from legion.core import _home, _run, _settings_io
from legion.core._atomic_write import atomic_write_bytes
from legion.core._settings_models import (
    NAME_PATTERN,
    Channel,
    ChannelDescriptor,
    SchemaVersion,
    SettingsModel,
)
from legion.core._validate import load_descriptors

VAULT_CHECK_TIMEOUT = 5
MISSING_EXTRA = "Teams dependencies are missing; run legion setup --teams"
_BINDING_FILE = "binding.json"
_VAULT_ACCOUNT = "client-secret"


# Only fixed messages and status codes cross the probe boundary.
class CheckCode(IntEnum):
    READY = 0
    INVALID_BINDING = 3
    MISSING_EXTRA = 4
    UNSUPPORTED_VAULT = 5
    MISSING_SECRET = 6
    UNAVAILABLE_VAULT = 7


_VAULT_ERRORS = {
    CheckCode.INVALID_BINDING: "Teams binding is unavailable; check the channel binding",
    CheckCode.MISSING_EXTRA: MISSING_EXTRA,
    CheckCode.UNSUPPORTED_VAULT: "Teams vault check for client secret requires a supported OS vault",
    CheckCode.MISSING_SECRET: "Teams vault check could not find the client secret; restore it in the OS vault",
    CheckCode.UNAVAILABLE_VAULT: "Teams vault check for client secret failed; unlock or restore access to the OS vault",
}


class TeamsError(ValueError):
    def __init__(self, message: str, code: CheckCode = CheckCode.INVALID_BINDING) -> None:
        super().__init__(message)
        self.code = code


RoutingValue = Annotated[str, StringConstraints(min_length=1, pattern=r"^[^\s\x00-\x1f\x7f]+$")]


class TeamsBinding(SettingsModel):
    schema_version: SchemaVersion
    key: RoutingValue
    client_id: RoutingValue
    tenant_id: RoutingValue
    sender_id: RoutingValue
    conversation_id: RoutingValue


def installed() -> bool:
    try:
        return all(find_spec(module) is not None for module in ("keyring", "microsoft_teams.apps", "microsoft_teams.api"))
    except (ImportError, ValueError):
        return False


def folder(home: Path, channel_id: str) -> Path:
    if not re.fullmatch(NAME_PATTERN, channel_id):
        raise TeamsError("Teams binding has an invalid channel ID")
    return _home.channel_folder("channels/teams", channel_id, home)


def _binding_path(home: Path, channel_id: str) -> Path:
    path = folder(home, channel_id) / _BINDING_FILE
    if not _home.owner_path_safe(path, home):
        raise TeamsError(f"Teams binding: {_home.link_refusal(path)}")
    return path


def read_binding(home: Path, channel: Channel) -> TeamsBinding:
    path = _binding_path(home, channel.id)
    try:
        if not path.is_file():
            raise TeamsError(f"Teams binding for channel {channel.id} is missing; restore its verified binding")
        if os.name != "nt" and path.stat().st_mode & 0o077:
            raise TeamsError(f"Teams binding for channel {channel.id} must be readable only by its owner")
        binding = TeamsBinding.model_validate_json(path.read_bytes())
    except TeamsError:
        raise
    except (OSError, ValueError):
        raise TeamsError(f"Teams binding for channel {channel.id} is unreadable or invalid; restore its verified binding") from None
    if binding.key != channel.target:
        raise TeamsError(f"Teams binding key for channel {channel.id} does not match settings; restore its verified binding")
    return binding


def write_binding(home: Path, channel_id: str, binding: TeamsBinding) -> None:
    path = _binding_path(home, channel_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write_bytes(path, (binding.model_dump_json(by_alias=True, indent=2) + "\n").encode("utf-8"), keep_mode=False)


def _service(home: Path, channel_id: str) -> str:
    folder(home, channel_id)  # Validate the same ID used to address the binding.
    return f"legion:teams:{os.path.normcase(str(_home.resolve_directory(home)))}:{channel_id}"


@contextmanager
def _keychain():
    # The pinned keyring backend uses Security.framework and can otherwise prompt.
    backend = import_module("keyring.backends.macOS")
    security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
    get_allowed = security.SecKeychainGetUserInteractionAllowed
    set_allowed = security.SecKeychainSetUserInteractionAllowed
    get_allowed.argtypes = [ctypes.POINTER(ctypes.c_ubyte)]
    set_allowed.argtypes = [ctypes.c_ubyte]
    previous = ctypes.c_ubyte()
    if get_allowed(ctypes.byref(previous)) or set_allowed(0):
        raise TeamsError(_VAULT_ERRORS[CheckCode.UNAVAILABLE_VAULT], CheckCode.UNAVAILABLE_VAULT)
    try:
        yield backend.Keyring()
    finally:
        set_allowed(previous)


def _secret_service():
    secretstorage = import_module("secretstorage")
    backend = import_module("keyring.backends.SecretService")
    locked = import_module("keyring.errors").KeyringLocked

    class UnattendedSecretService(backend.Keyring):
        def get_preferred_collection(self):
            connection = secretstorage.dbus_init()
            try:
                # Address the default alias directly. get_default_collection can create a collection.
                collection = secretstorage.Collection(connection, "/org/freedesktop/secrets/aliases/default")
                self.unlock(collection)
                return collection
            except BaseException:
                connection.close()
                raise

        def unlock(self, item):
            if item.is_locked():
                raise locked()

        def delete_password(self, service, username):
            collection = self.get_preferred_collection()
            with closing(collection.connection):
                for item in collection.search_items(self._query(service, username)):
                    self.unlock(item)
                    item.delete()
                    return

    return UnattendedSecretService()


@contextmanager
def _vault(stage: str):
    if find_spec("keyring") is None:
        raise TeamsError(MISSING_EXTRA, CheckCode.MISSING_EXTRA)
    try:
        # Select OS backends directly. Keyring's configured and fallback backends are never used.
        if sys.platform == "darwin":
            with _keychain() as backend:
                yield backend
        elif sys.platform == "win32":
            yield import_module("keyring.backends.Windows").WinVaultKeyring()
        elif sys.platform == "linux":
            yield _secret_service()
        else:
            raise TeamsError(_VAULT_ERRORS[CheckCode.UNSUPPORTED_VAULT], CheckCode.UNSUPPORTED_VAULT)
    except TeamsError:
        raise
    except ImportError:
        raise TeamsError(_VAULT_ERRORS[CheckCode.UNSUPPORTED_VAULT], CheckCode.UNSUPPORTED_VAULT) from None
    except Exception:
        # The backend can include arbitrary content in an exception. Keep only the stage and field.
        raise TeamsError(f"Teams vault {stage} for client secret failed; unlock or restore access to the OS vault", CheckCode.UNAVAILABLE_VAULT) from None


def read_secret(home: Path, channel_id: str) -> str:
    service = _service(home, channel_id)
    with _vault("check") as vault:
        secret = vault.get_password(service, _VAULT_ACCOUNT)
    if not secret:
        raise TeamsError(_VAULT_ERRORS[CheckCode.MISSING_SECRET], CheckCode.MISSING_SECRET)
    return secret


def store_secret(home: Path, channel_id: str, secret: str) -> None:
    service = _service(home, channel_id)
    with _vault("store") as vault:
        vault.set_password(service, _VAULT_ACCOUNT, secret)


def delete_secret(home: Path, channel_id: str) -> None:
    service = _service(home, channel_id)
    with _vault("delete") as vault:
        if vault.get_password(service, _VAULT_ACCOUNT) is not None:
            vault.delete_password(service, _VAULT_ACCOUNT)


def check_credential(home: Path, channel_id: str) -> None:
    if not installed():
        raise TeamsError(MISSING_EXTRA, CheckCode.MISSING_EXTRA)
    settings = _settings_io.load(home)
    channel = next((row for row in settings.channels if row.id == channel_id and row.kind == "teams"), None)
    if channel is None:
        raise TeamsError("Teams binding is no longer registered")
    read_binding(home, channel)
    read_secret(home, channel_id)


def command_environment() -> dict[str, str]:
    descriptors = load_descriptors(ChannelDescriptor, "channel.json")
    names = {name.casefold() for item in descriptors if item.id == "teams" for state in (item.state or {}).values() for name in (state.variable, *state.remove)}
    return {name: value for name, value in _run.launch_environment().items() if name.casefold() not in names}


def vault_ready(home: Path, channel: Channel) -> None:
    if not installed():
        raise TeamsError(MISSING_EXTRA, CheckCode.MISSING_EXTRA)
    read_binding(home, channel)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "legion.cli", "--home", str(home), "teams", "check", "--channel", channel.id],
            env=command_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=VAULT_CHECK_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise TeamsError("Teams vault check for client secret timed out; check the OS vault and try again", CheckCode.UNAVAILABLE_VAULT) from None
    except OSError:
        raise TeamsError("Teams vault check for client secret could not start; run legion setup --teams", CheckCode.UNAVAILABLE_VAULT) from None
    if result.returncode != CheckCode.READY:
        try:
            code = CheckCode(result.returncode)
        except ValueError:
            code = CheckCode.UNAVAILABLE_VAULT
        raise TeamsError(_VAULT_ERRORS[code], code)
