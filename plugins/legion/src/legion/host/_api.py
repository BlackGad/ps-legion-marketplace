# The words of the service description. Each constant below is passed to one route, so app.openapi() holds
# every address, field, answer and error. The service publishes none of it.
from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from pydantic.json_schema import models_json_schema

from legion.host import _api_models as models
from legion.host._program_data import ProgramMessage
from legion.reports._limits_view import DashboardLimits
from legion.services.post.channels import OwnerEmoji, Result

# Hand-built, reason: a piece of an OpenAPI document, whose shape the standard sets.
type Spec = dict[str, Any]

_GUIDE = """
Legion runs a service on your computer. This describes the two parts of it that you may call.

* **Dashboard**: what the dashboard page reads and sends.
* **Your program**: the addresses under `/channel`, for a program of your own that brings letters to your Guardians and delivers what they send back.

**Calls are real.** A letter you bring reaches a Guardian, a result you report settles an answer, and an answer to a question is sent in the owner's name. Try with a test channel first.

## Keys

Send a key as `Authorization: Bearer <key>`. Each key works only on its own group.

* **Program key** (`ps-...`): in Legion open Channels, choose Connect a channel, then your own program. Legion shows the key and the address once.
  A key that is not used within ten minutes stops working.
* **Dashboard token** (`lg-...`): in Legion open Authorization below Inbox and choose New token. Use it first within ten minutes.
  It works on the Legion computer's own address and through another address, such as your own tunnel or proxy.

The `Host` header must name the address you call. A program sends no `Origin` header.
On `/channel` only the service's own origin is accepted besides, for the Swagger page. Where a dashboard address says so, it needs `Origin`, as a browser sends it.

## A first program

The address is the one Legion showed with the key, for example `127.0.0.1:9090`.

1. Check the key and see the channel:

       curl -H "Authorization: Bearer $KEY" http://127.0.0.1:9090/channel

2. Bring a letter. `written_at` is the time now in seconds since 1970. Leave `topic` out when the channel's mode is `simple`.

       curl -H "Authorization: Bearer $KEY" http://127.0.0.1:9090/channel/letters \\
         -F 'metadata={"id":"hello-1","written_at":1777000000,"manifest":{"text":"Hello"}};type=application/json'

3. Follow events. Each one is the ID of a new entry. This call never ends, so read it line by line, or ask `/channel/entries` from time to time instead.

       curl -N -H "Authorization: Bearer $KEY" http://127.0.0.1:9090/channel/events

4. Fetch an entry:

       curl -H "Authorization: Bearer $KEY" http://127.0.0.1:9090/channel/entries/e43

5. Deliver it your way, then report the result:

       curl -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \\
         -d '{"status":"arrived","message_ids":["m812"]}' http://127.0.0.1:9090/channel/entries/e43/result

## Errors

Every error is `{"code": "...", "detail": "..."}` with a fitting status. Decide by the status and `code`. `detail` is for a person.
Two answers differ: a used or late ticket on `/dashboard/box` is a short HTML page, and a file range that cannot be served is an empty 416.
"""

_TAGS = [
    {"name": "Dashboard", "description": "Reads what Legion knows and sends answers. Key: a dashboard token."},
    {"name": "Your program", "description": "Letters in and messages out for a program of your own. Key: the program key. Calls are real: connect a separate test channel to try them."},
]

_SECURITY_SCHEMES = {
    "Dashboard": {
        "type": "http",
        "scheme": "bearer",
        "description": "A dashboard token, lg-..., from Authorization in Legion.",
    },
    "Your program": {"type": "http", "scheme": "bearer", "description": "The key of your program's channel, ps-..., from Channels in Legion."},
}

_DIGEST = "3a6eb0790f39ac87c94f3856b2dd2c5d110e6811602261a9a923d3bb23adc8b7"

