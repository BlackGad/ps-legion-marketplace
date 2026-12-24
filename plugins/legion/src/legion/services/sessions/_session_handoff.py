from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from legion.core._text import text_tag

type HandoffState = Literal["ok", "missing", "empty", "damaged", "unreadable"]
HANDOFF_FILE = "handoff.md"
_RESTORE = "Restore a regular UTF-8 file beginning with `## Now`."


@dataclass(frozen=True)
class SessionHandoff:
    path: Path
    state: HandoffState
    text: str | None = None
    now: str = ""
    repair: str = ""

    @property
    def tags(self) -> dict[str, str]:
        if self.state == "missing":
            return {HANDOFF_FILE: "none"}
        return {HANDOFF_FILE: text_tag(self.text)} if self.text is not None else {}

    @property
    def message(self) -> str:
        if self.state == "damaged":
            return f"Session {self.path.parent.name} has a damaged handoff at {self.path}. {self.repair or _RESTORE}"
        if self.state == "unreadable":
            return f"Could not read the handoff at {self.path}. Retry the read. If it still fails, check access to the file."
        if self.state == "missing":
            return "No handoff saved for this session."
        if self.state == "empty":
            return "This session's handoff is empty."
        return self.now or "This session's Now section is empty."
