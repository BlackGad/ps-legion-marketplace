import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path

import click

from legion.cli._launch_prompt import ask_pairing, check_pairing_request, confirm_setup
from legion.cli._output_options import color_enabled
from legion.console import (
    Action,
    Cell,
    Lines,
    Page,
    Section,
    View,
)
from legion.core import _settings_io, _stop_event, _validate
from legion.core._guardian import Guardian, validate_duty, validate_name
from legion.core._guardian_store import list_guardians
from legion.core._output import NO_ACCOUNTS, error_line
from legion.core._settings_models import Agent
from legion.services.channels import _overseer
from legion.services.channels._guardian_choice import GuardianChoice
from legion.services.lifecycle._lifecycle import first_run


def _view(prompt: str, *notes: str) -> View:
    return View([Section("New session"), Lines([prompt, *notes])])


class NewSessionPage:
    def __init__(self, home: Path, *, color: bool) -> None:
        self.home = home
        self.color = color

    def guardian(self, assigned: GuardianChoice | None, finish: Callable[[GuardianChoice, bool], _overseer.Launch | None]) -> _overseer.Launch | None:
        if assigned is not None:
            return self._existing(assigned, finish, first=True)
        listing = list_guardians(self.home)
        problems = [_validate.problem_line(problem) for key, problem in listing.problems.items() if key not in listing.guardians]
        if not listing.guardians:
            return self._identity(None, finish, first=True, problems=problems)
        rows = []
        for key, guardian in listing.guardians.items():
            label = f"{guardian.name} ({key})" if guardian and guardian.name != key else key
            if guardian and guardian.duties:
                label += " · " + "; ".join(guardian.duties)
            if issue := listing.problems.get(key):
                label += f" · {issue['problem']}"
            rows.append(Action(key, Cell(label)))
        page = Page(_view("Which Guardian?", *problems), [rows, [Action("+", Cell("+ New Guardian", role="add"))]], color=self.color)
        selected = ""
        while (selected := page.choose(first=True, selected=selected)) is not None:
            launch = self._identity(None, finish, first=False) if selected == "+" else self._existing(GuardianChoice(selected, "first"), finish, first=False)
            if launch is not None:
                return launch
        return None

    def account(self, name: str, accounts: Sequence[Agent], last: str | None, *, first: bool, empty: str) -> str | None:
        rows = [Action(agent.id, Cell(f"{agent.id} ({agent.tool})" + (" (last)" if agent.id == last else ""), role="account")) for agent in accounts]
        prompt = f"Which account should {name} use?" if accounts else empty
        return Page(_view(prompt), [rows], color=self.color).choose(first=first)

    def no_accounts(self, owner_command: str) -> None:
        Page(_view("No accounts yet.", f"Run {owner_command} account add to see the tools."), color=self.color).choose(first=True)

    def _existing(self, choice: GuardianChoice, finish: Callable[[GuardianChoice, bool], _overseer.Launch | None], *, first: bool) -> _overseer.Launch | None:
        if _overseer.read_identity(self.home, choice.id) is not None:
            return finish(choice, first)
        return self._identity(choice, finish, first=first)

    def _identity(self, choice: GuardianChoice | None, finish: Callable[[GuardianChoice, bool], _overseer.Launch | None], *, first: bool, problems: Sequence[str] = ()) -> _overseer.Launch | None:
        guardian = choice.id if choice else ""
        values = [_overseer.guardian_name(self.home, guardian) if choice else "Guardian", "developer"]
        if choice is None:
            values.append("")
        step = 0
        while step >= 0:
            if step == len(values):
                name, duty = values[:2]
                if choice is None:
                    profile = f"# {name}\n"
                    if tone := values[2]:
                        profile += f"\n## Persona and tone\n{tone}\n"
                    ready = GuardianChoice(guardian, "first", Guardian(guardian, name, [duty]), profile)
                else:
                    ready = replace(choice, identity=Guardian(choice.id, name, [duty]))
                if (launch := finish(ready, False)) is not None:
                    return launch
                step -= 1
                continue
            if step == 0:
                view = _view("Guardian name", *problems)
                validate = validate_name
            elif step == 1:
                view = _view("Guardian duty", f"Guardian id: {guardian}")
                validate = validate_duty
            else:
                view = _view("Persona and tone (optional, you can change it later in conversation)")
                validate = None
            answer = Page(view, color=self.color).read(values[step], first=first and step == 0, validate=validate)
            if answer is None:
                step -= 1
            else:
                values[step] = answer
                if step == 0 and choice is None:
                    guardian = _overseer.new_guardian_id(self.home, answer)
                step += 1
        return None


