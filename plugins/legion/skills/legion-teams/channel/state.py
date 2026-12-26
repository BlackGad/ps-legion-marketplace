from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import BaseModel


class State(BaseModel):
    team: str
    topics: dict[str, str] = {}
    roots: dict[str, str] = {}


class Storage:
    def __init__(self, folder: Path, team: str) -> None:
        self.path = folder / "state.json"
        self.state = State.model_validate_json(self.path.read_bytes()) if self.path.exists() else State(team=team)
        if self.state.team != team:
            self.state = State(team=team)

    def remember(self, channel: str, message: str, root: str) -> None:
        roots = self.state.roots
        roots[f"{channel}/{message}"] = root
        while len(roots) > 4096:
            del roots[next(iter(roots))]
        self.save()

    def save(self) -> None:
        with NamedTemporaryFile(dir=self.path.parent, delete=False) as file:
            path = Path(file.name)
            try:
                file.write(self.state.model_dump_json().encode())
                file.close()
                path.replace(self.path)
            finally:
                path.unlink(missing_ok=True)
