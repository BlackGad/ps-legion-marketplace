import asyncio
import re
from collections.abc import Callable, Iterator
from contextlib import (
    AbstractContextManager,
    contextmanager,
    suppress,
)
from dataclasses import dataclass
from functools import partial
from typing import cast

from fastapi import FastAPI, Request
from starlette.responses import Response, StreamingResponse

from legion.core._launch_record import GuardianLaunch
from legion.core._letter_notice import LETTER_EVENTS
from legion.host._post_file import PostFile, stream_file
from legion.host._post_form import PostForm
from legion.host import _post_metadata
from legion.host._post_notices import PostNotices
from legion.host._post_refusal import VERIFIED_GUARDIAN_REQUIRED
from legion.host._post_submission import PostSubmission, Reaction, TopicSubmission
from legion.host._post_summary import TOPICS_LATE, mail_summary, topic_summary
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.post import channels as post_channels
from legion.services.post.letters import (
    Attachment,
    Envelope,
    InboxAttention,
    Letter,
    Letters,
    Mailbox,
    MailView,
    PostError,
    Reader,
    Submission,
    Upload,
    Work,
)
from legion.services.sessions._launch_session import current_guardian_launch
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_removed import SessionRemovedError
from legion.services.stores import Stores

_LETTERS = "/post/letters"
# How long the lines beside the letters may take, counted once the caller is known.
_OPTIONAL_SECONDS = 0.25


async def before[T](deadline: float, operation: Callable[[], T]) -> T | None:
    if asyncio.get_running_loop().time() < deadline:
        # These lines are optional. No failure of theirs may cost the letters.
        with suppress(Exception):
            async with asyncio.timeout_at(deadline):
                return await asyncio.to_thread(operation)
    return None


