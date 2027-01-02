import asyncio
import json
import re
from collections.abc import Callable
from concurrent.futures import CancelledError, Executor, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import (
    MISSING,
    asdict,
    dataclass,
    fields,
    is_dataclass,
)
from datetime import UTC, datetime
from functools import lru_cache, partial
from importlib.resources import files
from pathlib import Path
from secrets import token_hex
from typing import IO, Annotated, cast
from urllib.parse import quote

from fastapi import (
    Body,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
)
from pydantic import JsonValue
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.types import (
    ASGIApp,
    Message,
    Receive,
    Scope,
    Send,
)

from legion.console._style import DASHBOARD_COLORS
from legion.core import _files
from legion.core._text import decode_text
from legion.host import _api
from legion.host._api_models import (
    AnswerBody,
    BoxQuery,
    FileQuery,
    LetterChange,
    LetterKeep,
    LetterQuery,
    PinBody,
)
from legion.host._inbox_door import change_letter
from legion.host._post_notices import PostNotices
from legion.host._post_refusal import POST_STATUSES, refusal
from legion.host._text_parts import file_parts, markdown_parts
from legion.reports._answer import Answer
from legion.reports._dashboard import DashboardReport
from legion.reports._dashboard_artifacts import (
    artifact_rows,
    document_rows,
    file_row,
    packs_by_item,
)
from legion.reports._dashboard_goals import (
    goal_preview,
    goals_page,
    milestone_preview,
    overview_work,
)
from legion.reports._dashboard_history import (
    HISTORY_EMPTY,
    MarkdownText,
    history_filters,
    history_lines,
    history_rows,
)
from legion.reports._dashboard_letters import letter_rows
from legion.reports._dashboard_lists import backlog_page, backlog_preview
from legion.reports._dashboard_roadmap import list_badge, project_display
from legion.reports._dashboard_view import (
    GUARDIAN_REPAIR_DETAIL,
    GUARDIAN_REPAIR_MARK,
    browser_overview,
    guardian_repair_ids,
    quiet_ids,
)
from legion.reports._dashboard_work import WorkCells, browser_work
from legion.reports._inbox_view import change_message, guardian_names
from legion.reports._limits import LimitsReport
from legion.reports._limits_view import (
    RESET_COUNTDOWN,
    RESET_UNITS,
    BrowserSubscription,
    DashboardLimits,
    browser_limits,
)
from legion.reports._report import ReportError
from legion.services.artifacts._address import artifact_address, document_address
from legion.services.artifacts._file_kinds import (
    FILE_TOO_LARGE,
    NOT_TEXT,
    READ_FAILED,
    TOO_LARGE,
    file_kind,
    file_text,
    media_type,
    size_limit,
)
from legion.services.artifacts import Packs
from legion.services.artifacts._keep_letter import (
    keep_letter,
    letter_home,
    letter_pack_id,
)
from legion.services.artifacts._packs import PackFileTooLargeError, PackNotFoundError
from legion.services.artifacts._project_docs import LFS_POINTER, list_documents
from legion.services.dashboard._reader import DashboardReader, UnknownDashboardPageError
from legion.services.dashboard._models import Dashboard
from legion.services.dashboard._tokens import (
    TokenGrant,
    TokenRejectedError,
    TokenStore,
    TokenStoreError,
)
from legion.services.post.letters import (
    BLOCK_BYTES,
    LETTER_ID,
    PART_ID,
    InboxListing,
    InboxSelection,
    Letter,
    OwnerAnswers,
    OwnerInbox,
    PostError,
    storage_error,
)
from legion.services.stores import Stores

ASSETS = files("legion.host")
SCRIPT_PARTS = ("base", "text", "open", "overview", "lists", "files", "menu", "service")
SCRIPT = "\n".join(ASSETS.joinpath("dashboard", f"{part}.js").read_text("utf-8") for part in SCRIPT_PARTS)  # file-ok: Legion's own package
PALETTE = "".join(f"--{role}:{color};" for role, color in DASHBOARD_COLORS.items())
LIMITS_TTL = 300
_EMPTY_DISPLAY_VALUES = (None, "", [], {})


def _display_json(value: object) -> JsonValue:
    if isinstance(value, MarkdownText):
        return {"parts": markdown_parts(value.text), **({"role": value.role} if value.role else {})}
    if is_dataclass(value) and not isinstance(value, type):
        shown = {}
        for field in fields(value):
            raw = getattr(value, field.name)
            if raw == field.default:
                continue
            item = _display_json(raw)
            required = field.default is MISSING and field.default_factory is MISSING
            if required or item not in _EMPTY_DISPLAY_VALUES:
                shown[field.name] = item
        return shown
    if isinstance(value, dict):
        return {key: item for key, raw in value.items() if (item := _display_json(raw)) not in _EMPTY_DISPLAY_VALUES}
    if isinstance(value, list):
        return [_display_json(item) for item in value]
    return cast(JsonValue, value)


