from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


@dataclass(frozen=True)
class Session:
    id: str
    guardian: str
    tool: str
    account: str
    folder: Path
    created: datetime
    last_used: datetime
