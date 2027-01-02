import mimetypes
import re
import stat
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from hashlib import sha256
from pathlib import Path
from ssl import PROTOCOL_TLS_CLIENT, SSLContext
from typing import IO
from uuid import uuid4

import httpx
from pydantic import BaseModel, TypeAdapter, ValidationError

from legion.core import _files
from legion.core._launch_record import GuardianLaunch
from legion.core._regular_file import NotRegularFileError, open_regular
from legion.core._service_contract import register_hint
from legion.host._post_refusal import (
    POST_REFUSAL_LIMIT,
    POST_STATUSES,
    VERIFIED_GUARDIAN_REQUIRED,
    PostRefusalError,
    RefusalBody,
)
from legion.host._post_submission import PostSubmission, TopicSubmission
from legion.host._service_folder import ServiceFolder
from legion.services.artifacts._artifact_file import ArtifactFile
from legion.services.post.channels import Filters, OrderAnswer, SendReceipt
from legion.services.post.letters import (
    BLOCK_BYTES,
    LETTER_ID,
    PART_ID,
    Envelope,
    ExpiringLetters,
    InboxChanged,
    InboxLetter,
    InboxListing,
    InboxRequest,
    Letter,
    Mailbox,
    MailView,
    Manifest,
    Part,
    PostError,
)
from legion.services.sessions._session import CALL_ID_PATTERN

LETTERS = "/post/letters"
PART = re.compile(PART_ID)
LETTER = re.compile(LETTER_ID)


def post_http(timeout: float) -> httpx.Client:
    # The published address is plain HTTP on loopback, so no CA bundle is needed.
    return httpx.Client(timeout=timeout, trust_env=False, verify=SSLContext(PROTOCOL_TLS_CLIENT))


class PostReceipt(BaseModel):
    letter_id: str
    notice: str | None = None


def post_start_hint(home: Path) -> str:
    return f"Post needs the Legion service. Run `{register_hint(home)}` to start it."


