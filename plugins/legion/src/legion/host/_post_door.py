import asyncio
import hashlib
import logging
import os
import re
from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import Executor, ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, contextmanager
from functools import partial
from pathlib import Path
from typing import Self
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from pydantic import ValidationError
from starlette.datastructures import FormData, UploadFile
from starlette.responses import JSONResponse, StreamingResponse

from legion.core._launch_record import LAUNCH_ID_PATTERN, GuardianLaunch
from legion.host._post_form import PostForm
from legion.host._post_submission import PostSubmission
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post import (
    Envelope,
    Letter,
    Mailbox,
    PartStream,
    Post,
    PostError,
)
from legion.services.sessions._launch_session import current_guardian_launch
from legion.services.sessions._session_removed import SessionRemovedError
from legion.services.sessions._session_store import SessionStore

_LETTERS = "/post/letters"
_CHUNK_BYTES = 64 * 1024


class PostDoor:
    def __init__(self, home: Path, post: Post | None, workers: Executor, *, guardian_store: GuardianStore, session_store: SessionStore) -> None:
        self.guardian_store = guardian_store
        self.session_store = session_store
        self.home = home
        self.post = post
        self.workers = workers
        self.uploads = asyncio.Semaphore(2)

    @classmethod
    @contextmanager
    def open(cls, home: Path, open_post: Callable[[], AbstractContextManager[Post]], *, guardian_store: GuardianStore, session_store: SessionStore) -> Iterator[Self]:
        with ExitStack() as resources:
            try:
                post = resources.enter_context(open_post())
            except PostError:
                post = None
                logging.getLogger("legion.host").info("Post storage is unavailable")
            workers = resources.enter_context(ThreadPoolExecutor(max_workers=4, thread_name_prefix="post"))
            yield cls(home, post, workers, guardian_store=guardian_store, session_store=session_store)

    @property
    def available(self) -> bool:
        return self.post is not None and self.post.available

    def mount(self, app: FastAPI) -> None:
        app.add_exception_handler(PostError, self._refused)
        app.add_api_route(_LETTERS, self.submit, methods=["POST"])
        app.add_api_route(_LETTERS, self.pending, methods=["GET"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}", self.fetch, methods=["GET"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/delivered", self.delivered, methods=["POST"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/handled", self.handled, methods=["POST"])

    @staticmethod
    async def _refused(_request: Request, error: Exception) -> JSONResponse:
        assert isinstance(error, PostError)
        status = {"invalid": 400, "missing": 404, "conflict": 409, "oversized": 413, "unavailable": 503}[error.code]
        return JSONResponse({"detail": str(error)}, status_code=status)

    @staticmethod
    def _identifier(request: Request) -> str:
        values = request.headers.getlist("Legion-Launch-Id")
        if len(values) != 1 or not LAUNCH_ID_PATTERN.fullmatch(values[0]):
            raise HTTPException(403, "Post needs a verified Guardian launch")
        return values[0]

    def _verify(self, identifier: str) -> GuardianLaunch:
        try:
            launch = GuardianCaller(self.home, os.environ, session_store=self.session_store).find(launch_id=identifier)
        except SessionRemovedError as error:
            raise HTTPException(403, str(error)) from None
        except (OSError, ValueError, RecursionError):
            raise HTTPException(403, "Post needs a verified Guardian launch") from None
        if launch is None or launch.pairing is not None:
            raise HTTPException(403, "Post needs a verified Guardian launch")
        return launch

    def _require_post(self) -> Post:
        if not self.available:
            raise PostError("Post storage is unavailable", code="unavailable")
        assert self.post is not None
        return self.post

    @staticmethod
    def _mailbox(launch: GuardianLaunch) -> Mailbox:
        return Mailbox(repository=launch.repo, guardian=launch.guardian)

    def _work[T](self, operation: Callable[[], T]) -> asyncio.Future[T]:
        return asyncio.get_running_loop().run_in_executor(self.workers, operation)

    async def submit(self, request: Request) -> dict[str, str]:
        identifier = self._identifier(request)
        launch = await self._work(partial(self._verify, identifier))
        self._require_post()
        if self.uploads.locked():
            raise HTTPException(503, "Post is receiving other packs. Retry with the same message ID")
        await self.uploads.acquire()
        try:
            form = await PostForm(request).parse()
            work = self._work(partial(self._send, launch, form))
        except BaseException:
            self.uploads.release()
            raise
        # The worker keeps the form and its slot even if the request is cancelled.
        work.add_done_callback(self._upload_finished)
        return {"letter_id": await asyncio.shield(work)}

    def _upload_finished(self, work: asyncio.Future[str]) -> None:
        self.uploads.release()
        # Retrieve failures even when the request has already gone away.
        work.exception()

    def _send(self, launch: GuardianLaunch, form: FormData) -> str:
        uploads = form.multi_items()
        try:
            metadata = [value for value in form.getlist("metadata") if isinstance(value, str)]
            if len(metadata) != 1:
                raise PostError("Post needs one metadata field")
            try:
                submission = PostSubmission.model_validate_json(metadata[0])
                streams = [PartStream(part_id=name, chunks=iter(lambda upload=upload: upload.file.read(_CHUNK_BYTES), b"")) for name, upload in uploads if isinstance(upload, UploadFile)]
            except (ValidationError, ValueError):
                raise PostError("Invalid Post metadata or part ID") from None
            destination = submission.destination.known(guardian_store=self.guardian_store)
            try:
                current = current_guardian_launch(self.home, launch, session_store=self.session_store)
            except SessionRemovedError as error:
                raise HTTPException(403, str(error)) from None
            if current is None or current.pairing is not None:
                raise HTTPException(403, "Post needs a verified Guardian launch")
            return self._require_post().send(self._mailbox(current), destination, submission.message_id, submission.manifest, streams, reply_to=submission.reply_to)
        finally:
            for _, upload in uploads:
                if isinstance(upload, UploadFile):
                    upload.file.close()

    async def pending(self, request: Request) -> list[Envelope]:
        return await self._work(partial(self._pending, self._identifier(request), request.query_params.get("after", "0"), request.query_params.get("limit", "100")))

    def _pending(self, identifier: str, after: str, limit: str) -> list[Envelope]:
        launch = self._verify(identifier)
        if not re.fullmatch(r"[0-9]{1,19}", after) or not re.fullmatch(r"[0-9]{1,3}", limit):
            raise PostError("Post needs a valid cursor and a page size from 1 to 100")
        return self._require_post().pending(self._mailbox(launch), after=int(after), limit=int(limit))

    async def fetch(self, request: Request, letter_id: str) -> StreamingResponse:
        letter = await self._work(partial(self._fetch, self._identifier(request), letter_id))
        boundary = uuid4().hex

        async def pack() -> AsyncIterator[bytes]:
            for field, value in {"envelope": letter.envelope, "manifest": letter.manifest}.items():
                yield f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\nContent-Type: application/json\r\n\r\n'.encode("ascii")
                yield value.model_dump_json().encode("utf-8")
                yield b"\r\n"
            for part_id, data in letter.parts.items():
                yield f'--{boundary}\r\nContent-Disposition: form-data; name="{part_id}"; filename="part"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode("ascii")
                yield data
                yield b"\r\n"
            yield f"--{boundary}--\r\n".encode("ascii")

        return StreamingResponse(pack(), media_type=f"multipart/form-data; boundary={boundary}")

    def _fetch(self, identifier: str, letter_id: str) -> Letter:
        launch = self._verify(identifier)
        return self._require_post().fetch(self._mailbox(launch), letter_id)

    async def delivered(self, request: Request, letter_id: str) -> Envelope:
        return await self._work(partial(self._confirm, self._identifier(request), letter_id, handling=False))

    async def handled(self, request: Request, letter_id: str) -> Envelope:
        return await self._work(partial(self._confirm, self._identifier(request), letter_id, handling=True))

    def _confirm(self, identifier: str, letter_id: str, *, handling: bool) -> Envelope:
        launch = self._verify(identifier)
        post = self._require_post()
        # Attribution can identify a repeated acknowledgement without exposing launch proof.
        session = hashlib.sha256(identifier.encode("ascii")).hexdigest()
        confirm = post.confirm_handling if handling else post.confirm_delivery
        return confirm(self._mailbox(launch), letter_id, session)