# Meanings and examples of fields in models that other parts of Legion own.
_FIELDS: dict[str, dict[str, tuple[str, object]]] = {
    "OutsideReceipt": {
        "status": ("accepted: taken. dropped: ignored on purpose. changed: the topic or menu changed while you sent, so nothing was delivered. unread: nobody reads that topic.", "accepted"),
        "letter_id": ("ID of the letter, when one was made.", "letter-1"),
        "answer": ("Text to show to whoever wrote the message, when there is something to say.", "River is not open. Your message waits."),
    },
    "ProgramMessage": {
        "id": ("Your own ID of the message. The same ID and content again is recognised and not delivered twice.", "hello-1"),
        "topic": ("Topic ID from GET /channel. Leave it out in simple mode and for the part outside the topics.", "t7"),
        "sender": ("Who wrote it, when not the owner. Leave it out only for the owner. null means you do not know.", "Alex"),
        "forwarded": ("true for text passed on from somebody else.", False),
        "written_at": ("When it was written, in seconds since 1970. Not more than a minute ahead of now.", 1777000000),
        "answers": ("Your ID of the message that this one replies to.", "m812"),
        "edits": ("For a new version of a message: your ID of the original.", "hello-1"),
        "informational": ("true for a message that only informs, such as a sticker written as text.", False),
        "menu": ("The menu command that the user chose.", "status"),
        "manifest": ("The text and the list of files.", {"text": "Hello", "parts": []}),
    },
    "Manifest": {
        "text": ("Text of the message. May be empty when there are files.", "Hello"),
        "parts": ("The files that follow in the same form.", [{"part_id": "f1", "display_name": "page.png", "size": 4, "digest": _DIGEST}]),
    },
    "Part": {
        "part_id": ("Your name for the file. The form field that carries its bytes has the same name.", "f1"),
        "display_name": ("File name to show.", "page.png"),
        "size": ("Size in bytes.", 4),
        "type": ("Media type.", "image/png"),
        "voice": ("true for a recorded voice message.", False),
        "digest": ("SHA-256 of the bytes, in lower-case hex.", _DIGEST),
    },
    "OwnerEmoji": {
        "message": ("Your ID of the delivered message.", "m812"),
        "topic": ("Topic of that message, when its ID alone is not clear. null is the part outside the topics.", "t7"),
        "emoji": ("The emoji, or null to take it off.", "👍"),
        "writer": ("For a program of your own: leave it out.", None),
        "place": ("For a program of your own: leave it out.", None),
    },
    "Result": {
        "status": (
            "What happened. For a message: arrived, retry, unconfirmed (may have arrived) or failed. For a command or emoji: done, retry or failed.",
            "arrived",
        ),
        "message_ids": ("Your IDs of the messages you sent for it. Only for a message that arrived, may have arrived or failed.", ["m812"]),
        "retry_at": ("With retry: when to offer it again, in seconds since 1970. Without it Legion chooses.", 1777000060),
        "topic_id": ("With done on a topic_add command: your ID of the new topic.", "thread-12"),
        "reason": ("With failed: why.", "unsupported"),
    },
    "DashboardLimits": {
        "read_at": ("When the limits were last read. null before the first good reading.", "2026-05-04T10:15:00+00:00"),
        "subscriptions": ("One entry for each subscription. null before the first good reading.", []),
        "failed": ("true when the latest check failed. The entries are then from the earlier reading.", False),
    },
    "BrowserSubscription": {
        "name": ("Account whose reading this is.", "claude-a"),
        "tool": ("Tool of the account.", "claude"),
        "heading": ("Title to show.", "Claude · claude-a"),
        "icon": ("Sign of the tool, when there is one.", "claude"),
        "key": ("Stays the same between readings of one subscription.", "claude-claude-a"),
        "accounts": ("The accounts that share the subscription.", [{"name": "claude-a", "kind": "local"}]),
        "color": ("Colour of the subscription.", "#D9B26A"),
        "mates": ("Other accounts on the same subscription.", ["claude-b"]),
        "status": ("Short word about the account, when there is one.", "out"),
        "reason": ("Why the limits are not known.", "not signed in"),
        "windows": ("One line for each limit window.", [{"label": "5 hr", "text": "40% left", "percent": 40}]),
        "paid": ("Line about paid use, when there is any.", None),
        "blocked": ("Present while the subscription is used up.", None),
    },
    "LimitAccount": {
        "name": ("Account name.", "claude-a"),
        "kind": ("Where it runs: local, container or remote.", "local"),
    },
    "BrowserLimitLine": {
        "label": ("Name of the window.", "5 hr"),
        "text": ("What is left, in words.", "40% left"),
        "percent": ("Percent left, when known.", 40),
        "role": ("How to colour the line.", "muted"),
        "reset_at": ("When the window starts again.", "2026-05-04T15:00:00+00:00"),
        "reset": ("The same as a clock time.", "15:00"),
        "reset_note": ("Words about the reset.", "resets in 2 hrs"),
    },
    "BlockedReset": {
        "reset_at": ("When the subscription can be used again.", "2026-05-04T15:00:00+00:00"),
        "out": ("Word to show.", "out"),
        "role": ("How to colour it.", "empty"),
        "until": ("The time in words.", "until 15:00"),
    },
}

