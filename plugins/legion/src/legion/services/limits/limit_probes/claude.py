# Claude Code prints a rate_limit_event in its stream; each unified window has a utilization (0 to 1) and a reset time.

import time
from collections.abc import Iterable
from pathlib import Path
from typing import IO, Optional

from pydantic import (
    BaseModel,
    Field,
    FiniteFloat,
    ValidationError,
)

from legion.services.accounts._account_command import AccountCommand
from legion.services.limits.limit_probes._ping import (
    LimitRow,
    Ping,
    format_reset_time,
    format_used_percent,
    ping,
    ping_failure,
)

ARGUMENTS = ["-p", "--output-format", "stream-json", "--verbose", "ping"]


class UnifiedWindow(BaseModel):
    utilization: Optional[FiniteFloat] = None
    resets_at: Optional[FiniteFloat] = Field(default=None, alias="resetsAt")
    status: Optional[str] = None


class RateLimitInfo(UnifiedWindow):
    rate_limit_type: Optional[str] = Field(default=None, alias="rateLimitType")
    unified_windows: Optional[dict[str, UnifiedWindow]] = Field(default=None, alias="unifiedWindows")


class StreamMessage(BaseModel):
    type: str
    rate_limit_info: RateLimitInfo | None = None
    session_id: str | None = None
    result: str | None = None
    errors: list[str] | None = None


class MemberStream:
    def __init__(self) -> None:
        self.result: str | None = None
        self.session_id: str | None = None
        self.reading: tuple[list[LimitRow], float] | None = None

    def read(self, stream: IO[bytes], sink: IO[bytes]) -> None:
        for line in stream:
            try:
                message = StreamMessage.model_validate_json(line)
            except ValidationError:
                if not line.lstrip().startswith(b"{"):
                    sink.write(line)
                    sink.flush()
                continue
            if message.type == "rate_limit_event" and (info := message.rate_limit_info):
                self.reading = _info_rows(info), time.time()
            elif message.type in ("system", "result"):
                self.session_id = message.session_id or self.session_id
                if message.type == "result":
                    self.result = message.result or "\n".join(message.errors or [])


def read(command: AccountCommand, _folder: Path, timeout: float) -> list[LimitRow]:
    return rows(ping(command, ARGUMENTS, timeout))


def rows(result: Ping) -> list[LimitRow]:
    if info := _last_rate_limit_info(result.output.splitlines()):
        return _info_rows(info)
    if result.exit_code == 0:
        return [LimitRow(status="no limit readout")]
    return [LimitRow(status=ping_failure(result, "usage limit|rate limit"))]


# A line that is not an event of the expected shape is skipped.
def _last_rate_limit_info(lines: Iterable[str]) -> Optional[RateLimitInfo]:
    info = None
    for line in lines:
        try:
            event = StreamMessage.model_validate_json(line)
        except ValidationError:
            continue
        if event.type == "rate_limit_event" and event.rate_limit_info:
            info = event.rate_limit_info
    return info


def _info_rows(info: RateLimitInfo) -> list[LimitRow]:
    if info.unified_windows:
        return [_window_row(name, window) for name, window in info.unified_windows.items()]
    return [_window_row(info.rate_limit_type or "-", info)]


def _window_row(name: str, window: UnifiedWindow) -> LimitRow:
    used = format_used_percent(window.utilization * 100) if window.utilization is not None else "unknown"
    resets = format_reset_time(window.resets_at) if window.resets_at else "unknown"
    return LimitRow(window=name, used=used, resets=resets, status=window.status or "unknown")
