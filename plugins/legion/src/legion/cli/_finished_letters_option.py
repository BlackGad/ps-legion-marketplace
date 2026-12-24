from pathlib import Path

from legion.cli._inbox_view import (
    days_count,
    file_size,
)
from legion.console import (
    DangerBox,
    Lines,
    Section,
    View,
)
from legion.console._page import Page, confirm_danger
from legion.core import _settings_io
from legion.core._settings_models import MAX_FINISHED_LETTER_DAYS
from legion.host._post_client import PostClient
from legion.services.post import PostError
from legion.services.post._inbox_models import ExpiringLetters, InboxRequest

_WRONG = f"Type a whole number of days from 1 to {MAX_FINISHED_LETTER_DAYS}."


def _check(value: str) -> None:
    text = value.strip()
    if not (text.isascii() and text.isdigit() and 1 <= int(text) <= MAX_FINISHED_LETTER_DAYS):
        raise ValueError(_WRONG)


class FinishedLettersOption:
    id = "finished-letters"
    label = "Keep finished letters"
    hint = "How long you can read them in the Inbox."

    def __init__(self, home: Path, client: PostClient, *, color: bool) -> None:
        self.home = home
        self.client = client
        self.color = color

    def value(self) -> str:
        days = _settings_io.finished_letter_days(self.home)
        return "unknown" if days is None else days_count(days)

    def change(self) -> str:
        try:
            current = _settings_io.load_or_empty(self.home).finished_letter_days
            days = self.ask(current)
            if days is None or days == current or (days < current and not self.confirmed(current, days)):
                return ""
            self.save(days)
        except _settings_io.SettingsError as error:
            return str(error)
        except PostError as error:
            return f"Nothing was changed. {error}"
        return ""

    def ask(self, current: int) -> int | None:
        view = View([Section(f"Options / {self.label}"), Lines([f"Days, from 1 to {MAX_FINISHED_LETTER_DAYS}:"])])
        typed = Page(view, color=self.color).read(str(current), prefill=True, validate=_check)
        return None if typed is None else int(typed.strip())

    # Ask only when fewer days would delete letters now.
    def confirmed(self, current: int, days: int) -> bool:
        expiring = self.client.inbox(InboxRequest(action="expiring", days=days), ExpiringLetters)
        if not expiring.count:
            return True
        over = "before yesterday" if days == 1 else f"more than {days} days ago"
        box = DangerBox(
            f"Keep finished letters for {days_count(days)}?",
            {
                "Now": days_count(current),
                "New": days_count(days),
                "Deleted": f"{expiring.count} {'letter' if expiring.count == 1 else 'letters'}, {file_size(expiring.size)}",
            },
            f"Letters finished {over} are\ndeleted now. This cannot be undone.",
            "delete them",
        )
        return confirm_danger(box, color=self.color)

    def save(self, days: int) -> None:
        with _settings_io.writer(self.home, require_existing=False):
            settings = _settings_io.load_or_empty(self.home)
            _settings_io.save_locked(self.home, settings.model_copy(update={"finished_letter_days": days}))
