from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import BaseModel


class State(BaseModel):
    team: str
    topics: dict[str, str] = {}
    roots: dict[str, str] = {}
    last: dict[str, str] = {}
    brought: dict[str, bool] = {}
    # Time, content digest, source (history, live or both), forwarded.
    edits: dict[str, tuple[float, str, bool | None, bool]] = {}
    since: dict[str, float] = {}
    started: dict[str, float] = {}

    def start(self, channel: str, now: float) -> None:
        # HTTP dates omit fractions. Exclude the whole second that could contain an earlier post.
        self.started[channel] = now + 1
        self.since[channel] = now

    def remember(self, channel: str, message: str, root: str) -> None:
        self.roots[f"{channel}/{message}"] = root
        if len(self.roots) > 4096:
            del self.roots[next(iter(self.roots))]


class Storage:
    def __init__(self, folder: Path, team: str) -> None:
        self.path = folder / "state.json"
        self.state = State.model_validate_json(self.path.read_bytes()) if self.path.exists() else State(team=team)
        if self.state.team != team:
            self.state = State(team=team)

    def remember(self, channel: str, message: str, root: str) -> None:
        self.state.remember(channel, message, root)
        last = self.state.last
        key = f"{channel}/{root}"
        last.pop(key, None)
        last[key] = message
        if len(last) > 4096:
            del last[next(iter(last))]
        self.save()

    def brought(self, *keys: str) -> None:
        for key in keys:
            self.state.brought[key] = True
            if len(self.state.brought) > 4096:
                del self.state.brought[next(iter(self.state.brought))]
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
