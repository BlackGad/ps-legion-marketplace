import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path

import click

from legion.cli._launch_prompt import ask_pairing, check_pairing_request
from legion.cli._name_cells import account_cell, account_tools
from legion.cli._output_options import color_enabled
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
    _style,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, discard_terminal_input
from legion.core import _settings_io, _stop_event, _validate
from legion.core._output import NO_ACCOUNTS, error_line
from legion.core._settings_models import Agent
from legion.services.channels import _overseer
from legion.services.guardians._guardian import Guardian, validate_duty, validate_name
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.lifecycle._lifecycle import first_run
from legion.services.sessions._session_store import SessionStore


def _view(prompt: str, *notes: str, heading: str = "New session") -> View:
    return View([Section(heading), Lines([prompt, *notes])])


class NewSessionPage:
    def __init__(self, home: Path, *, color: bool, guardian_store: GuardianStore) -> None:
        self.guardian_store = guardian_store
        self.home = home
        self.color = color

    def guardian(self, explicit: GuardianChoice | None, finish: Callable[[GuardianChoice, bool], _overseer.Launch | None], *, first: bool) -> _overseer.Launch | None:
        if explicit is not None:
            return self._existing(explicit, finish, first=first)
        listing = self.guardian_store.list_guardians()
        problems = [_validate.problem_line(problem) for key, problem in listing.problems.items() if key not in listing.guardians]
        if not listing.guardians:
            return self.ask_identity(None, finish, first=first, problems=problems)
        selected = ""
        new_action = "new guardian"

        def open_guardian(key: str) -> _overseer.Launch | None:
            nonlocal selected
            selected = key
            return self._existing(GuardianChoice(key, "first"), finish, first=False)

        def new_guardian() -> _overseer.Launch | None:
            nonlocal selected
            selected = new_action
            return self.ask_identity(None, finish, first=False)

        rows = []
        for key, guardian in listing.guardians.items():
            label = f"{guardian.name} ({key})" if guardian and guardian.name != key else key
            parts = [Cell(label, role="guardian")]
            if guardian and guardian.duties:
                parts.append(Cell(_style.SEPARATOR + "; ".join(guardian.duties)))
            if issue := listing.problems.get(key):
                parts.append(Cell(_style.SEPARATOR + issue["problem"]))
            rows.append(Action(key, Cell(parts=parts), partial(open_guardian, key)))
        add = ActionGroup([Action(new_action, Cell("New Guardian", mark="add", role="add"), new_guardian)])
        page = Page(_view("Which Guardian?", *problems), [ActionGroup(rows), add], color=self.color)
        while (action := page.choose(first=first, selected=selected)) is not None:
            if (launch := action()) is not None:
                return launch
        return None

    def account(self, name: str, accounts: Sequence[Agent], last: str | None, *, first: bool, heading: str = "New session", note: str = "") -> str | None:
        tools = account_tools(agent.tool for agent in accounts)
        rows = [
            Action(
                agent.id,
                account_cell(f"{agent.id} ({agent.tool})" + (" (last)" if agent.id == last else ""), agent.tool, tools.get(agent.tool), tool_in_columns=True),
                partial(str, agent.id),
            )
            for agent in accounts
        ]
        question = f"Which account should {name} use?"
        view = View([Section(heading), Lines([note, question] if note else [question])])
        action = Page(view, [ActionGroup(rows)], color=self.color).choose(first=first, selected=last or "")
        return action() if action is not None else None

    def no_accounts(self, message: str, *, first: bool) -> None:
        Page(_view(message), color=self.color).choose(first=first)

    def _existing(self, choice: GuardianChoice, finish: Callable[[GuardianChoice, bool], _overseer.Launch | None], *, first: bool) -> _overseer.Launch | None:
        if self.guardian_store.read_identity(choice.id) is not None:
            return finish(choice, first)
        return self.ask_identity(choice, finish, first=first)

    def ask_identity[R](
        self,
        choice: GuardianChoice | None,
        finish: Callable[[GuardianChoice, bool], R | None],
        *,
        first: bool,
        problems: Sequence[str] = (),
        heading: str = "New session",
    ) -> R | None:
        guardian = choice.id if choice else ""
        values = [self.guardian_store.guardian_name(guardian) if choice else "Guardian", "developer"]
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
                if (result := finish(ready, False)) is not None:
                    return result
                step -= 1
                continue
            if step == 0:
                view = _view("Guardian name", *problems, heading=heading)
                validate = validate_name
            elif step == 1:
                view = _view("Guardian duty", f"Guardian id: {guardian}", heading=heading)
                validate = validate_duty
            else:
                view = _view("Persona and tone (optional, you can change it later in conversation)", heading=heading)
                validate = None
            answer = Page(view, color=self.color).read(values[step], first=first and step == 0, validate=validate)
            if answer is None:
                step -= 1
            else:
                values[step] = answer
                if step == 0 and choice is None:
                    guardian = self.guardian_store.new_guardian_id(answer)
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
    pair: str | None,
    kind: str | None,
    first: bool = True,
    after_start: Callable[[], None] | None = None,
    guardian_store: GuardianStore,
    session_store: SessionStore,
) -> int | None:
    interactive_input = sys.stdin.isatty()
    terminal = interactive_input and sys.stdout.isatty()
    fully_specified = bool(guardian and account)
    pages = NewSessionPage(home, color=color_enabled(sys.stdout, no_color=no_color), guardian_store=guardian_store)
    missing_options = f"Without a terminal, run {owner_command} --guardian <id> --account <id> or {owner_command} --session <short id>"
    _overseer.check_launch_options(channels=channels, no_channel=no_channel, pair=pair, kind=kind)
    if not terminal and pair is None and not fully_specified:
        raise _overseer.OverseerError(missing_options)
    settings = _settings_io.load_or_empty(home)
    if not settings.agents and pair is None:
        message = NO_ACCOUNTS.replace("legion account add", f"{owner_command} account add")
        if not fully_specified:
            pages.no_accounts(message, first=first)
            if not first:
                click.echo(message, err=True)
                return None
        raise _overseer.OverseerError(message)
    repo = _overseer.launch_folder(repo)
    pairing_kind = "telegram" if kind is None else kind
    if pair is not None:
        check_pairing_request(settings, home, pair, pairing_kind, account=account, tool=tool, terminal=interactive_input, owner_command=owner_command)

    def prepare(choice: GuardianChoice, first: bool) -> _overseer.Launch | None:
        pairing = (pairing_kind, pair) if pair is not None else None
        console_only = no_channel
        if choice.selection == "first" and pairing is None and not (channels or no_channel):
            kinds = _overseer.pairing_options(settings, choice.id, account, tool)
            if kinds:
                pairing = ask_pairing(settings, home, choice.id, kinds, guardian_store=guardian_store)
                console_only = pairing is None and not any(row.guardian == choice.id for row in settings.channels)

        def build(picked: str | None) -> _overseer.Launch:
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
                pairing=pairing,
                guardian_store=guardian_store,
                session_store=session_store,
            )

        return _with_account(pages, choice, build, terminal=terminal, first=first, guardian_store=guardian_store)

    explicit = GuardianChoice(guardian, "explicit") if guardian is not None else None
    if explicit is None and not terminal:
        raise _overseer.OverseerError(missing_options)
    ready = pages.guardian(explicit, prepare, first=first) if explicit is None or (terminal and not fully_specified) else prepare(explicit, first)
    if ready is None:
        return None
    if terminal and not fully_specified:
        discard_terminal_input()
    return _start(repo, home, ready, pair=pair, after_start=after_start, guardian_store=guardian_store, session_store=session_store)