PAGE = (
    ASSETS.joinpath("dashboard.html")
    .read_text("utf-8")  # file-ok: Legion's own package
    .replace("{style}", ASSETS.joinpath("dashboard.css").read_text("utf-8"))  # file-ok: Legion's own package
    .replace("{palette}", PALETTE)
    .replace("{script}", SCRIPT)
    .replace('"{resetCountdown}"', json.dumps(RESET_COUNTDOWN))
    .replace('["{resetUnits}"]', json.dumps([asdict(unit) for unit in RESET_UNITS]))
    .replace('"{limitsInterval}"', str(LIMITS_TTL * 1000))
    .replace('"{fileReadProblem}"', json.dumps(READ_FAILED))
)

NO_STORE = {"Cache-Control": "no-store"}
TOKEN_UNAVAILABLE = {"Legion-Token-Store": "unavailable"}
FILE_HEADERS = NO_STORE | {"X-Content-Type-Options": "nosniff"}
# Why a file cannot be shown, as status and code.
FILE_PROBLEMS = {READ_FAILED: (503, "unavailable"), TOO_LARGE: (413, "too_large"), FILE_TOO_LARGE: (413, "too_large"), NOT_TEXT: (415, "not_text")}
PIN_ROUTE = "/dashboard/pin"
ANSWER_ROUTE = "/dashboard/answer"
KEEP_ROUTE = "/dashboard/keep"
LETTER_CHANGE_ROUTE = "/dashboard/letter/change"
TOKEN_WRITES = frozenset({ANSWER_ROUTE, KEEP_ROUTE, PIN_ROUTE, LETTER_CHANGE_ROUTE})
DIAGRAM_ROUTE = "/dashboard/diagram"
KEY_ROUTE = "/dashboard/key"
# The writes carry a few short fields. No other dashboard address reads a body.
BODY_LIMIT = 64 * 1024
# What the page sends with POST. A browser then names its origin.
BROWSER_POSTS = TOKEN_WRITES | {DIAGRAM_ROUTE, KEY_ROUTE}
READ_ROUTES = frozenset({"/dashboard/view", "/dashboard/limits", "/dashboard/file", "/dashboard/letter"})
VIEW_ROUTES = READ_ROUTES | TOKEN_WRITES | {DIAGRAM_ROUTE}
BOX_ROUTE = "/dashboard/box"
OPENING_LIMIT = 8
OPENING_TTL = 30
BOX_POLICY = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; media-src data:; font-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
BOX_HEADERS = FILE_HEADERS | {
    "Content-Security-Policy": BOX_POLICY + "; sandbox",
    "Referrer-Policy": "no-referrer",
    "X-DNS-Prefetch-Control": "off",
}
HTML_BOX_HEADERS = BOX_HEADERS | {
    "Content-Security-Policy": BOX_POLICY + "; script-src 'unsafe-inline'; sandbox allow-scripts",
    "Connection-Allowlist": "()",
}
HTML_BOX_ESCAPE = b"""<script>
window.addEventListener("keydown", event => {
  if (event.key === "Escape" && !event.repeat && !event.defaultPrevented && !document.querySelector(":modal")) {
    parent.postMessage("legion:leave-large-view", "*");
  }
});
document.currentScript.remove();
</script>"""


def _one_value(request: Request) -> None:
    if len(request.query_params) != len(request.query_params.multi_items()):
        raise HTTPException(400)


def _gone() -> Response:
    return refusal(404, "missing", "Nothing is at this address.", NO_STORE)


def _unsent() -> Response:
    return refusal(503, "unavailable", "The answer could not be sent.", NO_STORE)


def _unshown(problem: str | None) -> Response:
    assert problem is not None
    return refusal(*FILE_PROBLEMS[problem], problem, FILE_HEADERS)


@dataclass(frozen=True)
class LetterTarget:
    packs: Packs
    address: str
    where: str


class BodyLimit:
    # Runs behind the key check. FastAPI keeps a whole body in memory before it looks at it, so a long one is refused while it arrives.
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] not in TOKEN_WRITES:
            await self.app(scope, receive, send)
            return
        body = bytearray()
        more = True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > BODY_LIMIT:
                await refusal(413, "too_large", "The body is too long.", NO_STORE)(scope, receive, send)
                return
        unread: list[Message] = [{"type": "http.request", "body": bytes(body), "more_body": False}]

        async def read_again() -> Message:
            return unread.pop() if unread else await receive()

        await self.app(scope, read_again, send)


