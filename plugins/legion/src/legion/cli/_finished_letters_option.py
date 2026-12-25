from pathlib import Path

from legion.reports._inbox_view import (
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


# The length is checked before converting, so a long paste is explained like any wrong value.
def _days(value: str) -> int:
    digits = value.strip().lstrip("0")
    if not (digits.isascii() and digits.isdigit() and len(digits) <= len(str(MAX_FINISHED_LETTER_DAYS)) and int(digits) <= MAX_FINISHED_LETTER_DAYS):
        raise ValueError(_WRONG)
    return int(digits)


class FinishedLettersOption:
    id = "finished-letters"
    label = "Keep finished letters"
    hint = "How long Inbox keeps them."

    def __init__(self, home: Path, client: PostClient, *, color: bool) -> None:
        self.home = home
        self.client = client
        self.color = color

    def value(self) -> str:
        try:
            return days_count(_settings_io.load_or_empty(self.home, references=False).finished_letter_days)
        except _settings_io.SettingsError:
            return "unknown"

    def change(self) -> str:
        try:
            days = self.ask(_settings_io.load_or_empty(self.home).finished_letter_days)
            if days is None:
                return ""
            # Another window can have saved since the question. None: nothing is deleted now.
            kept = _settings_io.finished_letter_days(self.home)
            if days == kept or ((kept is None or days < kept) and not self.confirmed(kept, days)):
                return ""
            self.save(days)
        except _settings_io.SettingsError as error:
            return str(error)
        except PostError as error:
            return f"Nothing was changed. {error}"
        return ""

    def ask(self, current: int) -> int | None:
        view = View([Section(f"Options / {self.label}"), Lines([f"Days, from 1 to {MAX_FINISHED_LETTER_DAYS}:"])])
        typed = Page(view, color=self.color).read(str(current), prefill=True, validate=_days)
        return None if typed is None else _days(typed)

    # Ask only when fewer days would delete letters now.
    def confirmed(self, kept: int | None, days: int) -> bool:
        expiring = self.client.inbox(InboxRequest(action="expiring", days=days), ExpiringLetters)
        if not expiring.count:
            return True
        over = f"more than {days_count(days)} ago"
        box = DangerBox(
            f"Keep finished letters for {days_count(days)}?",
            {
                "Now": "all kept" if kept is None else days_count(kept),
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