def _with_account(
    pages: NewSessionPage, choice: GuardianChoice, build: Callable[[str | None], _overseer.Launch], *, terminal: bool, first: bool, guardian_store: GuardianStore
) -> _overseer.Launch | None:
    try:
        return build(None)
    except _overseer.OverseerError as error:
        if not terminal or not error.accounts:
            raise
        name = choice.identity.name if choice.identity is not None else guardian_store.guardian_name(choice.id)
        selected = pages.account(name, error.accounts, error.last, first=first)
    return build(selected) if selected is not None else None


def _start(repo: Path, home: Path, ready: _overseer.Launch, *, pair: str | None, after_start: Callable[[], None] | None, guardian_store: GuardianStore, session_store: SessionStore) -> int:
    if pair is None:
        first_run(home)
    if ready.pairing is None:
        return _overseer.start_launch(repo, ready, after_start=after_start, guardian_store=guardian_store, session_store=session_store)
    pairing_command = "this again"
    if pair is None:
        pairing_kind, channel = ready.pairing
        pairing_command = f"legion --pair {channel} --kind {pairing_kind}"
    code = _overseer.start_launch(repo, ready, pairing_command=pairing_command, after_start=after_start, guardian_store=guardian_store, session_store=session_store)
    if code and not _stop_event.stop_raised(home):
        click.echo(error_line(f"the launch failed with exit code {code}"), err=True)
    return code
