from pathlib import Path

import anyio

from legion.core._launch_record import GuardianLaunch
from legion.host._post_client import PostClient, post_http
from legion.host._post_refusal import PostRefusalError
from legion.host._service_folder import ServiceFolder


MAIL_SECONDS = 1.0  # Longer than the service takes for its optional lines, so a slow one keeps the letters.


async def context_mail(home: Path, launch: GuardianLaunch, repository: Path | None) -> str:
    result = "Post did not answer in time. Use inbox to check letters."

    def read() -> str:
        service = ServiceFolder(home)
        service.check()
        if not service.held():
            return "Post service is stopped."
        with post_http(2 * MAIL_SECONDS) as http:
            return PostClient(http, home, launch).summary(repository)

    with anyio.move_on_after(MAIL_SECONDS):
        try:
            result = await anyio.to_thread.run_sync(read, abandon_on_cancel=True)
        except PostRefusalError as error:
            result = str(error)
        except (OSError, ValueError):
            result = "Post is unavailable. Use inbox to check letters."
    return result
