from pathlib import Path

import click

from legion.core._settings_models import PersonalisationSettings
from legion.services.channels import _overseer


def check_pairing_request(settings: PersonalisationSettings, home: Path, pair: str, kind: str, *, account: str | None, tool: str | None, terminal: bool, owner_command: str) -> None:
    _overseer.check_pairing(settings, pair, kind, home)
    if not terminal:
        raise _overseer.OverseerError(f"pairing requires an interactive terminal. To start without pairing, run {owner_command} --guardian <id> --account <id>")
    _overseer.check_pairing_account(settings, kind, account, tool)


def confirm_setup(*, retry: bool) -> bool:
    while True:
        answer = click.prompt(_overseer.SETUP_QUESTION, default="", show_default=False).strip().lower()
        if answer in ("", "y", "yes"):
            return True
        if answer in ("n", "no") or not retry:
            click.echo("Nothing changed.")
            return False
        click.echo("Answer yes or no.")


def ask_pairing(settings: PersonalisationSettings, home: Path, guardian: str, kinds: dict[str, str]) -> tuple[str, str] | None:
    click.echo("1) Console only")
    for number, label in enumerate(kinds.values(), 2):
        click.echo(f"{number}) {label}")
    choice = click.prompt("How do you want to connect?", type=click.IntRange(1, len(kinds) + 1))
    if choice == 1:
        return None
    kind = list(kinds)[choice - 2]
    channels = _overseer.pairing_channels(settings, kind, home)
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
        try:
            _overseer.check_pairing(settings, pair, kind, home, guardian)
        except (ValueError, _overseer.OverseerError) as error:
            click.echo(str(error))
            continue
        return kind, pair
    while True:
        pair = click.prompt("Channel id", default=f"{guardian}-{kind}").strip()
        try:
            _overseer.check_pairing(settings, pair, kind, home, guardian, new=True)
        except (ValueError, _overseer.OverseerError) as error:
            click.echo(str(error))
            continue
        return kind, pair
