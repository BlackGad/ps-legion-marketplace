# What a lifecycle job reports to the owner as a failure.

from legion.core import _run, _settings_io
from legion.core._plugin import PackagedToolsError
from legion.services.accounts import _accounts, _launchers
from legion.services.dispatch._security import SecurityError
from legion.services.installation import _knowledge_hub, _tool_install, _uv_tool
from legion.services.lifecycle import _plugins
from legion.services.lifecycle._catalog import CatalogError
from legion.services.repository._footprints import FootprintError


class LifecycleError(ValueError):
    pass


ERRORS = (
    _run.CommandTimeoutError,
    LifecycleError,
    CatalogError,
    _plugins.PluginError,
    _settings_io.SettingsError,
    _accounts.AccountError,
    _launchers.LauncherError,
    _tool_install.ToolInstallError,
    _uv_tool.UvToolError,
    _knowledge_hub.KnowledgeError,
    FootprintError,
    OSError,
)
INSTALL_ERRORS = (*ERRORS, PackagedToolsError, SecurityError)
