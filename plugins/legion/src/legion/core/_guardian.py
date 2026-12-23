from dataclasses import dataclass

from legion.core._home import check_guardian_id


def validate_name(name: str) -> None:
    if not name.strip() or name.splitlines() != [name] or "\0" in name:
        raise ValueError("Guardian name must be one non-empty line.")


def validate_duty(duty: str) -> None:
    if not duty.strip() or duty.splitlines() != [duty] or "\0" in duty or len(duty) > 120:
        raise ValueError("A duty must be one non-empty line of at most 120 characters.")


@dataclass(frozen=True)
class Guardian:
    id: str
    name: str
    duties: list[str]

    def __post_init__(self) -> None:
        check_guardian_id(self.id)
        validate_name(self.name)
        if not self.duties:
            raise ValueError("A Guardian needs at least one duty.")
        for duty in self.duties:
            validate_duty(duty)
