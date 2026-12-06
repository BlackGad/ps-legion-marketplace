# Recognize a limit hit in the stream a member prints, and record it the moment it is seen.

import re
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import (
    UTC,
    date,
    datetime,
    timedelta,
    tzinfo,
)
from datetime import time as clock_time
from pathlib import Path

from legion.core._settings_models import Agent
from legion.services.limits._models import limit_reached_line
from legion.services.limits._readings import record_hit

CODEX_HIT = re.compile(r"ERROR: You've hit your usage limit\.")
CODEX_RETRY = re.compile(r"try again at (?:([A-Za-z]{3}) (\d{1,2})(?:st|nd|rd|th)?, (\d{4}) )?(\d{1,2}):(\d\d) ?([AP]M)\.?\s*$", re.IGNORECASE)
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
COPILOT_HIT = "Error: You have exceeded your monthly quota."
CLAUDE_HIT = re.compile(r"Claude AI usage limit reached\|(\d{9,11})\s*$")


@dataclass(frozen=True)
class Hit:
    reset_at: datetime | None
    # A terminal hit ends the work; a rejected window event alone does not.
    terminal: bool = True


def epoch_reset(seconds: float) -> datetime | None:
    try:
        return datetime.fromtimestamp(seconds, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def claude_result_hit(text: str) -> Hit | None:
    found = CLAUDE_HIT.fullmatch(text.strip())
    return Hit(epoch_reset(int(found[1]))) if found else None


# The next time the clock shows this time in the emitting process's zone (None: the local zone), or that time on the stated day.
# A clock that is missing, ambiguous or nonexistent in that zone gives no instant.
def next_clock(hour: int, minute: int, meridiem: str, now: datetime, zone: tzinfo | None, stated_day: date | None = None) -> datetime | None:
    if not 1 <= hour <= 12 or minute > 59:
        return None
    hour = hour % 12 + (12 if meridiem.upper() == "PM" else 0)
    here = now.astimezone(zone)
    for day in [stated_day] if stated_day else [here.date(), here.date() + timedelta(days=1)]:
        naive = datetime.combine(day, clock_time(hour, minute))
        first = naive.replace(tzinfo=zone, fold=0).astimezone(zone) if zone else naive.astimezone()
        second = naive.replace(tzinfo=zone, fold=1).astimezone(zone) if zone else naive.replace(fold=1).astimezone()
        if first.utcoffset() != second.utcoffset() or first.replace(tzinfo=None) != naive:
            return None
        # The printed minute may still be running: 8:52 PM printed at 8:52:10 is not tomorrow.
        if first > now - timedelta(seconds=60):
            return first.astimezone(UTC)
    return None


def _stated_day(retry: re.Match[str]) -> date | None:
    month = retry[1].lower()
    with suppress(ValueError):
        return date(int(retry[3]), MONTHS.index(month) + 1, int(retry[2])) if month in MONTHS else None
    return None


def stderr_hit(tool: str, line: str, now: datetime, zone: tzinfo | None) -> Hit | None:
    text = line.strip()
    if tool == "copilot":
        return Hit(None) if text == COPILOT_HIT else None
    if tool == "codex" and CODEX_HIT.match(text):
        retry = CODEX_RETRY.search(text)
        day = _stated_day(retry) if retry and retry[1] else None
        # A stated date that is not a real date leaves the reset unknown rather than falling back to the next clock.
        if retry is None or (retry[1] and day is None):
            return Hit(None)
        return Hit(next_clock(int(retry[4]), int(retry[5]), retry[6], now, zone, day))
    return None


class HitWatch:
    def __init__(self, home: Path, agent: Agent, on_hit: Callable[[str, bool], None] | None, *, zone: tzinfo | None = None) -> None:
        self.home, self.agent, self.on_hit, self.zone = home, agent, on_hit, zone
        self.candidate: Hit | None = None

    # Codex prints quoted text and command output on stderr too, so its line counts only if it is the last one
    # the process printed; finish() confirms it.
    def stderr(self, line: bytes) -> None:
        text = line.decode("utf-8", errors="replace")
        if not text.strip():
            return
        hit = stderr_hit(self.agent.tool, text, datetime.now(UTC), self.zone)
        if self.agent.tool == "codex":
            self.candidate = hit
        elif hit:
            self.seen(hit)

    def finish(self) -> None:
        if self.candidate:
            self.seen(self.candidate)
            self.candidate = None

    # The account reading is written first; a failed write is shown and the run still gets its line.
    def seen(self, hit: Hit) -> None:
        if not record_hit(self.home, self.agent, time.time(), hit.reset_at):
            print(f"legion: could not record the limit hit on {self.agent.id}", file=sys.stderr, flush=True)
        if self.on_hit is not None:
            self.on_hit(limit_reached_line(self.agent.id, hit.reset_at), hit.terminal)
