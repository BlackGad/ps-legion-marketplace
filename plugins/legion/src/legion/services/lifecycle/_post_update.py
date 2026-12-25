import re
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote

import click
import httpx

from legion.core import _http
from legion.core._home import same_path
from legion.services.lifecycle._errors import LifecycleError
from legion.services.lifecycle._targets import LEGION_PATH, MarketplaceOrigin
from legion.services.post._error import PostError
from legion.services.post._pack_files import POST_FOLDER
from legion.services.post._store_format import FORMAT_FILE, parse_format, read_plugin_format
from legion.services.post._store_summary import check_store_format, store_recovery


def _read_format(source: Path | MarketplaceOrigin) -> int | None:
    try:
        if isinstance(source, Path):
            return read_plugin_format(source)
        ref = source.ref or "HEAD"
        if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", source.source):
            raise ValueError
        url = f"https://raw.githubusercontent.com/{source.source}/{quote(ref, safe='')}/{LEGION_PATH.as_posix()}/{FORMAT_FILE}"
        return parse_format(_http.get_bytes(url, 30))
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 404:
            return None
        raise LifecycleError("Could not read how the update stores letters. Run legion update again.") from None
    except (OSError, ValueError, _http.HttpsError, httpx.HTTPError):
        raise LifecycleError("Could not read how the update stores letters. Run legion update again.") from None


def check_post_update(home: Path, sources: Iterable[Path | MarketplaceOrigin]) -> str | None:
    # An untouched home has no Post data to protect and needs no marketplace request.
    folder = home / POST_FOLDER
    try:
        folder.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise LifecycleError(str(store_recovery(folder))) from None
    checked: list[Path | MarketplaceOrigin] = []
    formats: set[int] = set()
    for source in sources:
        if any(same_path(source, prior) if isinstance(source, Path) and isinstance(prior, Path) else source == prior for prior in checked):
            continue
        if isinstance(source, MarketplaceOrigin):
            click.echo("Checking how the update stores letters...", err=True)
        if (version := _read_format(source)) is not None:
            formats.add(version)
        checked.append(source)
    if not formats:
        return None
    click.echo("Checking the letter store...", err=True)
    try:
        return check_store_format(home, formats)
    except PostError as error:
        raise LifecycleError(str(error)) from None
