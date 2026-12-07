# Recognize a limit hit in the stream a member prints and report it to the run the moment it is seen.

import re
from collections.abc import Callable, Iterable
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

from typing import IO, Optional

from pydantic import (
    BaseModel,
    Field,
    FiniteFloat,
    ValidationError,
)

from legion.core._settings_models import Agent
from legion.services.limits._models import limit_reached_line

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


class UnifiedWindow(BaseModel):
    resets_at: Optional[FiniteFloat] = Field(default=None, alias="resetsAt")
    status: Optional[str] = None


class RateLimitInfo(UnifiedWindow):
    unified_windows: Optional[dict[str, UnifiedWindow]] = Field(default=None, alias="unifiedWindows")


class StreamMessage(BaseModel):
    type: str
    rate_limit_info: RateLimitInfo | None = None
    session_id: str | None = None
    result: str | None = None
    is_error: bool = False
    errors: list[str] | None = None


class ClaudeStream:
    def __init__(self, on_hit: Callable[[Hit], None] | None = None) -> None:
        self.on_hit = on_hit
        self.result: str | None = None
        self.session_id: str | None = None

    def read(self, stream: Iterable[bytes], sink: IO[bytes] | None = None) -> None:
        for line in stream:
            try:
                message = StreamMessage.model_validate_json(line)
            except ValidationError:
                if sink is not None and not line.lstrip().startswith(b"{"):
                    sink.write(line)
                    sink.flush()
                continue
            if message.type == "rate_limit_event" and (info := message.rate_limit_info):
                if self.on_hit is not None and (hit := _rejected_window(info)):
                    self.on_hit(hit)
            elif message.type in ("system", "result"):
                self.session_id = message.session_id or self.session_id
                if message.type == "result":
                    self.result = message.result or "\n".join(message.errors or [])
                    if self.on_hit is not None and message.is_error and (hit := claude_result_hit(self.result)):
                        self.on_hit(hit)


# A rejected window is a hit that does not end the work by itself.
def _rejected_window(info: RateLimitInfo) -> Hit | None:
    rejected = [window for window in (*(info.unified_windows or {}).values(), info) if window.status == "rejected"]
    if not rejected:
        return None
    resets = [reset for window in rejected if window.resets_at and (reset := epoch_reset(window.resets_at))]
    return Hit(max(resets, default=None), terminal=False)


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
    def __init__(self, agent: Agent, on_hit: Callable[[str, bool], None] | None, *, zone: tzinfo | None = None) -> None:
        self.agent, self.on_hit, self.zone = agent, on_hit, zone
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

    # The hit stays a run event; the reset is a suggested time to check again, and a later dispatch checks live.
    def seen(self, hit: Hit) -> None:
        if self.on_hit is not None:
            self.on_hit(limit_reached_line(self.agent.id, hit.reset_at), hit.terminal)
