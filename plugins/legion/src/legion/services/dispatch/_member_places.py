import sys
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

from legion.core._home import resolve_directory


def limited_environment(run: Path, home: Path, environment: Mapping[str, str]) -> dict[str, str | None]:
    if sys.platform == "win32":
        local = Path(environment.get("LOCALAPPDATA") or home / "AppData" / "Local")
        npm = local / "npm-cache"
        uv = local / "uv" / "cache"
        nuget = local / "NuGet"
    else:
        cache = Path(environment.get("XDG_CACHE_HOME") or home / ".cache")
        npm = home / ".npm"
        uv = cache / "uv"
        nuget = home / ".local" / "share" / "NuGet"
    defaults = {
        "NUGET_PACKAGES": home / ".nuget" / "packages",
        "NUGET_HTTP_CACHE_PATH": nuget / "v3-cache",
        "NUGET_PLUGINS_CACHE_PATH": nuget / "plugins-cache",
        "npm_config_cache": npm,
        "UV_CACHE_DIR": uv,
    }
    values: dict[str, str | None] = {"TEMP": str(run / "tmp"), "TMP": str(run / "tmp"), "DOTNET_CLI_TELEMETRY_OPTOUT": "1"}
    for name, default in defaults.items():
        path = Path(environment.get(name) or default)
        values[name] = None
        with suppress(OSError, RuntimeError):
            if path.is_dir():
                values[name] = str(resolve_directory(path))
    return values


def writable_places(run: Path, environment: Mapping[str, str | None]) -> list[str]:
    roots = [str(run / "repo"), str(run / "out")]
    roots.extend(value for key, value in environment.items() if value is not None and key not in {"TMP", "DOTNET_CLI_TELEMETRY_OPTOUT"})
    return list(dict.fromkeys(roots))
