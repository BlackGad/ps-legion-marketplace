from dataclasses import dataclass
from typing import Optional

from legion.core._service_contract import CHECK_REGISTER, CHECK_UNAVAILABLE, SKIP_LOGIN_START

from legion.services.installation._installed_host import NO_HOST, InstalledHost


@dataclass(frozen=True)
class CommandPlan:
    uv: str
    version: str
    installed: Optional[str]
    extras: list[str]
    service: Optional[InstalledHost]
    service_check: Optional[int]
    receipt: Optional[str]
    updating: bool
    update_shell: bool
    repair_path: bool

    @property
    def service_to_start(self) -> Optional[InstalledHost]:
        return self.service if self.service_check == CHECK_REGISTER else None

    @property
    def notice(self) -> Optional[str]:
        if self.service is not None and self.service_check == CHECK_UNAVAILABLE:
            return SKIP_LOGIN_START
        return None

    @property
    def replace(self) -> bool:
        return self.installed != self.version or self.service_check == NO_HOST
