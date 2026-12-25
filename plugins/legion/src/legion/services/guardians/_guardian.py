from dataclasses import dataclass
from unicodedata import category

from legion.core._home import check_guardian_id

DUTY_LIMIT = 120
LAST_DUTY = "A Guardian needs at least one duty."


def validate_name(name: str) -> None:
    if not name.strip() or name.splitlines() != [name] or any(category(char) in {"Cc", "Cs"} for char in name):
        raise ValueError("Guardian name must be one non-empty line without control characters.")


def validate_duty(duty: str) -> None:
    if not duty.strip() or duty.splitlines() != [duty] or any(category(char) in {"Cc", "Cs"} for char in duty) or len(duty) > DUTY_LIMIT:
        raise ValueError(f"A duty must be one non-empty line of at most {DUTY_LIMIT} characters without control characters.")


@dataclass(frozen=True)
class Guardian:
    id: str
    name: str
    duties: list[str]

    def __post_init__(self) -> None:
        check_guardian_id(self.id)
        validate_name(self.name)
        if not self.duties:
            raise ValueError(LAST_DUTY)
        for duty in self.duties:
            validate_duty(duty)
