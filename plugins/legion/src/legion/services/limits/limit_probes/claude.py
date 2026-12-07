# Claude Code reports quota hits in rate_limit_event and result messages.
from collections.abc import Callable, Iterable
from typing import IO, Optional

from pydantic import (
    BaseModel,
    Field,
    FiniteFloat,
    ValidationError,
)

from legion.services.limits._hit import Hit, claude_result_hit, epoch_reset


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
