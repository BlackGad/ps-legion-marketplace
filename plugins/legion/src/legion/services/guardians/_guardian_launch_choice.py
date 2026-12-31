import os

from legion.core._validate import finding, problem_line
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._guardian_store import GUARDIAN_RECORD_FIX, GuardianStore
from legion.services.guardians._overseer_error import OverseerError


class GuardianLaunchChoice:
    def __init__(self, guardians: GuardianStore) -> None:
        self.guardians = guardians

    def choose(self, choice: GuardianChoice) -> None:
        self.check_choice(choice.id, choice.profile)
        if choice.identity is None:
            self.require_identity(choice.id)

    def check_choice(self, guardian: str, profile: str | None) -> None:
        path = self.guardians.guardian_profile(guardian)
        if profile is not None and os.path.lexists(path.parent):
            raise OverseerError(f"{guardian} already exists; run legion again")
        if profile is None and not path.is_file():
            raise OverseerError(f"Guardian {guardian} does not exist")

    def read_identity(self, guardian: str, *, profile: str | None = None) -> Guardian | None:
        self.check_choice(guardian, profile)
        try:
            return self.guardians.read_guardian(guardian)
        except ValueError as error:
            raise OverseerError(problem_line(finding(str(error), GUARDIAN_RECORD_FIX))) from None

    def require_identity(self, guardian: str) -> None:
        if self.read_identity(guardian) is None:
            raise self.missing_identity(guardian)

    @staticmethod
    def missing_identity(guardian: str) -> OverseerError:
        return OverseerError(f"Guardian {guardian} needs a name and duty. Run legion --guardian {guardian} in a terminal.")
