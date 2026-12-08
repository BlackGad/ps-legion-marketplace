# A stopped Guardian uses the console and the Teams socket to verify a personal chat.

import asyncio
import getpass
import re
import secrets
import warnings
from collections.abc import Callable
from contextlib import ExitStack, suppress
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import UUID

import click
from filelock import FileLock, Timeout

from legion.core import _home
from legion.core._settings_models import NAME_PATTERN, Channel
from legion.services.channels import _teams

_CONNECT_TIMEOUT = 30
_CHALLENGE_TIMEOUT = 120
_AUTH_FAILED = "Teams pairing failed during socket authentication. Check the bot client ID, tenant ID and client secret, and that the bot has Socket Mode enabled."
_CHALLENGE_EXPIRED = "Teams pairing challenge expired; run the pairing command again"


def claim_bot_identities(home: Path, channel_id: str, claim: ExitStack) -> None:
    # Different channel IDs must not open pairing sockets for the same bot or publish competing bindings.
    path = _teams.folder(home, channel_id).parent / "pairing.lock"
    if not _home.owner_path_safe(path, home):
        raise _teams.TeamsError(_home.link_refusal(path))
    try:
        claim.enter_context(FileLock(path, timeout=0))
    except Timeout:
        raise _teams.TeamsError("Another Teams channel is being paired; finish it first") from None


def _require_unique_bot(home: Path, channel_id: str, client_id: str) -> None:
    directory = _teams.folder(home, channel_id).parent
    for candidate in directory.iterdir():
        if candidate.name == channel_id or not re.fullmatch(NAME_PATTERN, candidate.name):
            continue
        for slot in (0, 1):
            other = _teams.binding_at(home, candidate.name, slot)
            if other is not None and other.client_id.casefold() == client_id:
                raise _teams.TeamsError(
                    f"Teams bot client ID is already bound or reserved for channel {candidate.name}; use that channel ID or remove it with legion channel remove --id {candidate.name}"
                )


def _hidden(prompt: str) -> str:
    with warnings.catch_warnings():
        # getpass may otherwise fall back to echoing through standard input.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning:
            raise _teams.TeamsError("Teams pairing needs a terminal that can hide input") from None


def _guid(field: str) -> str:
    text = _hidden(f"Teams {field}: ").strip().lower()
    try:
        if str(UUID(text)) == text:
            return text
    except ValueError:
        pass
    raise _teams.TeamsError(f"Teams {field} must be a GUID")


async def _match_dm(app: Any, tenant_id: str, challenge: str) -> _teams.PersonalMessage:
    loop = asyncio.get_running_loop()
    ready: asyncio.Future[None] = loop.create_future()
    match: asyncio.Future[_teams.PersonalMessage] = loop.create_future()
    deadline = 0.0

    def on_ready(_event: Any) -> None:
        nonlocal deadline
        if not ready.done() and app.socket_mode.status == "ready":
            deadline = monotonic() + _CHALLENGE_TIMEOUT
            click.echo("Send the exact challenge text in a personal Teams message to the bot within two minutes.")
            ready.set_result(None)

    async def on_message(context: Any) -> None:
        if not ready.done() or match.done():
            return
        if monotonic() >= deadline:
            match.set_exception(_teams.TeamsError(_CHALLENGE_EXPIRED))
            return
        activity = context.activity
        if getattr(activity, "text", None) != challenge:
            return
        message = _teams.personal_message(activity, tenant_id)
        if message is not None:
            match.set_result(message)

    start = None
    try:
        app.socket_mode.events.on("ready", on_ready)
        app.on_message(on_message)
        # Socket Mode dials out. An explicit port bypasses the SDK's PORT fallback.
        start = asyncio.create_task(app.start(port=3978))
        await asyncio.wait({start, ready}, timeout=_CONNECT_TIMEOUT, return_when=asyncio.FIRST_COMPLETED)
        if not ready.done():
            raise _teams.TeamsError(_AUTH_FAILED)
        await asyncio.wait({start, match}, timeout=max(0, deadline - monotonic()), return_when=asyncio.FIRST_COMPLETED)
        if match.done():
            return match.result()
        if start.done():
            raise _teams.TeamsError("Teams pairing socket closed before receiving the challenge; run the pairing command again")
        raise _teams.TeamsError(_CHALLENGE_EXPIRED)
    finally:
        if start is not None:
            start.cancel()
            await asyncio.gather(start, return_exceptions=True)
        ready.cancel()
        match.cancel()
        with suppress(Exception):
            await app.stop()