@dataclass(eq=False)
class LetterDoor:
    stores: Stores
    caller: GuardianCaller
    work: Work
    notices: PostNotices
    letters: Callable[[], Letters]
    orders: Callable[[], post_channels.OrderRights]
    channels: Callable[[], post_channels.Channels]
    topic_post: Callable[[], post_channels.TopicPost]
    history: Callable[[], post_channels.History]
    attention: Callable[[], InboxAttention]

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/post/filters", self.filters, methods=["POST"])
        app.add_api_route("/post/messages", self.submit_message, methods=["POST"])
        app.add_api_route("/post/summary", self.summary, methods=["POST"])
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

    def verify(self, request: Request) -> GuardianLaunch:
        values = request.headers.getlist("Legion-Call-Id")
        if len(values) != 1:
            raise PostError(VERIFIED_GUARDIAN_REQUIRED, code="forbidden")
        return self._verified(partial(self.caller.service_call, values[0]))

    def recheck(self, launch: GuardianLaunch) -> None:
        self._verified(partial(current_guardian_launch, self.stores.sessions, launch), earlier=launch)

    def _verified(self, identify: Callable[[], GuardianLaunch | None], *, earlier: GuardianLaunch | None = None) -> GuardianLaunch:
        try:
            launch = identify()
            if (
                launch is not None
                and (earlier is None or (launch.guardian == earlier.guardian and launch.session_id == earlier.session_id and launch.conversation_id == earlier.conversation_id))
                and self._registered(launch)
            ):
                return launch
        except SessionRemovedError:
            raise PostError("The Guardian session was removed.", code="forbidden") from None
        except OSError:
            if earlier is None:
                raise PostError("Post could not verify the Guardian session", code="unavailable") from None
        except (ValueError, RecursionError):
            pass
        raise PostError(VERIFIED_GUARDIAN_REQUIRED, code="forbidden")

    def _registered(self, launch: GuardianLaunch) -> bool:
        if launch.pairing is not None or not launch.session_id or not launch.conversation_id:
            return False
        session = self.stores.sessions.read(launch.session_id)
        return (
            session.guardian == launch.guardian
            and any(item.id == launch.conversation_id and item.tool == launch.tool and item.account == launch.account for item in session.conversations)
            and self.stores.guardians.guardian_profile(launch.guardian).is_file()
        )

    def reader(self, launch: GuardianLaunch, *, include_repositories: bool = True) -> Reader:
        try:
            repositories = Reads(self.stores.sessions, launch).repositories() if include_repositories else frozenset()
        except (OSError, ValueError, RecursionError):
            raise PostError("Post could not read the session's repositories", code="unavailable") from None
        return Reader(launch.guardian, launch.session_id, launch.conversation_id, repositories)

    def read_as(self, request: Request) -> Reader:
        return self.reader(self.verify(request))

    async def letter_events(self, request: Request) -> StreamingResponse:
        launch = await self.work(partial(self.verify, request))
        if launch.open_chat:
            raise PostError(VERIFIED_GUARDIAN_REQUIRED, code="forbidden")
        letters = self.letters()

        def waiting() -> bool:
            return bool(letters.waiting(self.reader(launch), limit=1, view="waiting"))

        stream = self.notices.lines.stream(launch, partial(self.work, waiting))
        return StreamingResponse(stream, media_type="text/plain", headers={"Cache-Control": "no-store"})

    async def submit(self, request: Request) -> dict[str, str]:
        launch = await self.work(partial(self.verify, request))
        letters = self.letters()
        destination: Mailbox | None = None

        def begin(submission: PostSubmission) -> AbstractContextManager[Upload]:
            nonlocal destination
            destination = submission.destination.known(self.stores.guardians)
            reader = self.reader(launch)
            return letters.upload(reader, destination, submission.message_id, submission.manifest, reply_to=submission.reply_to)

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
        repository = await _post_metadata.read_json(request, _post_metadata.summary_place, "Post needs a repository path")

        def identify() -> Reader:
            return self.reader(self.verify(request), include_repositories=False)

        reader = await self.work(identify)
        letters = self.letters()
        # Topic lines are read beside the letters.
        deadline = loop.time() + _OPTIONAL_SECONDS
        lookup = asyncio.create_task(before(deadline, lambda: topic_summary(self.topic_post(), self.history(), reader, repository, lambda: max(0, deadline - loop.time()))))
        try:
            summary = await self.work(partial(mail_summary, letters, self.channels, self.stores.sessions, reader, repository))
            attention = await before(deadline, self.attention) if repository is None else None
            topics = await lookup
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

    async def waiting(self, request: Request) -> list[Envelope]:
        def read() -> list[Envelope]:
            reader = self.read_as(request)
            after, limit = request.query_params.get("after", "0"), request.query_params.get("limit", "100")
            if not re.fullmatch(r"[0-9]{1,19}", after) or not re.fullmatch(r"[0-9]{1,3}", limit):
                raise PostError("Post needs a valid cursor and a page size from 1 to 100")
            view = request.query_params.get("view", "all")
            if view not in {"all", "waiting", "taken", "others"}:
                raise PostError("Choose waiting, taken or others")
            return self.letters().waiting(reader, after=int(after), limit=int(limit), view=cast(MailView, view))

        return await self.work(read)

    def _with_reader[T](self, request: Request, action: Callable[[Letters, Reader, str], T], letter_id: str) -> T:
        reader = self.read_as(request)
        return action(self.letters(), reader, letter_id)

    async def fetch(self, request: Request, letter_id: str) -> Letter:
        return await self.work(lambda: self._with_reader(request, Letters.fetch, letter_id))

    async def download(self, request: Request, letter_id: str, part_id: str) -> PostFile:
        def open_file() -> Attachment:
            reader = self.read_as(request)
            return self.letters().attachment(reader, letter_id, part_id)

        return await stream_file(request, self.work, open_file)

    async def take(self, request: Request, letter_id: str) -> Letter:
        return await self.work(lambda: self._with_reader(request, Letters.take, letter_id))

    async def order(self, request: Request, letter_id: str) -> post_channels.OrderAnswer:
        reader = await self.work(partial(self.read_as, request))
        repository = await _post_metadata.read_place(request)
        return await self.work(lambda: self.orders().check(reader, letter_id, repository))

    async def react(self, request: Request, letter_id: str) -> Response:
        reader = await self.work(partial(self.read_as, request))
        data = await _post_metadata.read_post_data(request, Reaction)
        await self.work(lambda: self.letters().react(reader, letter_id, data.emoji))
        return Response(status_code=204)

    async def put_back(self, request: Request, letter_id: str) -> Envelope:
        reader = await self.work(partial(self.read_as, request))
        at = await _post_metadata.read_json(request, _post_metadata.taken_time, "Post needs the taken_at from the letter")
        return await self.work(lambda: self.letters().put_back(reader, letter_id, at))

    async def finish(self, request: Request, letter_id: str) -> Envelope:
        reader = await self.work(partial(self.read_as, request))
        note = await _post_metadata.read_json(request, _post_metadata.finish_note, "Post needs a JSON note or an empty body")
        return await self.work(lambda: self.letters().finish(reader, letter_id, note))

    async def filters(self, request: Request) -> post_channels.Filters:
        launch = await self.work(partial(self.verify, request))
        place = await _post_metadata.read_place(request)

        def read() -> post_channels.Filters:
            self.recheck(launch)
            return self.topic_post().filters(self.reader(launch), place)

        return await self.work(read)

    async def submit_message(self, request: Request) -> post_channels.SendReceipt:
        launch = await self.work(partial(self.verify, request))
        submitted: Submission[post_channels.SendReceipt] | None = None

        @contextmanager
        def begin(body: TopicSubmission) -> Iterator[Upload]:
            nonlocal submitted
            with self.topic_post().send(self.reader(launch), body, body.manifest) as submitted:
                yield submitted.upload

        await PostForm(request, TopicSubmission, begin).parse(self.work, partial(self.recheck, launch))
        assert submitted is not None
        assert submitted.receipt is not None
        return submitted.receipt
