from dataclasses import dataclass

from legion.services.installation._service import InstallationService


@dataclass(frozen=True)
class CommandPlan:
    uv: str
    version: str
    installed: str | None
    extras: list[str]
    service: InstallationService | None
    start_service: bool
    notice: str | None
    receipt: str | None
    updating: bool
    update_shell: bool
    repair_path: bool

    @property
    def replace(self) -> bool:
        return self.installed != self.version
