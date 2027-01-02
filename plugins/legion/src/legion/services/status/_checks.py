from collections.abc import Callable

from pydantic import ValidationError

from legion.services.status._models import Fix, Issue, IssueCode


class Checks:
    def __init__(self, command: str = "legion") -> None:
        self.command = command
        self.issues: list[Issue] = []

    def read[T](self, item: str, read: Callable[[], T]) -> T | None:
        try:
            return read()
        except Exception as error:
            # Validation and decoding errors may include the input. Keep that data private.
            if isinstance(error, (ValidationError, UnicodeError)):
                detail = type(error).__name__
            elif isinstance(error, OSError) and error.strerror:
                detail = error.strerror
            else:
                detail = " ".join(str(error).split()) or type(error).__name__
            self.failed(item, detail)
            return None

    def failed(self, item: str, detail: str) -> None:
        self.issues.append(Issue(code=IssueCode.CHECK_FAILED, item=item, message=f"{item} check failed: {detail}"))

    def manual(self, code: IssueCode, item: str, problem: str, instruction: str = "") -> None:
        message = f"{problem.rstrip('.')}."
        if instruction:
            separator = "\n" if "\n" in instruction else " "
            message += separator + instruction.rstrip(".") + "."
        self.issues.append(Issue(code=code, item=item, message=message, fix=Fix(command=None, needs_person=True)))

    def repair(self, code: IssueCode, item: str, message: str, words: str, *, needs_person: bool = False) -> None:
        self.issues.append(Issue(code=code, item=item, message=message, fix=Fix(command=f"{self.command} {words}", needs_person=needs_person)))
