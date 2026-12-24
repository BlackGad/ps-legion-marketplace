from dataclasses import replace
from pathlib import Path

from legion.console import DangerBox
from legion.console._page import confirm_danger
from legion.console._text_page import TextPage
from legion.services.guardians._guardian import DUTY_LIMIT, Guardian
from legion.services.guardians._guardian_store import GuardianStore

TEXT_CHANGED = "Your draft is still here and Save will replace the newer text."
ADD_DRAFT = "Your draft is still here and Save will add it to the current duties."


def _same_row(opened: list[str], index: int, current: list[str]) -> bool:
    return len(current) == len(opened) and current[:index] == opened[:index] and current[index + 1 :] == opened[index + 1 :]


class DutyEditor:
    def __init__(self, home: Path, guardian: str, *, color: bool, guardian_store: GuardianStore) -> None:
        self.guardian_store = guardian_store
        self.home = home
        self.guardian = guardian
        self.color = color

    def edit(self, displayed: list[str], index: int | None = None) -> str | None:
        guardian = self.guardian_store.read_guardian(self.guardian)
        if guardian is None:
            raise ValueError(f"{self.guardian}/guardian.json is missing.")
        opened = guardian.duties
        original = ""
        if index is not None:
            original = displayed[index]
            if original in opened:
                index = opened.index(original)
            elif _same_row(displayed, index, opened):
                original = opened[index]
            else:
                opened = displayed

        selected = ""
        replace_confirmed: str | None = None
        add_confirmed = False

        def save(draft: str) -> None:
            duty = " ".join(draft.replace("\t", " ").splitlines())

            def update(current: Guardian) -> Guardian:
                nonlocal selected, replace_confirmed, add_confirmed
                duties = list(current.duties)
                position = len(duties)
                if index is not None:
                    if original in duties:
                        position = duties.index(original)
                    elif _same_row(opened, index, duties):
                        position = index
                        if replace_confirmed != duties[index]:
                            replace_confirmed = duties[index]
                            add_confirmed = False
                            raise ValueError(TEXT_CHANGED)
                    elif not add_confirmed:
                        add_confirmed = True
                        replace_confirmed = None
                        raise ValueError(ADD_DRAFT)
                duties[position : position + 1] = [duty]
                selected = f"duty-{position}"
                return replace(current, duties=duties)

            self.guardian_store.edit_guardian(self.guardian, update)

        page = TextPage(f"{guardian.name} · Duty", "What this Guardian does.", original, limit=DUTY_LIMIT, color=self.color)
        return selected if page.edit(save=save) is not None else None

    def delete(self, duty: str, index: int) -> str | None:
        box = DangerBox("Delete this duty?", {"Duty": duty}, "This cannot be undone.", "delete")
        if not confirm_danger(box, color=self.color):
            return None

        def remove(current: Guardian) -> Guardian:
            nonlocal index
            duties = list(current.duties)
            if duty not in duties:
                raise ValueError("This duty was changed or deleted meanwhile. The list shows the current duties.")
            index = duties.index(duty)
            del duties[index]
            return replace(current, duties=duties)

        updated = self.guardian_store.edit_guardian(self.guardian, remove)
        return f"duty-{min(index, len(updated.duties) - 1)}"
