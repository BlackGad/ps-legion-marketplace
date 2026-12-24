from pathlib import Path

import click

from legion.core._launch_record import Pairing
from legion.core._settings_models import PersonalisationSettings
from legion.services.channels import _pairing
from legion.services.guardians._overseer_error import OverseerError
from legion.services.guardians._guardian_store import GuardianStore


def check_pairing_request(settings: PersonalisationSettings, home: Path, pairing: Pairing, *, account: str | None, tool: str | None, terminal: bool, owner_command: str) -> None:
    _pairing.check_pairing(settings, pairing, home)
    if not terminal:
        raise OverseerError(f"pairing requires an interactive terminal. To start without pairing, run {owner_command} --guardian <id> --account <id>")
    _pairing.check_pairing_account(settings, pairing.kind, account, tool)


def ask_pairing(settings: PersonalisationSettings, guardians: GuardianStore, guardian: str, kinds: dict[str, str]) -> Pairing | None:
    home = guardians.home
    click.echo("1) Console only")
    for number, label in enumerate(kinds.values(), 2):
        click.echo(f"{number}) {label}")
    choice = click.prompt("How do you want to connect?", type=click.IntRange(1, len(kinds) + 1))
    if choice == 1:
        return None
    kind = list(kinds)[choice - 2]
    channels = _pairing.pairing_channels(settings, kind, guardians)
    existing = sorted(channels)
    for number, channel in enumerate(existing, 1):
        owner = channels[channel]
        entry = f"{channel} (occupied by {owner})" if owner is not None else channel
        click.echo(f"{number}) {entry}")
    create = len(existing) + 1
    click.echo(f"{create}) Create a new channel")
    while True:
        choice = click.prompt("Which channel?", type=click.IntRange(1, create))
        if choice == create:
            break
        pair = existing[choice - 1]
        if (owner := channels[pair]) is not None:
            click.echo(f"{pair} is occupied by {owner}.")
            continue
        pairing = Pairing(kind, pair)
        try:
            _pairing.check_pairing(settings, pairing, home, guardian)
        except (ValueError, OverseerError) as error:
            click.echo(str(error))
            continue
        return pairing
    while True:
        pair = click.prompt("Channel id", default=f"{guardian}-{kind}").strip()
        pairing = Pairing(kind, pair)
        try:
            _pairing.check_pairing(settings, pairing, home, guardian, new=True)
        except (ValueError, OverseerError) as error:
            click.echo(str(error))
            continue
        return pairing