def _verified_binding(client_id: str, tenant_id: str, secret: str, key: str) -> _teams.TeamsBinding | None:
    challenge = _hidden("Choose a fresh Teams pairing challenge (hidden): ")
    if not challenge.strip():
        raise _teams.TeamsError("Teams pairing challenge is required")
    click.echo("Authenticating the Teams bot and opening the pairing socket.")
    with _teams.quiet_sdk():
        try:
            app = _teams.new_app(client_id, tenant_id, secret)
        except _teams.TeamsError:
            raise
        except Exception:
            raise _teams.TeamsError(_AUTH_FAILED) from None
        try:
            message = asyncio.run(_match_dm(app, tenant_id, challenge))
        except _teams.TeamsError:
            raise
        except Exception:
            raise _teams.TeamsError("Teams pairing failed during the personal chat exchange; run the pairing command again") from None
    try:
        binding = _teams.TeamsBinding.model_validate(
            {"schemaVersion": 1, "key": key, "clientId": client_id, "tenantId": tenant_id, "senderId": message.sender_id, "conversationId": message.conversation_id}
        )
    except ValueError:
        raise _teams.TeamsError("Teams pairing received an invalid personal chat identity") from None
    click.echo(f"Confirm Teams chat {binding.conversation_id} from Entra sender {binding.sender_id} in tenant {binding.tenant_id}.")
    answer = click.prompt("Save this verified Teams chat? [y/N]", default="", show_default=False).strip().lower()
    return binding if answer == "y" else None


def pair(
    home: Path,
    channel_id: str,
    existing: Channel | None,
    verify: Callable[[], None],
    publish: Callable[[_teams.TeamsBinding], None],
) -> int:
    if not _teams.installed():
        raise _teams.TeamsError(_teams.MISSING_EXTRA)
    previous = None
    slot = 0
    if existing is not None:
        active = _teams.binding_slot(existing.target)
        previous = _teams.binding_at(home, channel_id, active)
        if previous is not None and previous.key != existing.target:
            raise _teams.TeamsError(f"Teams binding key for channel {channel_id} does not match settings; restore its verified binding")
        slot = 1 - active
    # Refuse linked or unreadable destinations before asking for credentials.
    _teams.binding_at(home, channel_id, slot)
    try:
        client_id = _guid("bot client ID")
        tenant_id = _guid("tenant ID")
        secret = _hidden("Teams client secret: ").strip()
        if not secret:
            raise _teams.TeamsError("Teams client secret is required")
        _require_unique_bot(home, channel_id, client_id)
        binding = _verified_binding(client_id, tenant_id, secret, _teams.new_binding_key(slot))
        if binding is None:
            raise click.Abort
    except (EOFError, KeyboardInterrupt, click.Abort):
        click.echo("Teams pairing cancelled.")
        return 0

    verify()
    already_saved = False
    if previous is not None and previous == binding.model_copy(update={"key": previous.key}):
        try:
            already_saved = secrets.compare_digest(_teams.read_secret(home, channel_id).encode(), secret.encode())
        except _teams.TeamsError as error:
            if error.code not in (_teams.CheckCode.MISSING_SECRET, _teams.CheckCode.UNAVAILABLE_VAULT):
                raise
        if already_saved:
            binding = previous
    if not already_saved:
        # The verified candidate reserves the bot even if interrupted before the vault or settings write.
        _teams.write_binding(home, channel_id, binding)
        _teams.store_secret(home, channel_id, binding, secret)
    del secret
    publish(binding)
    try:
        _teams.discard_inactive_binding(home, channel_id, binding.key)
    except (_teams.TeamsError, OSError):
        click.echo("The Teams chat is saved. Run pairing again to finish removing the previous binding and secret.", err=True)
    click.echo(f"skip: Teams channel {channel_id} (already done)" if already_saved else f"paired: Teams channel {channel_id}")
    return 0