class PostClient:
    def __init__(self, http: httpx.Client, home: Path, launch: GuardianLaunch | None = None) -> None:
        self.http = http
        self.home = home
        self.launch = launch

    def checked_response(self, response: httpx.Response) -> httpx.Response:
        if response.is_success:
            return response
        body = next(response.iter_bytes(chunk_size=POST_REFUSAL_LIMIT), b"")
        try:
            refusal = RefusalBody.model_validate_json(body) if len(body) < POST_REFUSAL_LIMIT else None
        except ValidationError:
            refusal = None
        if refusal is not None and POST_STATUSES[refusal.code] == response.status_code:
            raise PostRefusalError(refusal.detail, code=refusal.code)
        if response.status_code == 403:
            raise PostError(VERIFIED_GUARDIAN_REQUIRED)
        raise PostError("Post is unavailable", code="missing" if response.status_code == 404 else "invalid")

    @contextmanager
    def request(
        self,
        method: str,
        path: str,
        *,
        extra_headers: dict[str, str] | None = None,
        content: bytes | Iterator[bytes] | None = None,
        params: dict[str, str | int] | None = None,
        json: dict[str, str | float | None] | None = None,
        retry: str = "",
        timeout: float | None = None,
    ) -> Iterator[httpx.Response]:
        if self.launch is not None and (not self.launch.call_id or not self.launch.conversation_id):
            raise PostError(VERIFIED_GUARDIAN_REQUIRED)
        service = ServiceFolder(self.home)
        try:
            service.check()
            if not service.held():
                raise FileNotFoundError
            state = service.read()
        except FileNotFoundError:
            raise PostError(post_start_hint(self.home), code="unavailable") from None
        except (OSError, ValueError):
            raise PostError("Post service state is unavailable") from None
        headers = {"Authorization": state.authorization}
        if self.launch is not None and self.launch.call_id is not None:
            headers["Legion-Call-Id"] = self.launch.call_id
        try:
            with self.http.stream(
                method,
                f"http://{state.address}{path}",
                headers=headers | (extra_headers or {}),
                content=content,
                params=params,
                json=json,
                timeout=self.http.timeout if timeout is None else timeout,
            ) as response:
                yield self.checked_response(response)
        except httpx.ConnectError:
            raise PostError(post_start_hint(self.home), code="unavailable") from None
        except (OSError, httpx.HTTPError, ValidationError):
            raise PostError(f"Post did not answer.{retry}") from None

    def summary(self, repository: Path | None) -> str:
        with self.request("POST", "/post/summary", content=place_body(repository)) as response:
            return TypeAdapter(str).validate_json(response.read())

    def list_letters(self, view: MailView, after: int, limit: int) -> list[Envelope]:
        with self.request("GET", LETTERS, params={"view": view, "after": after, "limit": limit}) as response:
            return TypeAdapter(list[Envelope]).validate_json(response.read())

    @staticmethod
    def letter_path(letter_id: str) -> str:
        if not LETTER.fullmatch(letter_id):
            raise PostError("Use the letter ID from inbox")
        return f"{LETTERS}/{letter_id}"

    def read(self, letter_id: str, *, show_emojis: bool = True) -> Letter:
        with self.request("GET", self.letter_path(letter_id), params=None if show_emojis else {"emojis": "0"}) as response:
            return Letter.model_validate_json(response.read())

    def take(self, letter_id: str) -> Letter:
        with self.request("POST", self.letter_path(letter_id) + "/take") as response:
            return Letter.model_validate_json(response.read())

    def change(self, letter_id: str, action: str, data: dict[str, str | float | None]) -> Envelope:
        with self.request("POST", self.letter_path(letter_id) + "/" + action, json=data) as response:
            return Envelope.model_validate_json(response.read())

    def order(self, letter_id: str, repository: Path | None) -> OrderAnswer:
        with self.request("POST", self.letter_path(letter_id) + "/order", content=place_body(repository)) as response:
            return OrderAnswer.model_validate_json(response.read())

    def react(self, letter_id: str, emoji: str) -> None:
        with self.request("POST", self.letter_path(letter_id) + "/emoji", json={"emoji": emoji}):
            pass

    def send(self, destination: Mailbox, text: str, files: Sequence[Path | ArtifactFile], message_id: str | None, reply_to: str | None) -> PostReceipt:
        parts = [attachment_part(path, str(index)) for index, path in enumerate(files)]
        submission = PostSubmission(
            destination=destination,
            message_id=message_id or uuid4().hex,
            manifest=Manifest(text=text, parts=parts),
            reply_to=reply_to,
        )
        retry_id = f"message_id `{submission.message_id}`" if not message_id else "the same message_id"
        retry = f" To retry, send the same letter with {retry_id}."
        return self.submit(LETTERS, submission, files, PostReceipt, retry)

    def filters(self, repository: Path | None) -> Filters:
        with self.request("POST", "/post/filters", content=place_body(repository)) as response:
            return Filters.model_validate_json(response.read())

    def send_topics(
        self,
        text: str,
        files: Sequence[Path | ArtifactFile],
        message_id: str | None,
        *,
        version: str | None = None,
        repository: Path | None = None,
        text_ids: frozenset[str] = frozenset(),
        reply_to: str | None = None,
    ) -> SendReceipt:
        submission = TopicSubmission(
            id=message_id or uuid4().hex,
            version=version,
            repository=repository,
            text_ids=text_ids,
            reply_to=reply_to,
            manifest=Manifest(text=text, parts=[attachment_part(path, str(index)) for index, path in enumerate(files)]),
        )
        retry_id = f"message_id `{submission.id}`" if message_id is None else "the same message_id"
        retry = f" To retry, send the same message with {retry_id}."
        return self.submit("/post/messages", submission, files, SendReceipt, retry)

    def submit[T: BaseModel](
        self,
        path: str,
        submission: PostSubmission | TopicSubmission,
        files: Sequence[Path | ArtifactFile],
        receipt: type[T],
        retry: str,
    ) -> T:
        boundary = uuid4().hex
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        with self.request("POST", path, extra_headers=headers, content=multipart_chunks(boundary, submission, files), retry=retry) as response:
            return receipt.model_validate_json(response.read())

    def save(self, letter_id: str, part_id: str, path: Path) -> None:
        if not PART.fullmatch(part_id) or CALL_ID_PATTERN.fullmatch(part_id):
            raise PostError("Use a part ID from the letter")
        save_file(self.request("GET", self.letter_path(letter_id) + f"/files/{part_id}"), path)

    @property
    def inbox_path(self) -> str:
        return "/post/owner/inbox" if self.launch is None else "/post/guardian/inbox"

    def inbox[T: ExpiringLetters | InboxChanged | InboxLetter | InboxListing](self, query: InboxRequest, result: type[T]) -> T:
        with self.request("POST", self.inbox_path, content=query.model_dump_json().encode()) as response:
            return result.model_validate_json(response.read())

    def inbox_save(self, letter_id: str, part_id: str, path: Path) -> None:
        query = InboxRequest(action="file", letter_id=letter_id, part_id=part_id)
        save_file(self.request("POST", self.inbox_path, content=query.model_dump_json().encode()), path)


