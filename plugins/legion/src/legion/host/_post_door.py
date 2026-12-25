import asyncio
import json
import logging
import math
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
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Self, cast

from fastapi import FastAPI, Request
from pydantic import TypeAdapter, ValidationError
from starlette.responses import JSONResponse, Response, StreamingResponse

from legion.core._launch_record import GuardianLaunch
from legion.core._letter_notice import LETTER_EVENTS
from legion.host._post_file import PostFile
from legion.host._post_form import PostForm
from legion.host._post_metadata import read_metadata, read_post_data
from legion.host._post_notices import PostNotices
from legion.host._post_refusal import VERIFIED_GUARDIAN_REQUIRED, post_refusal
from legion.host._post_submission import PostSubmission, Reaction, TopicSubmission
from legion.host._post_summary import TOPICS_LATE, mail_summary, topic_summary
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.post import (
    Envelope,
    Filters,
    Letter,
    Mailbox,
    MailView,
    OrderAnswer,
    Post,
    PostError,
    Reader,
    SendReceipt,
    Submission,
    Upload,
)
from legion.services.post._inbox import Inbox
from legion.services.post._inbox_models import (
    ExpiringLetters,
    InboxChanged,
    InboxLetter,
    InboxListing,
    InboxRequest,
)
from legion.services.repository._repository import PROJECT_FILE
from legion.services.sessions._launch_session import current_guardian_launch
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_removed import SessionRemovedError
from legion.services.stores import Stores

_LETTERS = "/post/letters"
# A sound topic lookup ends a moment after the letters. A slow one costs them no more than this.
_TOPIC_GRACE_SECONDS = 0.02


async def before[T](deadline: float, operation: Callable[[], T]) -> T | None:
    if asyncio.get_running_loop().time() < deadline:
        # These lines are optional. No failure of theirs may cost the letters.
        with suppress(Exception):
            async with asyncio.timeout_at(deadline):
                return await asyncio.to_thread(operation)
    return None


