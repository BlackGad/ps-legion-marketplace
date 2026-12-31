import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from os import fstat
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes, retry_busy
from legion.core._launch_record import LAUNCH_ID_PATTERN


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

    @staticmethod
    def read(path: Path) -> "Conversation":
        conversation_id = path.stem
        with retry_busy(lambda: path.open("rb")) as record:
            used_at = datetime.fromtimestamp(fstat(record.fileno()).st_mtime, UTC)
            data = json.load(record)
        match data:
            case {
                "id": str(identifier),
                "account": str(account),
                "tool": str(tool),
                "folder": str(folder),
                "created": str(created),
                "thread": str(thread),
                "open_launch_id": str(open_launch_id),
            } if identifier == conversation_id:
                pass
            case _:
                raise ValueError("invalid conversation record")
        created_at = datetime.fromisoformat(created)
        if not tool or not Path(folder).is_absolute() or created_at.tzinfo is None:
            raise ValueError("invalid conversation record")
        if (open_launch_id and not LAUNCH_ID_PATTERN.fullmatch(open_launch_id)) or not (account or open_launch_id):
            raise ValueError("invalid conversation record")
        return Conversation(conversation_id, account, tool, Path(folder), created_at, used_at, thread, open_launch_id)

    def write(self, path: Path, *, verify: Callable[[], bool]) -> None:
        data = asdict(self) | {"folder": str(self.folder), "created": self.created.isoformat()}
        del data["last_activity"]
        retry_busy(lambda: atomic_write_bytes(path, (json.dumps(data, indent=2) + "\n").encode(), keep_mode=False, verify=verify))
