import re
import sqlite3
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote

import click
import httpx

from legion.core import _http
from legion.core._home import same_path
from legion.reports._inbox_view import safe_text
from legion.services.lifecycle._errors import LifecycleError
from legion.services.lifecycle._targets import LEGION_PATH, MarketplaceOrigin
from legion.services.post._pack_files import POST_FOLDER
from legion.services.post._store_format import FORMAT_FILE, parse_format
from legion.services.post._store_summary import read_store_summary

FORMAT_CHANGE = "This update stores letters in a new way."
UNREADABLE_STORE = "Legion could not read its letter store. Check Inbox in legion before trying the update again."


def _read_format(source: Path | MarketplaceOrigin) -> int | None:
    try:
        if isinstance(source, Path):
            data = (source / FORMAT_FILE).read_bytes()
        else:
            ref = source.ref or "HEAD"
            if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", source.source):
                raise ValueError
            url = f"https://raw.githubusercontent.com/{source.source}/{quote(ref, safe='')}/{LEGION_PATH.as_posix()}/{FORMAT_FILE}"
            data = _http.get_bytes(url, 30)
        return parse_format(data)
    except FileNotFoundError:
        return None
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 404:
            return None
        raise LifecycleError("Could not read how the update stores letters. Run legion update again.") from None
    except (OSError, ValueError, _http.HttpsError, httpx.HTTPError):
        raise LifecycleError("Could not read how the update stores letters. Run legion update again.") from None


def check_post_update(home: Path, sources: Iterable[Path | MarketplaceOrigin]) -> str | None:
    # An untouched home has no Post data to protect and needs no marketplace request.
    try:
        (home / POST_FOLDER).lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise LifecycleError(UNREADABLE_STORE) from None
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
        summary = read_store_summary(home, formats)
    except (OSError, ValueError, sqlite3.Error):
        raise LifecycleError(UNREADABLE_STORE) from None
    if summary is None:
        return None
    if summary.has_pending:
        count = sum(summary.letters.values())
        letters = f"{count} open {'letter' if count == 1 else 'letters'}"
        if count:
            names = ", ".join(f"{number} for {safe_text(name)}" for name, number in sorted(summary.letters.items()))
            letters += f" ({names})"
        outgoing = "1 message still waits" if summary.outgoing == 1 else f"{summary.outgoing} messages still wait"
        verb = "is" if count == 1 else "are"
        raise LifecycleError(f"{FORMAT_CHANGE} There {verb} {letters}. {outgoing}. Finish or delete them in legion > Inbox, then run the update again.")
    notice = f"{FORMAT_CHANGE} When Post starts, it will remove finished letters and receipts."
    if summary.channels:
        notice += f" Connect these again after updating ({safe_text(', '.join(summary.channels))})."
    return notice
