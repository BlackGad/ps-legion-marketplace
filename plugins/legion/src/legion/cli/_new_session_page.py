from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

from legion.reports._name_cells import account_cell, account_tools
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
    _style,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core import _validate
from legion.core._atomic_write import FileChangedError
from legion.core._settings_models import Agent
from legion.services.guardians._guardian import Guardian, validate_duty, validate_name
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._guardian_launch_choice import GuardianLaunchChoice
from legion.services.guardians._guardian_store import GuardianStore, missing_guardian_record

if TYPE_CHECKING:
    from legion.services.launch._plan import LaunchPlan


def _view(prompt: str, *notes: str, heading: str = "New session") -> View:
    return View([Section(heading), Lines([prompt, *notes])])


def _duty_view(heading: str, note: str) -> View:
    return _view("Guardian duty", note, heading=heading)


class NewSessionPage:
    def __init__(self, guardians: GuardianStore, *, color: bool) -> None:
        self.guardians = guardians
        self.color = color

    def guardian(self, explicit: GuardianChoice | None, finish: Callable[[GuardianChoice, bool], LaunchPlan | None], *, first: bool) -> LaunchPlan | None:
        if explicit is not None:
            return self._existing(explicit, finish, first=first)
        listing = self.guardians.list_guardians()
        problems = [_validate.problem_line(problem) for key, problem in listing.problems.items() if key not in listing.guardians]
        if not listing.guardians:
            return self.ask_identity(None, finish, first=first, problems=problems)
        selected = ""
        new_action = "new guardian"

        def open_guardian(key: str) -> LaunchPlan | None:
            nonlocal selected
            selected = key
            return self._existing(GuardianChoice(key, "first"), finish, first=False)

        def new_guardian() -> LaunchPlan | None:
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

    def account(self, name: str, accounts: Sequence[Agent], last: str | None, *, first: bool) -> str | None:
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
        view = _view(question)
        action = Page(view, [ActionGroup(rows)], color=self.color).choose(first=first, selected=last or "")
        return action() if action is not None else None

    def no_accounts(self, message: str, *, first: bool) -> None:
        Page(_view(message), color=self.color).choose(first=first)

    def _existing(self, choice: GuardianChoice, finish: Callable[[GuardianChoice, bool], LaunchPlan | None], *, first: bool) -> LaunchPlan | None:
        if GuardianLaunchChoice(self.guardians).read_identity(choice.id) is not None:
            return finish(choice, first)
        return self.ask_identity(choice, finish, first=first)

    def repair_guardian(self, guardian: str) -> None:
        name = self.guardians.guardian_name(guardian)

        def save(duty: str) -> None:
            try:
                self.guardians.save_guardian(Guardian(guardian, name, [duty]), only_if_missing=True)
            except FileChangedError as error:
                raise ValueError(str(error)) from None
            except OSError:
                raise ValueError("Legion could not save the duty. Check that Legion can write to its Guardian folder, then try again.") from None

        problem = missing_guardian_record(guardian)["problem"]
        Page(_duty_view(name, f"{problem}."), color=self.color).read(validate=save)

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
        values = [self.guardians.guardian_name(guardian) if choice else "Guardian", "developer"]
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
                view = _duty_view(heading, f"Guardian id: {guardian}")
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
                    guardian = self.guardians.new_guardian_id(answer)
                step += 1
        return None
