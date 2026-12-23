from dataclasses import dataclass


@dataclass(frozen=True)
class LiveGuardian:
    guardian: str
    repository: str
    launch_id: str
    session_id: str
    channels: frozenset[str]
    started: int
