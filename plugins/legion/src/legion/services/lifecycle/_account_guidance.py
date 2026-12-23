from dataclasses import dataclass


@dataclass(frozen=True)
class AccountGuidance:
    heading: str
    intro: str
    tools: list[list[str]]
    instructions: list[str]