_FAILURES = {
    # code: (cause and what to do, example words)
    "invalid": ("A field is missing or wrong. Send what this address describes.", "Send the fields that this address describes."),
    "unauthorized": ("The key or token is missing, unknown, replaced or withdrawn. Use a current one.", "Use a dashboard token that is still valid."),
    "forbidden": ("This key may not do this, or the Host or Origin header is not accepted. Check the address, the headers and what the key may do.", "This call is not accepted from here."),
    "missing": ("Nothing is at this address any more. Read the list again.", "Nothing is at this address."),
    "conflict": ("Something else happened first. Read again before you repeat.", "The pin could not be saved."),
    "too_large": ("The file is too large to show. Open it on the computer.", "This text is too large to show here."),
    "not_text": ("The file is not readable text. Open it on the computer.", "This file is not readable text."),
    "rate": ("Too many messages in a minute. Wait, then send again.", "Wait before sending more messages"),
    "backlog": ("Too many messages wait in that topic. Wait until some are handled.", "Wait for existing messages to be handled"),
    "failed": ("Legion could not read what it keeps. Try again, and check Legion's status if it goes on.", "Legion could not read the dashboard."),
    "unavailable": ("A part of Legion cannot be used right now. Try again later.", "Post storage is unavailable"),
    "full": ("The disk is full. Free some space, then send again.", "Post storage is full"),
}


def _errors(statuses: dict[int, tuple[str, ...]], causes: dict[int, str] | None = None) -> dict[int | str, Spec]:
    answers: dict[int | str, Spec] = {}
    for status, codes in sorted(statuses.items()):
        cause = (causes or {}).get(status) or " ".join(f"`{code}`: {_FAILURES[code][0]}" for code in codes)
        examples = {code: {"value": {"code": code, "detail": _FAILURES[code][1]}} for code in codes}
        answers[status] = {"model": models.ErrorBody, "description": cause, "content": {"application/json": {"examples": examples}}}
    return answers


def _json(description: str, example: object, model: object = None) -> Spec:
    return {**({"model": model} if model else {}), "description": description, "content": {"application/json": {"example": example}}}


def _bytes(description: str, *media: str, example: str = "<the bytes>") -> Spec:
    return {"description": description, "content": {kind: {"schema": {"type": "string", "format": "binary"}, "example": example} for kind in media}}


def _empty(description: str) -> dict[str, str]:
    return {"description": description}


def _route(tag: str, key: list[dict[str, list[str]]], summary: str, description: str, responses: dict[int | str, Any], **extra: Any) -> Spec:
    return {"tags": [tag], "summary": summary, "description": description, "responses": responses, "openapi_extra": {"security": key, **extra}}


def _dashboard(summary: str, description: str, responses: dict[int | str, Any], *, token: bool = True, **extra: Any) -> Spec:
    return _route("Dashboard", [{"Dashboard": []}] if token else [], summary, description, responses, **extra)


def _program(summary: str, description: str, responses: dict[int | str, Any], *, codes: dict[int, tuple[str, ...]] | None = None, **extra: Any) -> Spec:
    statuses = {401: ("unauthorized",), 403: ("forbidden",), 503: ("unavailable",)} | (codes or {})
    responses = responses | _errors(statuses)
    return _route("Your program", [{"Your program": []}], summary, description, responses, **extra)


def _body(description: str, media: str, schema: Spec, example: object, **content: Any) -> Spec:
    return {"required": True, "description": description, "content": {media: {"schema": schema, "example": example, **content}}}


def _ref(name: str) -> dict[str, str]:
    return {"$ref": f"#/components/schemas/{name}"}


