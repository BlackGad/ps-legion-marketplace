from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field

from legion.core._launch_record import GuardianLaunch


class ToolContext(Context):
    launch: GuardianLaunch | None = None
    lookup_error: str | None = None
    warnings: list[str] = Field(default_factory=list)

    def __init__(self, server: FastMCP) -> None:
        super().__init__(request_context=server.get_context().request_context, fastmcp=server)

    @property
    def caller(self) -> GuardianLaunch | None:
        if self.lookup_error is not None:
            raise ValueError(self.lookup_error)
        return self.launch