def place_body(repository: Path | None) -> bytes:
    # No repository is an explicit JSON null.
    return b"null" if repository is None else TypeAdapter(Path).dump_json(repository)


def save_file(request: AbstractContextManager[httpx.Response], path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        raise PostError("Post could not save the attachment: path is a folder")

    with request as response:

        def write(stream: IO[bytes]) -> None:
            for chunk in response.iter_bytes(BLOCK_BYTES):
                stream.write(chunk)

        try:
            _files.write_stream(path, write, keep_mode=False)
        except OSError:
            raise PostError("Post could not save the attachment") from None


@contextmanager
def open_attachment(file: Path | ArtifactFile) -> Iterator[IO[bytes]]:
    if isinstance(file, ArtifactFile):
        with open_regular(file.path, stop_root=file.boundary) as (stream, _):
            yield stream
    else:
        if not stat.S_ISREG(file.stat().st_mode):
            raise OSError
        with _files.open_read(file) as stream:
            yield stream


def attachment_part(file: Path | ArtifactFile, part_id: str) -> Part:
    path = file.path if isinstance(file, ArtifactFile) else file
    name = file.name
    try:
        with open_attachment(file) as stream:
            digest = sha256()
            while chunk := stream.read(BLOCK_BYTES):
                digest.update(chunk)
            mime = "audio/ogg" if path.suffix.lower() == ".ogg" else mimetypes.guess_type(path.name)[0]
            return Part(part_id=part_id, display_name=name, type=mime or "application/octet-stream", size=stream.tell(), digest=digest.hexdigest())
    except (OSError, NotRegularFileError):
        raise PostError(f"Post could not open or read file {int(part_id) + 1}") from None


def multipart_chunks(boundary: str, submission: PostSubmission | TopicSubmission, paths: Sequence[Path | ArtifactFile]) -> Iterator[bytes]:
    yield f'--{boundary}\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n'.encode("ascii")
    yield submission.model_dump_json().encode()
    for part, path in zip(submission.manifest.parts, paths, strict=True):
        yield f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="{part.part_id}"; filename="attachment"\r\n\r\n'.encode("ascii")
        try:
            with open_attachment(path) as stream:
                while chunk := stream.read(BLOCK_BYTES):
                    yield chunk
        except (OSError, NotRegularFileError):
            raise PostError(f"Post could not read file {int(part.part_id) + 1}") from None
    yield f"\r\n--{boundary}--\r\n".encode("ascii")