# Dashboard.

_TOKEN_ERRORS: dict[int, tuple[str, ...]] = {401: ("unauthorized",), 403: ("forbidden",), 503: ("unavailable",)}
_TICKET = {"box": "dt-<64 hex characters>"}
_NEEDS_ORIGIN = " Send an `Origin` header equal to `http://` or `https://` plus your `Host`, as a browser does."

PAGE = _dashboard(
    "Open the dashboard page",
    "The page itself, one HTML file that holds none of your data. Open it in a browser; through another address it asks for a dashboard token. It needs no key.",
    {200: _bytes("The page.", "text/html", example="<!doctype html>..."), **_errors({403: ("forbidden",)})},
    token=False,
)
VIEW = _dashboard(
    "Read what the dashboard shows",
    "Everything the page shows for one place. Call it again every few seconds to stay current; the header `Dashboard-Read-Ms` says how long the reading took.",
    {
        200: _json("What Legion knows now.", {"ok": True, "data": {"needs": []}, "display": {"answers": {}}}, models.View),
        202: _empty("An earlier reading still runs. Ask again shortly."),
        **_errors(_TOKEN_ERRORS | {400: ("invalid",), 404: ("missing",), 500: ("failed",)}),
    },
)
LIMITS = _dashboard(
    "Read what is left on your accounts",
    "Usage limits of each subscription. Legion checks them when asked and keeps the answer for five minutes.",
    {
        200: _json("The last reading.", {"read_at": "2026-05-04T10:15:00+00:00", "subscriptions": [], "failed": False}, DashboardLimits),
        202: _empty("The check still runs. Ask again in a second."),
        **_errors(_TOKEN_ERRORS),
    },
)
FILE = _dashboard(
    "Read one file",
    "One file of a document page or an artifact, by the address that the view lists. Text comes in parts, pictures and sound come as they are, HTML and SVG come as a ticket for the closed box.",
    {
        200: {
            "description": "Text: the parts. HTML or SVG: a ticket for /dashboard/box. A picture, sound or video: the file itself, with its media type.",
            "content": {
                "application/json": {
                    "schema": {"anyOf": [_ref("FileText"), _ref("Ticket")]},
                    "examples": {"text": {"value": {"parts": [{"kind": "text", "text": "Release notes"}]}}, "page": {"value": _TICKET}},
                },
                **_bytes("", "image/*", "audio/*", "video/*")["content"],
            },
        },
        **_errors(
            _TOKEN_ERRORS | {400: ("invalid",), 404: ("missing",), 413: ("too_large",), 415: ("not_text",)}, {503: "`unavailable`: The file, or the saved tokens, could not be read. Try again."}
        ),
    },
)
DIAGRAM = _dashboard(
    "Make a box that draws diagrams",
    "A ticket for a closed box that draws Mermaid diagrams. The diagram text goes from the page into the box, not to the service." + _NEEDS_ORIGIN,
    {200: _json("The ticket.", _TICKET, models.Ticket), **_errors(_TOKEN_ERRORS)},
)
BOX = _dashboard(
    "Open a closed box",
    "Shows an HTML file, an SVG picture or the diagram drawer apart from the dashboard, for use as a frame or picture address. The ticket is the key: send no `Authorization`. "
    "It works once, for the page that asked, so Swagger has no Try it out here.",
    {
        200: _bytes("What the ticket names.", "text/html", "image/svg+xml", example="<!doctype html>..."),
        **_errors({400: ("invalid",)}),
        403: {
            "description": (
                "The ticket was used or is too old: ask for a new one. The answer is a short HTML page, because a frame shows it. "
                "A call with `Authorization` or from a foreign page gets the error form."
            ),
            "content": {
                "text/html": {"schema": {"type": "string"}, "example": "Open the file again."},
                "application/json": {"schema": _ref("ErrorBody"), "examples": {"forbidden": {"value": {"code": "forbidden", "detail": _FAILURES["forbidden"][1]}}}},
            },
        },
    },
    token=False,
)
PIN = _dashboard(
    "Put a star on an artifact",
    "Sets or removes the star. Only the dashboard page on the Legion computer can call it; a dashboard token cannot." + _NEEDS_ORIGIN,
    {204: _empty("Saved. Repeating it is fine."), **_errors({400: ("invalid",), 403: ("forbidden",), 404: ("missing",), 409: ("conflict",)})},
    token=False,
    requestBody={"description": "Which artifact, and whether it has the star, as JSON."},
)
ANSWER = _dashboard(
    "Answer a question",
    "Sends one of the prepared answers of a question, in the owner's name. The first answer counts. The token needs the right to read and answer." + _NEEDS_ORIGIN,
    {
        204: _empty("Sent, or the same answer was already sent."),
        **_errors(
            _TOKEN_ERRORS | {400: ("invalid",), 404: ("missing",), 409: ("conflict",)},
            {
                404: "`missing`: The question is gone or changed. Read the view again.",
                409: "`conflict`: Another answer was sent first. `detail` names it. Nothing more was sent.",
                503: "`unavailable`: Letters are stopped, the answer could not be saved or the saved tokens cannot be read. Check Legion's status.",
            },
        ),
    },
    requestBody={"description": "Which question, which button and what you saw, as JSON."},
)


