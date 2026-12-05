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

from legion.core._run import RunResult
from legion.services.accounts._account_command import AccountCommand
from legion.services.limits._models import LimitRow
from legion.services.limits.limit_probes._ping import (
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


class ClaudeStream:
    def __init__(self) -> None:
        self.result: str | None = None
        self.session_id: str | None = None
        self.reading: tuple[list[LimitRow], float] | None = None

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
                self.reading = _info_rows(info), time.time()
            elif message.type in ("system", "result"):
                self.session_id = message.session_id or self.session_id
                if message.type == "result":
                    self.result = message.result or "\n".join(message.errors or [])


def read(command: AccountCommand, _folder: Path, timeout: float) -> list[LimitRow]:
    return rows(ping(command, ARGUMENTS, timeout))


def rows(result: RunResult) -> list[LimitRow]:
    stream = ClaudeStream()
    stream.read(result.output.encode("utf-8").splitlines())
    if stream.reading is not None:
        return stream.reading[0]
    if result.exit_code == 0:
        return [LimitRow(status="no limit readout")]
    return [LimitRow(status=ping_failure(result, "usage limit|rate limit"))]


def _info_rows(info: RateLimitInfo) -> list[LimitRow]:
    if info.unified_windows:
        return [_window_row(name, window) for name, window in info.unified_windows.items()]
    return [_window_row(info.rate_limit_type or "-", info)]


def _window_row(name: str, window: UnifiedWindow) -> LimitRow:
    used = format_used_percent(window.utilization * 100) if window.utilization is not None else "unknown"
    resets = format_reset_time(window.resets_at) if window.resets_at else "unknown"
    return LimitRow(window=name, used=used, resets=resets, status=window.status or "unknown")
