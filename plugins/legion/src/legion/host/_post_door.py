import asyncio
import json
import logging
import os
import re
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, ThreadPoolExecutor
from contextlib import (
    AbstractContextManager,
    ExitStack,
    contextmanager,
    suppress,
)
from functools import partial
from typing import Self

from fastapi import (
    FastAPI,
    HTTPException,
    Request,
    Response,
)
from starlette.responses import JSONResponse

from legion.core._launch_record import GuardianLaunch
from legion.core._place import find_place
from legion.host._post_file import PostFile
from legion.host._post_form import PostForm
from legion.host._post_submission import PostSubmission
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.post import (
    Envelope,
    Letter,
    Post,
    PostError,
    Reader,
    Upload,
)
from legion.services.sessions._launch_session import current_guardian_launch
from legion.services.sessions._reads import Reads
from legion.services.sessions._session import CALL_ID_PATTERN
from legion.services.sessions._session_removed import SessionRemovedError
from legion.services.stores import Stores


_LETTERS = "/post/letters"


class PostDoor:
    def __init__(self, stores: Stores, post: Post | None, workers: Executor) -> None:
        self.stores = stores
        self.post = post
        self.workers = workers
        self.caller = GuardianCaller(stores.sessions, os.environ)

    @classmethod
    @contextmanager
    def open(cls, stores: Stores, open_post: Callable[[], AbstractContextManager[Post]]) -> Iterator[Self]:
        with ExitStack() as resources:
            try:
                post = resources.enter_context(open_post())
            except PostError:
                post = None
                logging.getLogger("legion.host").info("Post storage is unavailable")
            workers = resources.enter_context(ThreadPoolExecutor(max_workers=4, thread_name_prefix="post"))
            yield cls(stores, post, workers)

    @property
    def available(self) -> bool:
        return self.post is not None and self.post.available

    def mount(self, app: FastAPI) -> None:
        app.add_exception_handler(PostError, self.refused)
        app.add_api_route(_LETTERS, self.submit, methods=["POST"])
        app.add_api_route(_LETTERS, self.waiting, methods=["GET"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}", self.fetch, methods=["GET"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/files/{{part_id}}", self.download, methods=["GET"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/take", self.take, methods=["POST"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/put-back", self.put_back, methods=["POST"], status_code=204)
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/done", self.finish, methods=["POST"])

    @staticmethod
    async def refused(_request: Request, error: Exception) -> JSONResponse:
        assert isinstance(error, PostError)
        status = {"invalid": 400, "missing": 404, "conflict": 409, "full": 507, "unavailable": 503}[error.code]
        return JSONResponse({"detail": str(error)}, status_code=status)

    async def work[T](self, operation: Callable[[], T]) -> T:
        future = asyncio.get_running_loop().run_in_executor(self.workers, operation)
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            # A form may close its stage as soon as this call returns.
            with suppress(Exception):
                await asyncio.shield(future)
            raise

    def verify(self, request: Request) -> GuardianLaunch:
        values = request.headers.getlist("Legion-Call-Id")
        if len(values) != 1 or not CALL_ID_PATTERN.fullmatch(values[0]):
            raise HTTPException(403, "Post needs a verified Guardian session")
        try:
            launch = self.caller.find(values[0], local_call=True)
            if launch is not None and self.registered(launch):
                return launch
        except SessionRemovedError as error:
            raise HTTPException(403, str(error)) from None
        except (OSError, ValueError, RecursionError):
            pass
        raise HTTPException(403, "Post needs a verified Guardian session")

    def registered(self, launch: GuardianLaunch) -> bool:
        if launch.pairing is not None or not launch.session_id or not launch.conversation_id:
            return False
        session = self.stores.sessions.read(launch.session_id)
        return (
            session.guardian == launch.guardian
            and any(item.id == launch.conversation_id and item.tool == launch.tool and item.account == launch.account for item in session.conversations)
            and self.stores.guardians.guardian_profile(launch.guardian).is_file()
        )

    def recheck(self, launch: GuardianLaunch) -> None:
        try:
            current = current_guardian_launch(self.stores.sessions, launch)
            if current == launch and self.registered(launch):
                return
        except SessionRemovedError as error:
            raise HTTPException(403, str(error)) from None
        except (OSError, ValueError, RecursionError):
            pass
        raise HTTPException(403, "Post needs a verified Guardian session")

    def reader(self, launch: GuardianLaunch) -> Reader:
        try:
            places = Reads(self.stores.sessions, launch).places()
            repositories = frozenset(find_place(path, self.stores.home).main for path in places if path.is_dir())
        except (OSError, ValueError, RecursionError):
            raise PostError("Post could not read the session's repositories", code="unavailable") from None
        return Reader(launch.guardian, launch.session_id, launch.conversation_id, repositories)

    def require_post(self) -> Post:
        if self.post is None or not self.post.available:
            raise PostError("Post storage is unavailable", code="unavailable")
        return self.post

    async def submit(self, request: Request) -> dict[str, str]:
        launch = await self.work(partial(self.verify, request))
        post = self.require_post()

        def begin(submission: PostSubmission) -> AbstractContextManager[Upload]:
            destination = submission.destination.known(self.stores.guardians)
            return post.upload(self.reader(launch), destination, submission.message_id, submission.manifest, reply_to=submission.reply_to)

        form = PostForm(request, begin)
        return {"letter_id": await form.parse(self.work, partial(self.recheck, launch))}

    def read_as(self, request: Request) -> Reader:
        return self.reader(self.verify(request))

    async def waiting(self, request: Request) -> list[Envelope]:
        def read() -> list[Envelope]:
            reader = self.read_as(request)
            after, limit = request.query_params.get("after", "0"), request.query_params.get("limit", "100")
            if not re.fullmatch(r"[0-9]{1,19}", after) or not re.fullmatch(r"[0-9]{1,3}", limit):
                raise PostError("Post needs a valid cursor and a page size from 1 to 100")
            return self.require_post().waiting(reader, after=int(after), limit=int(limit))

        return await self.work(read)

    async def fetch(self, request: Request, letter_id: str) -> Letter:
        def read() -> Letter:
            reader = self.read_as(request)
            return self.require_post().fetch(reader, letter_id)

        return await self.work(read)

    async def download(self, request: Request, letter_id: str, part_id: str) -> PostFile:
        with ExitStack() as resources:

            def open_file() -> PostFile:
                reader = self.read_as(request)
                stream = self.require_post().attachment(reader, letter_id, part_id)
                resources.enter_context(stream)
                return PostFile(stream, request.headers.getlist("range"))

            response = await self.work(open_file)
            resources.pop_all()
            return response

    async def take(self, request: Request, letter_id: str) -> Letter:
        def claim() -> Letter:
            reader = self.read_as(request)
            return self.require_post().take(reader, letter_id)

        return await self.work(claim)

    async def put_back(self, request: Request, letter_id: str) -> Response:
        def release() -> None:
            reader = self.read_as(request)
            self.require_post().put_back(reader, letter_id)

        await self.work(release)
        return Response(status_code=204)

    async def finish(self, request: Request, letter_id: str) -> Envelope:
        reader = await self.work(partial(self.read_as, request))
        try:
            body = await request.body()
            data = json.loads(body) if body else {}
            if not isinstance(data, dict) or data.keys() - {"note"}:
                raise ValueError
            note = data.get("note")
            if note is not None:
                if not isinstance(note, str):
                    raise ValueError
                note.encode("utf-8")
        except (ValueError, RecursionError):
            raise PostError("Post needs a JSON note or an empty body") from None
        return await self.work(lambda: self.require_post().finish(reader, letter_id, note))