def _sent(example: dict[str, object]) -> Spec:
    # The example of a body that FastAPI reads itself.
    return {"openapi_examples": {"one": {"value": example}}}


PIN_BODY = _sent({"place": "my-project/artifacts/release-notes", "pinned": True})
ANSWER_BODY = _sent({"need": "river:0123456789ab", "answer": 0, "confirmed": "2026-05-04T10:15:00+00:00"})

# Your program.

_ENTRY = {"id": "e43", "kind": "message", "topic": "t7"}
_FULL_ENTRY = _ENTRY | {"text": "The new page", "files": [{"id": "f1", "name": "page.png", "type": "image/png", "size": 48211}]}

STATE = _program(
    "Check the key and see the channel",
    "Your channel: its ID, mode, what may pass, its topics and menu. Call it when your program starts and after a command.",
    {
        200: _json(
            "The channel.",
            {"id": "quill", "mode": "simple", "capabilities": {"toLegion": ["text"], "fromLegion": ["text"], "modes": ["simple"]}, "topics": [{"id": "t7", "name": "releases"}]},
            models.ChannelState,
        )
    },
    codes={404: ("missing",)},
)
BRING = _program(
    "Bring a letter",
    (
        "Hands one message with all its files to Legion, as one multipart form. Call it for each message that your user writes. It reaches a Guardian. "
        "On a failure send the whole form again with the same `id`."
    ),
    {200: _json("What Legion did with it.", {"status": "accepted", "letter_id": "letter-1"})},
    codes={400: ("invalid",), 404: ("missing",), 409: ("conflict",), 429: ("rate", "backlog"), 507: ("full",)},
    requestBody=_body(
        "The first part is `metadata`, without a file name. After it comes one part for each file, named by its `part_id`, with a file name.",
        "multipart/form-data",
        {
            "type": "object",
            "required": ["metadata"],
            "properties": {
                "metadata": {
                    "$ref": "#/components/schemas/ProgramMessage",
                    "description": "The message as JSON.",
                    "examples": [{"id": "hello-1", "written_at": 1777000000, "manifest": {"text": "Hello"}}],
                }
            },
            "additionalProperties": {"type": "string", "format": "binary"},
        },
        {"metadata": {"id": "hello-1", "written_at": 1777000000, "manifest": {"text": "Hello"}}},
        encoding={"metadata": {"contentType": "application/json"}},
    ),
)
EMOJI = _program(
    "Bring the owner's emoji",
    "Your user put an emoji on a message of a Guardian, or took it off. It wakes nobody and approves nothing. The channel needs `emojis` under `toLegion`; a message Legion does not know is ignored.",
    {204: _empty("Noted or ignored.")},
    codes={400: ("invalid",), 404: ("missing",), 507: ("full",)},
    requestBody=_body("The emoji, as JSON.", "application/json", _ref("OwnerEmoji"), {"message": "m812", "emoji": "👍"}),
)
READY = _program(
    "List what waits for delivery",
    (
        "The entries that are ready for your program: messages, commands and emojis. Call it after a start or a lost connection, or from time to time. "
        "Message text and files are only in the single entry."
    ),
    {200: _json("The entries, possibly none.", [_ENTRY], list[models.Entry])},
    codes={507: ("full",)},
)
FETCH = _program(
    "Fetch one entry",
    "One entry with its text and the list of its files. From this call on a message counts as taken, so report its result.",
    {200: _json("The entry.", _FULL_ENTRY, models.Entry)},
    codes={507: ("full",)},
)
_RANGE = {
    "name": "Range",
    "in": "header",
    "required": False,
    "schema": {"type": "string"},
    "description": "One byte range, to continue a broken download.",
    "examples": {"rest": {"value": "bytes=1024-"}},
}
PROGRAM_FILE = _program(
    "Fetch one file of a message",
    "The bytes of one file, with its media type. Use `Range` to continue a broken download.",
    {
        200: _bytes("The whole file.", "*/*"),
        206: _bytes("The asked range.", "*/*"),
        416: _empty("The range cannot be served. The answer is empty, and `Content-Range` gives the size."),
    },
    codes={507: ("full",)},
    parameters=[_RANGE],
)
ZIP = _program(
    "Fetch the files of a message as one ZIP",
    "All files of a message, or those named with `file`. Each name starts with the file ID and its position. The ZIP is made while it is sent; if it breaks, fetch again or take the files one by one.",
    {200: _bytes("The ZIP.", "application/zip")},
    codes={507: ("full",)},
    parameters=[
        {
            "name": "file",
            "in": "query",
            "required": False,
            "schema": {"type": "array", "items": {"type": "string"}},
            "description": "ID of a file to include. Repeat it for several; leave it out for all.",
            "examples": {"two": {"value": ["f1", "f2"]}},
        }
    ],
)
RESULT = _program(
    "Report what happened",
    "Call it after you tried to deliver an entry. It settles the entry: a Guardian sees a failed or unconfirmed one. Without a result the entry is offered again.",
    {204: _empty("Noted. A repeat is fine.")},
    codes={400: ("invalid",), 507: ("full",)},
    requestBody=_body("The result, as JSON.", "application/json", _ref("Result"), {"status": "arrived", "message_ids": ["m812"]}),
)
EVENTS = _program(
    "Follow new entries",
    (
        "Optional: keep the connection open and get the ID of each new entry at once. "
        "**This call never ends**, so do not run it from a page that waits for the answer: Swagger has no Try it out here. After a break, call it again and read `/channel/entries`."
    ),
    {
        200: {
            "description": "A server-sent event stream. Each `data` line is one entry ID as a JSON string. The stream ends only when the service stops or the key is replaced.",
            "content": {"text/event-stream": {"schema": {"type": "string"}, "example": 'data: "e43"\n\n'}},
        }
    },
)

