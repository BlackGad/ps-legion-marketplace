from dataclasses import dataclass

import psutil


@dataclass(frozen=True)
class LiveLaunch:
    process: psutil.Process
    tool: str
    guardian: str
    repository: str
    launch_id: str
    session_id: str
    channels: frozenset[str]
    started: int

    @property
    def session_label(self) -> str:
        return f"session {self.session_id}" if self.session_id else f"pairing launch {self.launch_id}"
