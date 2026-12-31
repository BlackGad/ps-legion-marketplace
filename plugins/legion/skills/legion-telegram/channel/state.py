from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import BaseModel, Field


class State(BaseModel):
    chat: int
    offset: int = 0
    enabled: bool = False
    threads: dict[str, int] = Field(default_factory=dict)


class Storage:
    def __init__(self, folder: Path, chat: int) -> None:
        self.path = folder / "state.json"
        self.state = State.model_validate_json(self.path.read_bytes()) if self.path.exists() else State(chat=chat)
        if self.state.chat != chat:
            self.state = State(chat=chat)

    def save(self) -> None:
        # No await between applying a change and replacing the shared snapshot.
        with NamedTemporaryFile(dir=self.path.parent, delete=False) as file:
            path = Path(file.name)
            try:
                file.write(self.state.model_dump_json().encode())
                file.close()
                path.replace(self.path)
            finally:
                path.unlink(missing_ok=True)