# Path fields, by name.
_PATH_FIELDS = {
    "entry": ("ID of the entry.", "e43"),
    "part": ("ID of the file within the message.", "f1"),
}


def describe(app: FastAPI, version: str) -> None:
    def openapi() -> Spec:
        schema = get_openapi(title="Legion", version=version, description=_GUIDE, routes=app.routes, tags=_TAGS)
        components = schema.setdefault("components", {})
        schemas = components.setdefault("schemas", {})
        # Models that a route names only by reference.
        _, named = models_json_schema(
            [(model, "validation") for model in (ProgramMessage, OwnerEmoji, Result, models.FileText, models.Ticket, models.ErrorBody)],
            ref_template="#/components/schemas/{model}",
        )
        for name, value in named["$defs"].items():
            schemas.setdefault(name, value)
        for name, texts in _FIELDS.items():
            for field, (description, example) in texts.items():
                schemas.get(name, {}).get("properties", {}).get(field, {}).update(description=description, examples=[example])
        components["securitySchemes"] = _SECURITY_SCHEMES
        for path in schema["paths"].values():
            for operation in path.values():
                # A wrong field is a 400 in the one error form, which each route declares itself.
                operation["responses"].pop("422", None)
                for parameter in operation.get("parameters", []):
                    if parameter["in"] == "path":
                        parameter["description"], example = _PATH_FIELDS[parameter["name"]]
                        parameter["examples"] = {"one": {"value": example}}
        for name in ("HTTPValidationError", "ValidationError"):
            schemas.pop(name, None)
        return schema

    app.openapi = openapi
