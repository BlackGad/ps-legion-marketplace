import os
from collections.abc import Callable
from functools import cached_property
from pathlib import Path

from mcp.server.fastmcp import Context, FastMCP
from pydantic import Field, PrivateAttr

from legion.core._home import resolve_directory
from legion.core._launch_record import LAUNCH_ID, GuardianLaunch
from legion.services.stores import Stores


def chat_folder(launch: GuardianLaunch | None) -> Path:
    return launch.repo if launch and launch.open_chat else Path.cwd()


def page_launch(launch: GuardianLaunch | None) -> str | None:
    return launch.launch_id if launch else os.environ.get(LAUNCH_ID)


class ToolContext(Context):
    launch: GuardianLaunch | None = None
    lookup_error: str | None = None
    warnings: list[str] = Field(default_factory=list)
    _selected_home: Callable[[], Path] = PrivateAttr()

    def __init__(self, server: FastMCP, selected_home: Callable[[], Path]) -> None:
        super().__init__(request_context=server.get_context().request_context, fastmcp=server)
        self._selected_home = selected_home

    @cached_property
    def stores(self) -> Stores:
        return Stores(resolve_directory(self._selected_home()))

    @property
    def caller(self) -> GuardianLaunch | None:
        if self.lookup_error is not None:
            raise ValueError(self.lookup_error)
        return self.launch