def launch(
    repo: Path,
    home: Path,
    *,
    owner_command: str,
    no_color: bool,
    account: str | None,
    guardian: str | None,
    tool: str | None,
    channels: tuple[str, ...],
    no_channel: bool,
    arguments: tuple[str, ...],
    pick: bool,
    pair: str | None,
    kind: str | None,
) -> int:
    interactive_input = sys.stdin.isatty()
    terminal = interactive_input and sys.stdout.isatty()
    fully_specified = bool(guardian and account)
    pages = NewSessionPage(home, color=color_enabled(sys.stdout, no_color=no_color))
    missing_options = f"Without a terminal, run {owner_command} --guardian <id> --account <id>"
    _overseer.check_launch_options(channels=channels, no_channel=no_channel, pair=pair, kind=kind)
    if not terminal and pair is None and not fully_specified:
        raise _overseer.OverseerError(missing_options)
    settings = _settings_io.load_or_empty(home)
    if not settings.agents and pair is None:
        if fully_specified:
            raise _overseer.OverseerError(NO_ACCOUNTS)
        pages.no_accounts(owner_command)
        return 0
    repo = _overseer.launch_repository(repo)
    pairing_kind = "telegram" if kind is None else kind
    if pair is not None:
        check_pairing_request(settings, home, pair, pairing_kind, account=account, tool=tool, terminal=interactive_input, owner_command=owner_command)
    assigned = _overseer.assigned_guardian(repo, home, guardian)
    had_scaffold = (repo / ".legion").exists()
    needs_setup = _overseer.repository_needs_setup(repo)
    if needs_setup and not interactive_input:
        raise _overseer.OverseerError(_overseer.SETUP_QUESTION)
    warnings: list[str] = []

    def prepare(choice: GuardianChoice, first: bool) -> _overseer.Launch | None:
        pairing = (pairing_kind, pair) if pair is not None else None
        console_only = no_channel
        if choice.selection == "first" and pairing is None and not (pick or channels or no_channel):
            kinds = _overseer.pairing_options(settings, choice.id, account, tool)
            if kinds:
                pairing = ask_pairing(settings, home, choice.id, kinds)
                console_only = pairing is None and not any(row.guardian == choice.id for row in settings.channels)

        def build(picked: str | None) -> _overseer.Launch:
            warnings.clear()
            return _overseer.prepare_launch(
                repo,
                home,
                settings,
                choice,
                account=account,
                picked_account=picked,
                tool=tool,
                channels=channels,
                arguments=arguments,
                no_channel=console_only,
                pick=pick,
                pairing=pairing,
                warn=warnings.append,
            )

        return _with_account(pages, choice, build, terminal=terminal, first=first)

    if assigned is None and not terminal:
        raise _overseer.OverseerError(missing_options)
    try:
        ready = pages.guardian(assigned, prepare) if assigned is None or (terminal and not fully_specified) else prepare(assigned, True)
    except _overseer.OverseerError:
        for warning in warnings:
            click.echo(warning, err=True)
        raise
    if ready is None:
        return 0
    ready.had_scaffold = had_scaffold
    return _start(repo, home, ready, account=account, pair=pair, needs_setup=needs_setup, warnings=warnings)


def _with_account(pages: NewSessionPage, choice: GuardianChoice, build: Callable[[str | None], _overseer.Launch], *, terminal: bool, first: bool) -> _overseer.Launch | None:
    try:
        return build(None)
    except _overseer.OverseerError as error:
        if not terminal or error.accounts is None:
            raise
        name = choice.identity.name if choice.identity is not None else _overseer.guardian_name(pages.home, choice.id)
        selected = pages.account(name, error.accounts, error.last, first=first, empty=str(error))
    return build(selected) if selected is not None else None


def _start(repo: Path, home: Path, ready: _overseer.Launch, *, account: str | None, pair: str | None, needs_setup: bool, warnings: list[str]) -> int:
    if needs_setup and not confirm_setup(retry=ready.profile is not None):
        return 0
    if pair is None:
        first_run(home)
    ready.setup_project = needs_setup
    for warning in warnings:
        click.echo(warning, err=True)
    if ready.pairing is None:
        return _overseer.start_launch(repo, ready, in_place=not account)
    pairing_command = "this again"
    if pair is None:
        pairing_kind, channel = ready.pairing
        pairing_command = f"legion --pair {channel} --kind {pairing_kind}"
    code = _overseer.start_launch(repo, ready, in_place=True, pairing_command=pairing_command)
    if code and not _stop_event.stop_raised(home):
        click.echo(error_line(f"the launch failed with exit code {code}"), err=True)
    return code
