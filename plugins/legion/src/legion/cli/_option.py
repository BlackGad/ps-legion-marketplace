from typing import Protocol


# One choice about Legion on the Options page.
class Option(Protocol):
    id: str
    label: str
    hint: str

    # The present value in plain words.
    def value(self) -> str: ...

    # Ask the owner for a new value and return what to tell them, or nothing.
    def change(self) -> str: ...