class PostDoor:
    def __init__(self, stores: Stores, post: Post | None, workers: Executor, *, notices: PostNotices, startup_error: str | None = None) -> None:
        self.stores = stores
        self.post = post
        self.workers = workers
        self.startup_error = startup_error
        self.notices = notices
        self.caller = GuardianCaller(stores.sessions, os.environ)

    @classmethod
    @contextmanager
    def open(cls, stores: Stores, open_post: Callable[[], AbstractContextManager[Post]], *, notices: PostNotices) -> Iterator[Self]:
        with ExitStack() as resources:
            startup_error = None
            try:
                post = resources.enter_context(open_post())
            except PostError as error:
                post = None
                startup_error = str(error)
                logging.getLogger("legion.host").info("Post storage is unavailable")
            workers = resources.enter_context(ThreadPoolExecutor(max_workers=4, thread_name_prefix="post"))
            yield cls(stores, post, workers, notices=notices, startup_error=startup_error)

    @property
    def available(self) -> bool:
        return self.post is not None and self.post.available

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/post/filters", self.filters, methods=["POST"])
        app.add_api_route("/post/messages", self.submit_message, methods=["POST"])
        app.add_exception_handler(PostError, self.refused)
        app.add_api_route("/post/summary", self.summary, methods=["POST"])
        app.add_api_route("/post/owner/inbox", self.owner_inbox, methods=["POST"], response_model=None)
        app.add_api_route("/post/guardian/inbox", self.guardian_inbox, methods=["POST"], response_model=None)
        app.add_api_route(LETTER_EVENTS, self.letter_events, methods=["GET"])
        app.add_api_route(_LETTERS, self.submit, methods=["POST"])
        app.add_api_route(_LETTERS, self.waiting, methods=["GET"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}", self.fetch, methods=["GET"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/files/{{part_id}}", self.download, methods=["GET"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/take", self.take, methods=["POST"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/put-back", self.put_back, methods=["POST"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/done", self.finish, methods=["POST"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/order", self.order, methods=["POST"])
        app.add_api_route(f"{_LETTERS}/{{letter_id}}/emoji", self.react, methods=["POST"], status_code=204, response_class=Response)

    @staticmethod
    async def refused(_request: Request, error: Exception) -> JSONResponse:
        assert isinstance(error, PostError)
        return post_refusal(error)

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
        if len(values) != 1:
            raise PostError(VERIFIED_GUARDIAN_REQUIRED, code="forbidden")
        try:
            launch = self.caller.service_call(values[0])
            if self.registered(launch):
                return launch
        except SessionRemovedError:
            raise PostError("The Guardian session was removed.", code="forbidden") from None
        except OSError:
            raise PostError("Post could not verify the Guardian session", code="unavailable") from None
        except (ValueError, RecursionError):
            pass
        raise PostError(VERIFIED_GUARDIAN_REQUIRED, code="forbidden")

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
            if (
                current is not None
                and current.guardian == launch.guardian
                and current.session_id == launch.session_id
                and current.conversation_id == launch.conversation_id
                and self.registered(current)
            ):
                return
        except SessionRemovedError:
            raise PostError("The Guardian session was removed.", code="forbidden") from None
        except (OSError, ValueError, RecursionError):
            pass
        raise PostError(VERIFIED_GUARDIAN_REQUIRED, code="forbidden")

    def reader(self, launch: GuardianLaunch, *, include_repositories: bool = True) -> Reader:
        try:
            repositories = Reads(self.stores.sessions, launch).repositories() if include_repositories else frozenset()
        except (OSError, ValueError, RecursionError):
            raise PostError("Post could not read the session's repositories", code="unavailable") from None
        return Reader(launch.guardian, launch.session_id, launch.conversation_id, repositories)

    def require_post(self) -> Post:
        if self.post is None or not self.post.available:
            raise PostError(self.startup_error or "Post storage is unavailable", code="unavailable")
        return self.post

    async def letter_events(self, request: Request) -> StreamingResponse:
        launch = await self.work(partial(self.verify, request))
        if launch.open_chat:
            raise PostError(VERIFIED_GUARDIAN_REQUIRED, code="forbidden")
        post = self.require_post()

        def waiting() -> bool:
            return bool(post.waiting(self.reader(launch), limit=1, view="waiting"))

        stream = self.notices.lines.stream(launch, partial(self.work, waiting))
        return StreamingResponse(stream, media_type="text/plain", headers={"Cache-Control": "no-store"})

    async def submit(self, request: Request) -> dict[str, str]:
        launch = await self.work(partial(self.verify, request))
        post = self.require_post()
        destination: Mailbox | None = None

        def begin(submission: PostSubmission) -> AbstractContextManager[Upload]:
            nonlocal destination
            destination = submission.destination.known(self.stores.guardians)
            reader = self.reader(launch)
            return post.upload(reader, destination, submission.message_id, submission.manifest, reply_to=submission.reply_to)

        form = PostForm(request, PostSubmission, begin)
        upload = await form.parse(self.work, partial(self.recheck, launch))
        assert upload.letter_id is not None
        assert destination is not None
        receipt = {"letter_id": upload.letter_id}
        if upload.accepted and not await self.work(partial(self.notices.start, destination, launch.session_id, upload.reply_session)) and destination.guardian:
            receipt["notice"] = "Post found no other session to wake. The letter waits."
        return receipt

    async def summary(self, request: Request) -> str:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 0.12
        body = await read_metadata(request)
        try:
            value = json.loads(body)
            repository = Path(value) if value is not None else None
        except (ValueError, TypeError, RecursionError):
            raise PostError("Post needs a repository path") from None

        def identify() -> Reader:
            return self.reader(self.verify(request), include_repositories=False)

        reader = await self.work(identify)
        post = self.require_post()
        # Topic lines are read beside the letters.
        wait = deadline - loop.time()
        lookup = asyncio.create_task(before(deadline, lambda: topic_summary(post, reader, repository, wait)))
        try:
            summary = await self.work(partial(mail_summary, post, self.stores.sessions, reader, repository))
            attention = await before(deadline, lambda: post.inbox_ids(self.known_inbox_address)) if repository is None else None
            await asyncio.wait([lookup], timeout=max(min(_TOPIC_GRACE_SECONDS, deadline - loop.time()), 0))
            topics = lookup.result() if lookup.done() else None
        finally:
            lookup.cancel()
        if topics is None:
            summary = f"{summary}\n{TOPICS_LATE}"
        elif topics:
            summary = f"{summary}\n{topics}"
        if attention is not None and attention.count:
            words = "letter in the Inbox needs" if attention.count == 1 else "letters in the Inbox need"
            more = f" · {attention.count - len(attention.ids)} more" if attention.count > len(attention.ids) else ""
            return f"{attention.count} {words} you. IDs: {', '.join(attention.ids)}{more}\n{summary}"
        return summary

    def read_as(self, request: Request) -> Reader:
        return self.reader(self.verify(request))

    async def waiting(self, request: Request) -> list[Envelope]:
        def read() -> list[Envelope]:
            reader = self.read_as(request)
            after, limit = request.query_params.get("after", "0"), request.query_params.get("limit", "100")
            if not re.fullmatch(r"[0-9]{1,19}", after) or not re.fullmatch(r"[0-9]{1,3}", limit):
                raise PostError("Post needs a valid cursor and a page size from 1 to 100")
            view = request.query_params.get("view", "all")
            if view not in {"all", "waiting", "taken", "others"}:
                raise PostError("Choose waiting, taken or others")
            return self.require_post().waiting(reader, after=int(after), limit=int(limit), view=cast(MailView, view))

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
                attachment = self.require_post().attachment(reader, letter_id, part_id)
                resources.callback(attachment.stream.close)
                return PostFile(attachment, request.headers.getlist("range"))

            response = await self.work(open_file)
            resources.pop_all()
            return response

    async def take(self, request: Request, letter_id: str) -> Letter:
        def claim() -> Letter:
            reader = self.read_as(request)
            return self.require_post().take(reader, letter_id)

        return await self.work(claim)

    async def order(self, request: Request, letter_id: str) -> OrderAnswer:
        reader = await self.work(partial(self.read_as, request))
        repository = await self.read_place(request)
        return await self.work(lambda: self.require_post().orders.check(reader, letter_id, repository))

    async def read_place(self, request: Request) -> Path | None:
        body = await read_metadata(request)
        try:
            return TypeAdapter(Path | None).validate_json(body)
        except (ValidationError, ValueError, RecursionError):
            raise PostError("Post needs a repository path or null") from None

    async def react(self, request: Request, letter_id: str) -> Response:
        reader = await self.work(partial(self.read_as, request))
        data = await read_post_data(request, Reaction)
        await self.work(lambda: self.require_post().react(reader, letter_id, data.emoji))
        return Response(status_code=204)

    async def put_back(self, request: Request, letter_id: str) -> Envelope:
        reader = await self.work(partial(self.read_as, request))
        body = await read_metadata(request)
        try:
            data = json.loads(body)
            if not isinstance(data, dict) or data.keys() != {"taken_at"}:
                raise ValueError
            at = data["taken_at"]
            if type(at) not in (int, float) or not math.isfinite(at):
                raise ValueError
        except (ValueError, RecursionError, OverflowError):
            raise PostError("Post needs the taken_at from the letter") from None
        return await self.work(lambda: self.require_post().put_back(reader, letter_id, at))

    async def finish(self, request: Request, letter_id: str) -> Envelope:
        reader = await self.work(partial(self.read_as, request))
        body = await read_metadata(request)
        try:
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

    def known_inbox_address(self, mailbox: Mailbox) -> bool:
        try:
            if mailbox.guardian is not None:
                return self.stores.guardians.guardian_profile(mailbox.guardian).is_file()
            return mailbox.repository is not None and (mailbox.repository / PROJECT_FILE).is_file()
        except (OSError, ValueError):
            return False

    def inbox(self, post: Post) -> Inbox:
        def activity(session: str) -> datetime | None:
            try:
                return self.stores.sessions.read(session).last_activity
            except (OSError, ValueError):
                return None

        return Inbox(post, self.known_inbox_address, activity)

    async def owner_inbox(self, request: Request) -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters | PostFile:
        return await self.inbox_request(request, owner=True)

    async def guardian_inbox(self, request: Request) -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters | PostFile:
        await self.work(partial(self.verify, request))
        return await self.inbox_request(request, owner=False)

    async def inbox_request(self, request: Request, *, owner: bool) -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters | PostFile:
        body = await read_metadata(request)
        try:
            query = InboxRequest.model_validate_json(body)
        except ValidationError:
            raise PostError("Post needs a valid Inbox request") from None
        post = self.require_post()
        inbox = self.inbox(post)

        def perform() -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters:
            action = query.action
            if owner and action == "count":
                return InboxListing(letters=[], total=post.inbox_ids(self.known_inbox_address).count)
            if action in ("list", "finished") or (owner and action == "all"):
                return inbox.list(query, owner=owner)
            if owner and action == "expiring" and query.days is not None:
                return post.inbox_expiring(query.days)
            if owner and action == "delete_finished" and query.oldest is not None and query.read_at is not None:
                return InboxChanged(changed=post.inbox_delete_finished(query.oldest, query.read_at))
            if owner and action == "delete_outgoing" and query.read_at is not None:
                return InboxChanged(changed=post.outgoing.discard_waiting(query.read_at))
            if action == "open" and query.letter_id:
                return inbox.open(query.letter_id)
            if action in ("give", "put_back", "delete") and query.selection:
                destination = None
                if action == "give":
                    destination = Mailbox(guardian=query.guardian).known(self.stores.guardians)
                changed = post.inbox_change(query.selection, action, destination.guardian if destination else None)
                current = inbox.current(query.selection.letter_id) if action != "delete" or not changed else None
                if changed and current is not None:
                    self.notices.start(current.destination, "", None)
                reason = None
                if not changed and destination and current and current.revision == query.selection.revision and current.destination.guardian == destination.guardian:
                    reason = "This Guardian already has the letter."
                return InboxChanged(changed=changed, current=None if changed else current, reason=reason)
            raise PostError("Choose an Inbox action and supply its letter ID and revision")

        if owner and query.action == "file" and query.letter_id and query.part_id:
            letter_id, part_id = query.letter_id, query.part_id
            with ExitStack() as resources:

                def open_inbox_file() -> PostFile:
                    attachment = post.inbox_attachment(letter_id, part_id)
                    resources.callback(attachment.stream.close)
                    return PostFile(attachment, request.headers.getlist("range"))

                response = await self.work(open_inbox_file)
                resources.pop_all()
                return response
        return await self.work(perform)

    async def filters(self, request: Request) -> Filters:
        launch = await self.work(partial(self.verify, request))
        place = await self.read_place(request)

        def read() -> Filters:
            self.recheck(launch)
            return self.require_post().topics.filters(self.reader(launch), place)

        return await self.work(read)

    async def submit_message(self, request: Request) -> SendReceipt:
        launch = await self.work(partial(self.verify, request))
        submitted: Submission[SendReceipt] | None = None

        @contextmanager
        def begin(body: TopicSubmission) -> Iterator[Upload]:
            nonlocal submitted
            with self.require_post().topics.send(self.reader(launch), body, body.manifest) as submitted:
                yield submitted.upload

        await PostForm(request, TopicSubmission, begin).parse(self.work, partial(self.recheck, launch))
        assert submitted is not None
        assert submitted.receipt is not None
        return submitted.receipt
