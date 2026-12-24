from pathlib import Path

import anyio

from legion.core._launch_record import GuardianLaunch
from legion.host._post_client import PostClient, post_http, service_published


MAIL_SECONDS = 0.025


async def context_mail(home: Path, launch: GuardianLaunch, repository: Path | None) -> str:
    if not service_published(home):
        return "Post service is stopped."
    result = "Post did not answer in time. Use inbox to check letters."

    def read() -> str:
        with post_http(MAIL_SECONDS) as http:
            return PostClient(http, home, launch).summary(repository)

    with anyio.move_on_after(MAIL_SECONDS):
        try:
            result = await anyio.to_thread.run_sync(read, abandon_on_cancel=True)
        except (OSError, ValueError):
            result = "Post is unavailable. Use inbox to check letters."
    return result
