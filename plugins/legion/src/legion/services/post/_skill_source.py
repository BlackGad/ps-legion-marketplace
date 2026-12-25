from dataclasses import dataclass


@dataclass(frozen=True)
class SkillSource:
    channel: str
    revision: str
    file_ids: tuple[str, ...] = ()
