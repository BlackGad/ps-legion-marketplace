from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

from legion.core._home import resolve_directory, same_path


def package_caches(home: Path, environment: Mapping[str, str], *, protected: list[Path]) -> dict[str, str | None]:
    local = Path(environment.get("LOCALAPPDATA") or home / "AppData" / "Local")
    nuget = local / "NuGet"
    defaults = {
        "NUGET_PACKAGES": home / ".nuget" / "packages",
        "NUGET_HTTP_CACHE_PATH": nuget / "v3-cache",
        "NUGET_PLUGINS_CACHE_PATH": nuget / "plugins-cache",
        "npm_config_cache": local / "npm-cache",
        "UV_CACHE_DIR": local / "uv" / "cache",
    }
    values: dict[str, str | None] = dict.fromkeys(defaults)
    try:
        boundaries = [resolve_directory(path) for path in [home, *protected]]
    except (OSError, RuntimeError):
        return values
    for name, default in defaults.items():
        path = Path(environment.get(name) or default)
        if not path.is_absolute() or path == Path(path.anchor):
            continue
        with suppress(OSError, RuntimeError):
            path = resolve_directory(path)
            if path == Path(path.anchor) or any(same_path(path, parent) for boundary in boundaries for parent in [boundary, *boundary.parents]):
                continue
            if path.is_dir():
                values[name] = str(path)
    return values


def writable_places(run: Path, caches: Mapping[str, str | None]) -> list[str]:
    roots = [str(run / "repo"), str(run / "out"), str(run / "tmp")]
    roots.extend(value for value in caches.values() if value is not None)
    return list(dict.fromkeys(roots))
