from pathlib import Path

from mcp.server.fastmcp import Context, FastMCP
from ps.di import DI
from pydantic import Field, PrivateAttr

from legion.core._home import same_path
from legion.core._launch_record import GuardianLaunch
from legion.services.stores import build_store_container


class ToolContext(Context):
    launch: GuardianLaunch | None = None
    lookup_error: str | None = None
    warnings: list[str] = Field(default_factory=list)
    _stores: DI | None = PrivateAttr(default=None)
    _store_home: Path | None = PrivateAttr(default=None)

    def __init__(self, server: FastMCP) -> None:
        super().__init__(request_context=server.get_context().request_context, fastmcp=server)

    def stores(self, home: Path) -> DI:
        if self._stores is None or self._store_home is None or not same_path(self._store_home, home):
            self._stores = build_store_container(home)
            self._store_home = home
        return self._stores

    @property
    def caller(self) -> GuardianLaunch | None:
        if self.lookup_error is not None:
            raise ValueError(self.lookup_error)
        return self.launch
