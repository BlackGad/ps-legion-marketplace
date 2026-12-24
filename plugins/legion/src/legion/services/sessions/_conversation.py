from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Conversation:
    id: str
    account: str
    tool: str
    folder: Path
    created: datetime
    last_activity: datetime
    thread: str = ""
    open_launch_id: str = ""