class OneUse[T]:
    def __init__(self, prefix: str, clock: Callable[[], float]) -> None:
        self.prefix = prefix
        self.clock = clock
        self.entries: dict[str, tuple[float, T]] = {}

    def issue(self, value: T) -> str:
        if len(self.entries) == OPENING_LIMIT:
            del self.entries[next(iter(self.entries))]
        code = self.prefix + token_hex(32)
        self.entries[code] = self.clock() + OPENING_TTL, value
        return code

    def take(self, code: str) -> T | None:
        entry = self.entries.pop(code, None)
        if entry is None or entry[0] <= self.clock():
            return None
        return entry[1]

    def drop_expired(self) -> None:
        now = self.clock()
        self.entries = {code: entry for code, entry in self.entries.items() if entry[0] > now}


class WriteDeniedError(Exception):
    def __init__(self, response: Response) -> None:
        self.response = response


class DashboardDoor:
    def __init__(
        self,
        stores: Stores,
        letters: Callable[[], InboxListing],
        worker: Executor,
        clock: Callable[[], float],
        *,
        limits_worker: ThreadPoolExecutor,
        file_worker: Executor,
        post_worker: Executor | None = None,
        inbox: Callable[[], OwnerInbox] | None = None,
        answers: OwnerAnswers | None = None,
        notices: PostNotices | None = None,
    ) -> None:
        self.stores = stores
        self.letters = letters
        self.inbox = inbox
        self._cached_letter_parts = lru_cache(maxsize=4096)(self._read_letter_parts)
        self.worker = worker
        self.file_worker = file_worker
        self.post_worker = post_worker
        self.answers = answers
        self.notices = notices
        self.clock = clock
        self.key = f"dv-{token_hex(32)}"
        self.codes = OneUse[str]("dc-", clock)
        self.boxes = OneUse[Response]("dt-", clock)
        self.outside_boxes = OneUse[tuple[str, Response]]("dt-", clock)
        # Tickets of token calls on the service's own address. Those of another address do not open here.
        self.token_boxes = OneUse[tuple[str, Response]]("dt-", clock)
        self.tokens = TokenStore(stores.home)
        self.token_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dashboard-tokens")
        self.pending: asyncio.Future[Response] | None = None
        self.limits_worker = limits_worker
        self.limits_stopping = False
        self.limits_pending = False
        self.limits_expires = clock()
        self.limits_read_at: datetime | None = None
        self.subscriptions: list[BrowserSubscription] | None = None
        self.limits_failed = False

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/dashboard", self.page, methods=["GET"], response_class=Response, **_api.PAGE)
        app.add_api_route("/dashboard/code", self.grant, methods=["POST"], include_in_schema=False)
        app.add_api_route(KEY_ROUTE, self.exchange, methods=["POST"], include_in_schema=False)
        app.add_api_route("/dashboard/view", self.view, methods=["GET"], response_class=Response, **_api.VIEW)
        app.add_api_route("/dashboard/limits", self.limits, methods=["GET"], response_class=Response, **_api.LIMITS)
        app.add_api_route("/dashboard/file", self.file, methods=["GET"], response_class=Response, dependencies=[Depends(_one_value)], **_api.FILE)
        app.add_api_route("/dashboard/letter", self.letter, methods=["GET"], response_class=Response, dependencies=[Depends(_one_value)], **_api.LETTER)
        app.add_api_route(DIAGRAM_ROUTE, self.diagram, methods=["POST"], response_class=Response, **_api.DIAGRAM)
        app.add_api_route(BOX_ROUTE, self.box, methods=["GET"], response_class=Response, dependencies=[Depends(_one_value)], **_api.BOX)
        app.add_api_route(PIN_ROUTE, self.pin, methods=["POST"], status_code=204, response_class=Response, **_api.PIN)
        app.add_api_route(ANSWER_ROUTE, self.answer, methods=["POST"], status_code=204, response_class=Response, **_api.ANSWER)
        app.add_api_route(KEEP_ROUTE, self.keep, methods=["POST"], status_code=204, response_class=Response, **_api.KEEP)
        app.add_api_route(LETTER_CHANGE_ROUTE, self.change, methods=["POST"], response_class=Response, **_api.LETTER_CHANGE)

    async def limits(self) -> Response:
        if not self.limits_stopping and not self.limits_pending and self.clock() >= self.limits_expires:
            pending = asyncio.get_running_loop().run_in_executor(self.limits_worker, self.read_limits)
            self.limits_pending = True
            pending.add_done_callback(self.finish_limits)
        if self.limits_pending:
            return Response(status_code=202, headers=NO_STORE)
        reading = DashboardLimits(read_at=self.limits_read_at, subscriptions=self.subscriptions, failed=self.limits_failed)
        return JSONResponse(
            reading.model_dump(mode="json"),
            headers=NO_STORE | {"X-Content-Type-Options": "nosniff"},
        )

    def stop_limits(self) -> None:
        if not self.limits_stopping:
            self.limits_stopping = True
            self.limits_worker.shutdown(wait=False, cancel_futures=True)

    def check_limits_progress(self, _account: str) -> None:
        if self.limits_stopping:
            raise CancelledError()

    def read_limits(self) -> list[BrowserSubscription]:
        reading = LimitsReport(self.stores.home, progress=self.check_limits_progress).read()
        return browser_limits(reading.data, datetime.now(UTC), grouped=True)

    def finish_limits(self, pending: asyncio.Future[list[BrowserSubscription]]) -> None:
        try:
            self.subscriptions = pending.result()
        except (Exception, asyncio.CancelledError):
            self.limits_failed = True
        else:
            self.limits_read_at = datetime.now(UTC)
            self.limits_failed = False
        self.limits_expires = self.clock() + LIMITS_TTL
        self.limits_pending = False

    async def grant(self) -> JSONResponse:
        code = self.codes.issue(self.key)
        return JSONResponse({"code": code}, headers=NO_STORE)

    async def exchange(self, request: Request) -> Response:
        key = self.codes.take(request.headers["authorization"].removeprefix("Bearer "))
        if key is None:
            return Response(status_code=403, headers=NO_STORE)
        return JSONResponse({"key": key}, headers=NO_STORE)

    async def page(self, request: Request) -> HTMLResponse:
        nonce = token_hex(16)
        outside = getattr(request.state, "dashboard_outside", False)
        box_source = "'self'" if outside else f"http://{request.headers['host']}{BOX_ROUTE}"
        policy = (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
            f"base-uri 'none'; frame-ancestors 'none'; form-action 'none'; img-src data: blob: {box_source}; media-src blob:; "
            f"frame-src {box_source}"
        )
        page = PAGE.replace("{nonce}", nonce).replace("{outside}", "true" if outside else "false")
        return HTMLResponse(page, headers=NO_STORE | {"Content-Security-Policy": policy, "Referrer-Policy": "no-referrer"})

    async def diagram(self, request: Request) -> Response:
        nonce = token_hex(16)
        library = ASSETS.joinpath("mermaid.min.js").read_text("utf-8")  # file-ok: Legion's own package
        script = ASSETS.joinpath("mermaid-frame.js").read_text("utf-8")  # file-ok: Legion's own package
        script = script.replace("DIAGRAM_COLORS", json.dumps(DASHBOARD_COLORS))
        policy = f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox allow-scripts"
        style = '*{box-sizing:border-box}body{margin:0;font:14px/1.45 "Segoe UI",system-ui,sans-serif;overflow-wrap:anywhere;color-scheme:dark}body>div{position:fixed;visibility:hidden;width:100%}'
        page = HTMLResponse(
            f'<!doctype html><meta charset="utf-8"><style>{style}</style><body><script nonce="{nonce}">{library}\n{script}</script>',
            headers=BOX_HEADERS | {"Content-Security-Policy": policy, "Connection-Allowlist": "()"},
        )
        ticket = self.issue_box(request, page)
        return JSONResponse({"box": ticket}, headers=FILE_HEADERS)

    def issue_box(self, request: Request, page: Response) -> str:
        if getattr(request.state, "dashboard_outside", False):
            boxes = self.token_boxes if request.state.dashboard_own else self.outside_boxes
            return boxes.issue((request.state.dashboard_revision, page))
        return self.boxes.issue(page)

    async def box(self, request: Request, query: Annotated[BoxQuery, Query()]) -> Response:
        outside = getattr(request.state, "dashboard_outside", False)
        if not outside and (page := self.boxes.take(query.page)) is not None:
            return page
        if (issued := (self.outside_boxes if outside else self.token_boxes).take(query.page)) is not None:
            revision, page = issued
            try:
                views = await asyncio.get_running_loop().run_in_executor(self.token_worker, self.tokens.list)
                if any(view.revision == revision for view in views):
                    return page
            except TokenStoreError:
                pass
        # The frame shows this for a used or late address. A plain text answer would be white on white there.
        return Response("Open the file again.", status_code=403, media_type="text/html", headers=FILE_HEADERS)

    async def view(self, request: Request, place: _api.Place = "") -> Response:
        self.boxes.drop_expired()
        self.outside_boxes.drop_expired()
        self.token_boxes.drop_expired()
        if self.pending is not None and not self.pending.done():
            # The tab tries on its next tick. No second read waits in the worker.
            return Response(status_code=202, headers=NO_STORE)
        started = self.clock()
        token = getattr(request.state, "dashboard_token", None)
        self.pending = asyncio.get_running_loop().run_in_executor(self.worker, self.render, place, token)
        response = await asyncio.shield(self.pending)
        response.headers["Dashboard-Read-Ms"] = str(round((self.clock() - started) * 1000))
        return response

    async def file(self, request: Request, query: Annotated[FileQuery, Query()]) -> Response:
        self.boxes.drop_expired()
        self.outside_boxes.drop_expired()
        self.token_boxes.drop_expired()
        document = document_address(query.place)
        address = (document[0], None, document[1]) if document else artifact_address(query.place)
        if letter := re.fullmatch(rf"letters/({LETTER_ID})/({PART_ID})", query.place):
            address = ("letters", letter[1], letter[2])
        if not address or not address[2]:
            return _gone()
        reading = await asyncio.get_running_loop().run_in_executor(self.file_worker, self.render_file, *address, query.download)
        if isinstance(reading, Response):
            if query.download and reading.status_code == 413:
                hint = (
                    "Save it from Inbox in the Legion menu."
                    if address[0] == "letters"
                    else "Get the committed file from the project's repository."
                    if address[1] is None
                    else "Get it from the artifact's folder on the Legion computer."
                )
                return refusal(413, "too_large", f"This file is too large to download here. {hint}", FILE_HEADERS)
            return reading
        content, media, scripts = reading
        headers = HTML_BOX_HEADERS if scripts else BOX_HEADERS
        page = Response(content, media_type=media, headers=headers)
        payload: dict[str, str | bool] = {"box": self.issue_box(request, page)}
        if media == "text/html" and not scripts:
            payload["scripts"] = False
        return JSONResponse(payload, headers=FILE_HEADERS)

    async def letter(self, query: Annotated[LetterQuery, Query()]) -> Response:
        return await asyncio.get_running_loop().run_in_executor(self.file_worker, self.render_letter, query.id)

    def render_letter(self, letter_id: str) -> Response:
        if self.inbox is None or not re.fullmatch(LETTER_ID, letter_id):
            return _gone()
        try:
            letter = self.inbox().letter(letter_id)
        except PostError as error:
            if error.code == "missing":
                return _gone()
            return refusal(503, "unavailable", _api.LETTER_FAILED, FILE_HEADERS)
        manifest = letter.manifest
        parts = sorted(manifest.parts, key=lambda part: (0, int(part.part_id)) if part.part_id.isdecimal() else (1, part.part_id))
        files = [file_row(part.display_name, part.size, f"letters/{letter_id}/{part.part_id}") for part in parts]
        result = {"text": manifest.text.replace("\r\n", "\n"), "files": files}
        with suppress(UnknownDashboardPageError, OSError, ValueError):
            if target := self.letter_target(letter):
                saved = target.packs.find(letter_pack_id(letter.envelope)) is not None
                result["keep"] = LetterKeep(address=target.address, where=target.where, saved=saved).model_dump()
        return JSONResponse(result, headers=FILE_HEADERS)

    def letter_target(self, letter: Letter) -> LetterTarget | None:
        owner = letter_home(letter.envelope)
        if not letter.manifest.parts or owner is None:
            return None
        packs = DashboardReader(self.stores, self.letters).packs_of(owner)
        project = letter.envelope.destination.repository
        where = f"in the project {project.name}" if project else f"with {self.stores.guardians.guardian_name(owner.removeprefix('guardian:'))}"
        return LetterTarget(packs, f"{owner}/artifacts/{letter_pack_id(letter.envelope)}", where)

    async def keep(self, request: Request, body: Annotated[LetterQuery, Body(**_api.KEEP_BODY)]) -> Response:
        if self.post_worker is None:
            return refusal(503, "unavailable", _api.LETTER_FAILED, NO_STORE)
        return await asyncio.get_running_loop().run_in_executor(self.post_worker, self.save_letter, body.id, self.write_token(request))

    def save_letter(self, letter_id: str, token: str | None) -> Response:
        if self.inbox is None or not re.fullmatch(LETTER_ID, letter_id):
            return _gone()
        try:
            inbox = self.inbox()
            letter = inbox.letter(letter_id)
            if (target := self.letter_target(letter)) is None:
                return _gone()

            def copy(part_id: str, path: Path) -> None:
                part = inbox.attachment(letter_id, part_id)
                with part.stream as source:
                    chunks = iter(lambda: source.read(BLOCK_BYTES), b"")

                    def write(output: IO[bytes]) -> None:
                        for chunk in part.part.checked_chunks(chunks):
                            output.write(chunk)

                    _files.write_stream(path, write)

            keep_letter(target.packs, letter, self.stores.guardians.guardian_name, copy, partial(inbox.letter, letter_id), authorize=partial(self.require_write_token, token))
        except WriteDeniedError as error:
            return error.response
        except (UnknownDashboardPageError, PackNotFoundError):
            return _gone()
        except PackFileTooLargeError as error:
            return refusal(413, "too_large", str(error), NO_STORE)
        except PostError as error:
            return _gone() if error.code == "missing" else refusal(503, "unavailable", READ_FAILED, NO_STORE)
        except OSError as error:
            storage = storage_error(error)
            if storage.code == "full":
                return refusal(507, "full", str(storage), NO_STORE)
            return refusal(503, "unavailable", READ_FAILED, NO_STORE)
        except ValueError as error:
            return refusal(409, "conflict", str(error), NO_STORE)
        return Response(status_code=204, headers=NO_STORE)

    async def change(self, request: Request, body: Annotated[LetterChange, Body(**_api.LETTER_CHANGE_BODY)]) -> Response:
        if self.post_worker is None:
            return refusal(503, "unavailable", "Post storage is unavailable", NO_STORE)
        return await asyncio.get_running_loop().run_in_executor(self.post_worker, self.change_inbox, body, self.write_token(request))

    def change_inbox(self, body: LetterChange, token: str | None) -> Response:
        if self.inbox is None or self.notices is None:
            return refusal(503, "unavailable", "Post storage is unavailable", NO_STORE)
        guardians = self.stores.guardians
        selection = InboxSelection(letter_id=body.id, revision=body.revision)
        try:
            result = change_letter(self.inbox(), guardians, self.notices, selection, body.action, body.guardian, confirm=partial(self.require_write_token, token))
        except WriteDeniedError as error:
            return error.response
        except PostError as error:
            return refusal(POST_STATUSES[error.code], error.code, str(error), NO_STORE)
        detail = change_message(body.action, body.guardian, result, guardian_names(guardians))
        if result.changed:
            headers = NO_STORE | {"Legion-Letter-Revision": result.revision} if result.revision else NO_STORE
            return JSONResponse({"detail": detail}, headers=headers)
        if result.current is None:
            return refusal(404, "missing", detail, NO_STORE)
        return refusal(409, "conflict", detail, NO_STORE | {"Legion-Letter-Revision": result.current.revision})

    async def pin(self, request: Request, body: Annotated[PinBody, Body(**_api.PIN_BODY)]) -> Response:
        address = artifact_address(body.place)
        if not address or not address[1] or address[2]:
            return refusal(400, "invalid", "The place does not name an artifact.", NO_STORE)
        owner, pack, _ = address
        return await asyncio.get_running_loop().run_in_executor(self.file_worker, self.save_pin, owner, pack, body.pinned, self.write_token(request))

    def save_pin(self, owner: str, pack: str, pinned: bool, token: str | None) -> Response:
        try:
            DashboardReader(self.stores, self.letters).packs_of(owner).change(pack, confirm=partial(self.require_write_token, token), pinned=pinned)
        except WriteDeniedError as error:
            return error.response
        except (UnknownDashboardPageError, PackNotFoundError, FileNotFoundError):
            return _gone()
        except (OSError, ValueError):
            return refusal(409, "conflict", "The pin could not be saved.", NO_STORE)
        return Response(status_code=204, headers=NO_STORE)

    def check_token(self, text: str) -> TokenGrant | Response:
        try:
            return self.tokens.check(text)
        except TokenRejectedError:
            return refusal(401, "unauthorized", "Use a dashboard token that is still valid.", NO_STORE)
        except TokenStoreError:
            return refusal(503, "unavailable", "Saved tokens cannot be read.", NO_STORE | TOKEN_UNAVAILABLE)

    async def answer(self, request: Request, body: Annotated[AnswerBody, Body(**_api.ANSWER_BODY)]) -> Response:
        if self.post_worker is None:
            return _unsent()
        return await asyncio.get_running_loop().run_in_executor(self.post_worker, self.send_answer, body.need, body.answer, body.confirmed.timestamp(), self.write_token(request))

    @staticmethod
    def write_token(request: Request) -> str | None:
        return request.headers["authorization"].removeprefix("Bearer ") if getattr(request.state, "dashboard_outside", False) else None

    def check_write_token(self, token: str | None) -> Response | None:
        if token is not None:
            grant = self.check_token(token)
            if isinstance(grant, Response):
                return grant
            if grant.right != "read and answer":
                return refusal(403, "forbidden", "This token can only read.", NO_STORE)
        return None

    def require_write_token(self, token: str | None) -> None:
        if denied := self.check_write_token(token):
            raise WriteDeniedError(denied)

    def send_answer(self, identifier: str, number: int, confirmed: float, token: str | None) -> Response:
        if self.answers is None or not self.answers.index.available:
            return _unsent()
        try:
            need = DashboardReader(self.stores, self.letters).question(identifier)
            if need is None:
                return _gone()
            if number >= len(need.answers):
                return refusal(400, "invalid", "The question has no answer with this number.", NO_STORE)
            answer = need.answers[number]
            if denied := self.check_write_token(token):
                return denied
            sent = self.answers.send(need, answer, shown=confirmed)
        except (OSError, OverflowError, ValueError) as error:
            return _gone() if isinstance(error, PostError) and error.code == "missing" else _unsent()
        if sent.answer != answer:
            return refusal(409, "conflict", f"Another answer was sent first. Nothing more was sent. ✓ {sent.answer}", NO_STORE)
        return Response(status_code=204, headers=NO_STORE)

    def read_letter_file(self, letter_id: str, part_id: str, *, download: bool) -> Response | tuple[str, bytes, bool]:
        if self.inbox is None:
            return _gone()
        letter, attachment = self.inbox().letter_attachment(letter_id, part_id)
        name = attachment.part.display_name
        with attachment.stream as source:
            limit, oversized = size_limit(name, download=download)
            if attachment.part.size > limit:
                return _unshown(oversized)
            chunks = iter(lambda: source.read(BLOCK_BYTES), b"")
            data = b"".join(attachment.part.checked_chunks(chunks))
        return name, data, letter.envelope.source_channel is None

    def render_file(self, owner: str, pack: str | None, name: str, download: bool = False) -> Response | tuple[bytes, str, bool]:
        scripts = True
        try:
            reader = DashboardReader(self.stores, self.letters)
            if owner == "letters" and pack is not None:
                reading = self.read_letter_file(pack, name, download=download)
                if isinstance(reading, Response):
                    return reading
                name, data, scripts = reading
                problem = None
            elif pack is None:
                main = reader.project_of(owner)
                data, problem = list_documents(main).file(name).read(main, download=download)
            else:
                data, problem = reader.packs_of(owner).read(pack, name, download=download)
            if data is None:
                return _unshown(problem)
            if download:
                filename = quote(name.rsplit("/", 1)[-1], safe="")
                return Response(data, media_type="application/octet-stream", headers=FILE_HEADERS | {"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})
            kind, mime = file_kind(name), media_type(name)
            if pack is None and data.startswith(LFS_POINTER):
                name, kind, mime = "", "text", None
            if mime:
                return Response(data, media_type=mime, headers=FILE_HEADERS)
            if kind == "svg":
                return data, "image/svg+xml", False
            if kind == "page":
                value, _ = decode_text(data)
                return value.encode() + (HTML_BOX_ESCAPE if scripts else b""), "text/html", scripts
            text, problem = file_text(data)
        except (UnknownDashboardPageError, FileNotFoundError):
            return _gone()
        except PostError as error:
            return _gone() if error.code == "missing" else _unshown(READ_FAILED)
        except OSError:
            return _unshown(READ_FAILED)
        except UnicodeError:
            return _unshown(NOT_TEXT)
        if text is None:
            return _unshown(problem)
        return JSONResponse({"parts": file_parts(name, text, markdown=kind == "markdown")}, headers=FILE_HEADERS)

    def _read_letter_parts(self, letter_id: str) -> int:
        assert self.inbox is not None
        return len(self.inbox().letter(letter_id).manifest.parts)

    def _letter_file_count(self, letter_id: str) -> int:
        with suppress(PostError):
            return self._cached_letter_parts(letter_id)
        return 0

    def _show_letters(self, data: Dashboard, display: dict, show_list: bool) -> None:
        if show_list:
            display["letters"] = {"read_failed": True}
        if self.inbox is None:
            return
        with suppress(PostError):
            inbox = self.inbox()
            display["letter_count"] = inbox.dashboard_count()
            for letter in data.letters or []:
                if files := self._letter_file_count(letter.id):
                    display["work"].setdefault("letter:" + letter.id, {})["file_count"] = files
            if show_list:
                rows, cut = inbox.dashboard_rows()
                display["letters"] = letter_rows(data, rows, self._letter_file_count, cut)

    def render(self, place: str = "", token: TokenGrant | None = None) -> Response:
        show_letters = place == "letters"
        if show_letters:
            place = ""
        if (address := artifact_address(place)) and address[1]:
            place = f"{address[0]}/artifacts"
        elif document := document_address(place):
            place = f"{document[0]}/documents"
        report = DashboardReport(self.stores, self.letters)
        try:
            reading = report.read(place=place)
        except ReportError as error:
            if isinstance(error.__cause__, UnknownDashboardPageError):
                return _gone()
            return refusal(500, "failed", "Legion could not read the dashboard.", NO_STORE)
        data = reading.data.model_dump(
            mode="json",
            by_alias=True,
            exclude_none=True,
            exclude={"project": {"letters": True, "roadmap": {"problems"}, "backlog_items": True}, "letters": {"__all__": {"start", "more"}}, "problems": True},
        )
        data["problems"] = [problem.model_dump(mode="json", exclude_none=True) for problem in reading.data.work_problems]
        answer = Answer(ok=True, data=data, warnings=reading.warnings)
        repairs = {"ids": sorted(guardian_repair_ids(reading.data)), "mark": GUARDIAN_REPAIR_MARK, "detail": GUARDIAN_REPAIR_DETAIL}
        display = {"known": reading.data.known, "work": browser_work(reading.data), "guardian_repairs": repairs, "quiet": sorted(quiet_ids(reading.data))}
        display["overview"] = browser_overview(WorkCells(reading.data))
        self._show_letters(reading.data, display, show_letters)
        answers: dict[str, dict[str, str]] | None = None
        if self.answers is not None:
            with suppress(PostError):  # Needs you is still available when Post is stopped.
                sent = self.answers.sent(need.id for need in reading.data.needs if need.answers)
                answers = {need.id: {"answer": reply.answer, "state": reply.state} for need in reading.data.needs if (reply := sent.get(need.id)) and reply.current(need.confirmed.timestamp())}
        artifacts = artifact_rows(reading.data)
        if reading.data.artifact_owner:
            display["artifacts"] = {
                "owner": reading.data.artifact_owner,
                "rows": artifacts.packs,
                "count": artifacts.count,
                "problems": artifacts.problems,
                "read_failed": bool(artifacts.problems),
                "empty": "No artifacts yet.",
                "filters": [asdict(entry) for entry in artifacts.filters],
            }
        if reading.data.project_documents is not None:
            display["documents"] = document_rows(reading.data)
        if (details := reading.data.project) is not None:
            packs = packs_by_item(artifacts)
            project = project_display(details)
            words: dict[str, str | MarkdownText] = dict(details.opened_words)
            if (text := details.opened_words.get("text")) is not None:
                words["text"] = MarkdownText(text)
            today = reading.data.read_at.astimezone().date()
            goals = goals_page(details, project)
            backlog = backlog_page(details, today, packs=packs)
            preview = {}
            if opened := backlog_preview(details, today):
                preview = {
                    "id": opened.id,
                    "day": opened.day,
                    "sections": [{"label": label, "text": MarkdownText(text)} for label, text in opened.sections],
                    "error": opened.error,
                }
            display["project"] = {
                "goals_page": {
                    **vars(goals),
                    "preview": goal_preview(details, project, today),
                    "milestone": milestone_preview(details, today),
                    "requested": details.opened_work,
                    "problems": details.roadmap.problems if place.startswith(details.id + "/goals") else [],
                },
                "in_work": overview_work(details, project, goals, today),
                "backlog": {**vars(backlog), "preview": preview},
                "opened_words": words if not preview else {},
                "packs_by_item": packs,
            }
            if details.history is not None:
                opened = details.history.opened
                content = history_lines(opened.text) if opened and opened.text is not None else []
                rows = history_rows(details, today, artifacts.links, content)
                display["history"] = {
                    "rows": rows,
                    "filters": history_filters(rows),
                    "today": today.isoformat(),
                    "empty": HISTORY_EMPTY,
                    "badge": list_badge(len(details.history.items), details.history.problems),
                    "read_failed": bool(details.history.problems or (opened and opened.problem and not opened.missing)),
                    "unavailable": place if opened and opened.missing else None,
                    "failed": place if opened and opened.problem and not opened.missing else None,
                    "problem": opened.problem if opened and not opened.missing else None,
                    "opened": {
                        "address": place,
                        "lines": content,
                    }
                    if opened and not opened.problem
                    else None,
                }
        # Empty answers tell the page that Post can be read, so they are not left out.
        shown = {**cast(dict[str, JsonValue], _display_json(display)), "answers": answers}
        return JSONResponse(
            {**answer.model_dump(exclude_defaults=True, exclude_none=True), "display": shown, **({"token": asdict(token)} if token is not None else {})},
            headers=NO_STORE | {"X-Content-Type-Options": "nosniff"},
        )
