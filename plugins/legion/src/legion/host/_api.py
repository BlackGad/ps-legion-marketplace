# The words of the service description. Each constant below is passed to one route, so app.openapi() holds
# every address, field, answer and error. The service publishes none of it.
from typing import Annotated, Any

from fastapi import FastAPI, Path, Query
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

* **Your program**: the addresses under `/channel`, for a program of your own that brings letters to your Guardians and delivers what they send back.
* **Dashboard**: what the dashboard page reads and sends.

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

A **Guardian** is an AI assistant that Legion runs for you; it is who receives your program's letters.
An **entry** is one piece of work that Legion hands your program to carry out, such as a message to deliver.

Set up first, in Legion on its computer:

* Open Channels, choose `Connect a channel`, then `Own program`, type a name and connect. Keep what is preset: simple mode, text and files to Legion, and text back.
  Legion shows the key and waits for your program.
* Make the call of step 1. Legion then shows `Connected` and asks `What is it for?`. Choose `Talk with a Guardian` and pick the Guardian.
  If you left that for later: open the channel, then `all messages` under `Used for`, then `Purpose`.
  Until a Guardian is chosen, nobody reads the channel and a letter is answered with `unread`.

The commands are for a Unix-like shell; on Windows run them in Git Bash, as PowerShell quotes differently. The address is an example; use the one Legion showed with the key.

1. Check the key and see the channel:

       curl -H "Authorization: Bearer $KEY" \\
         http://127.0.0.1:9090/channel

2. Bring a letter. Each new letter needs a new `id` and `written_at`, the time now in seconds since 1970. Leave `topic` out when the channel's mode is `simple`.

       NOW=$(date +%s)
       LETTER="{\\"id\\":\\"hello-$NOW\\",\\"written_at\\":$NOW,
         \\"manifest\\":{\\"text\\":\\"Hello\\"}}"
       curl -H "Authorization: Bearer $KEY" \\
         -F "metadata=$LETTER;type=application/json" \\
         http://127.0.0.1:9090/channel/letters

   Read `status` in the answer: `accepted` means the Guardian has the letter. With `changed` or `unread` nothing was delivered.
   To repeat a letter that got no answer, send the same `id` and the same `written_at` again.

   A file goes with its size in bytes and its SHA-256, in a form part named like its `part_id`. On macOS write `shasum -a 256` for `sha256sum`.

       printf 'Hello from a file\\n' > notes.txt
       NOW=$(date +%s)
       SIZE=$(wc -c < notes.txt | tr -d ' ')
       DIGEST=$(sha256sum notes.txt | cut -d ' ' -f 1)
       LETTER="{\\"id\\":\\"notes-$NOW\\",\\"written_at\\":$NOW,
         \\"manifest\\":{\\"text\\":\\"My notes\\",\\"parts\\":[{\\"part_id\\":\\"f1\\",
         \\"display_name\\":\\"notes.txt\\",\\"size\\":$SIZE,\\"digest\\":\\"$DIGEST\\"}]}}"
       curl -H "Authorization: Bearer $KEY" \\
         -F "metadata=$LETTER;type=application/json" \\
         -F "f1=@notes.txt" \\
         http://127.0.0.1:9090/channel/letters

3. A reply is a separate message from the Guardian. It arrives as an entry and may never come.
   To try a delivery without waiting for one, choose `Send a test message` on the channel's page.

4. Find what waits for delivery. Take the `id` of an entry and set `ENTRY` to it:

       curl -H "Authorization: Bearer $KEY" \\
         http://127.0.0.1:9090/channel/entries

   To hear of new entries at once, follow events instead. Each line `data: "..."` holds an entry ID. This call never ends.

       curl -N -H "Authorization: Bearer $KEY" \\
         http://127.0.0.1:9090/channel/events

5. Fetch the entry and look at its `kind`:

       curl -H "Authorization: Bearer $KEY" \\
         http://127.0.0.1:9090/channel/entries/$ENTRY

6. Deliver it your way, then report the result. For a `message` set `SENT` to the ID that your provider gave to the message you sent:

       curl -H "Authorization: Bearer $KEY" \\
         -H "Content-Type: application/json" \\
         -d '{"status":"arrived","message_ids":["'$SENT'"]}' \\
         http://127.0.0.1:9090/channel/entries/$ENTRY/result

   For a `command` or a `reaction` that you carried out, send `{"status":"done"}`.

## A first look at the dashboard

Make a token with the right to read and answer, and set `TOKEN` to it. The commands are for the same shell as above.

1. Read the overview:

       curl -H "Authorization: Bearer $TOKEN" \\
         http://127.0.0.1:9090/dashboard/view

2. Answer a question. Each entry of `data.needs` that has `answers` has an `id` and a `confirmed` time: set `NEED` and `CONFIRMED` to them. `answer` counts the answers from 0.
   **The answer is sent in your name.** An answer is a write, so it names its `Origin`: the address you call.

       curl -H "Authorization: Bearer $TOKEN" \\
         -H "Origin: http://127.0.0.1:9090" \\
         -H "Content-Type: application/json" \\
         -d '{"need":"'$NEED'","answer":0,"confirmed":"'$CONFIRMED'"}' \\
         http://127.0.0.1:9090/dashboard/answer

## Errors

Every error answer described here is `{"code": "...", "detail": "..."}` with a fitting status. Decide by the status and `code`. `detail` is for a person.
Two answers differ: a used or late ticket on `/dashboard/box` is a short HTML page, and a file range that cannot be served is an empty 416.

Repeat the same call later after 429, 500, 503, 507 or a lost connection. After 400, 401, 403, 404, 409, 413 or 415 the same call fails again: change what the error names first.
"""

_TAGS = [
    {"name": "Dashboard", "description": "Reads what Legion knows. With the answer right it can also send answers, change letters and pin artifacts. Key: a dashboard token."},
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

_LETTER_ID = "hello-1"
_LETTER = {"id": _LETTER_ID, "written_at": 1777000000, "manifest": {"text": "Hello"}}
EntryId = Annotated[str, Path(description="ID of the entry.", examples=[models.SAMPLE_ENTRY])]
PartId = Annotated[str, Path(description="ID of the file within the message.", examples=[models.SAMPLE_PART])]
Place = Annotated[
    str,
    Query(
        description="What to read: nothing for the overview; letters for the Letters page; a project ID; or `<project ID>/artifacts`, `/documents`, `/goals`, `/backlog` or `/history`.",
        examples=[f"{models.SAMPLE_PROJECT}/artifacts"],
    ),
]

_DIGEST = "3a6eb0790f39ac87c94f3856b2dd2c5d110e6811602261a9a923d3bb23adc8b7"

# Meanings and examples of fields in models that other parts of Legion own.
_FIELDS: dict[str, dict[str, tuple[str, object]]] = {
    "OutsideReceipt": {
        "status": ("accepted: taken. dropped: ignored on purpose. changed: the topic or menu changed while you sent, so nothing was delivered. unread: nobody reads that topic.", "accepted"),
        "letter_id": ("ID of the letter, when one was made.", "letter-1"),
        "answer": ("Text to show to whoever wrote the message, when there is something to say.", "River is not open. Your message waits."),
    },
    "ProgramMessage": {
        "id": ("Your own ID of the message. The same ID and content again is recognised and not delivered twice.", _LETTER_ID),
        "topic": ("Topic ID from GET /channel. Leave it out in simple mode and for the part outside the topics.", "t7"),
        "sender": ("Who wrote it, when not the owner. Leave it out only for the owner. null means you do not know.", "Alex"),
        "forwarded": ("true for text passed on from somebody else.", False),
        "written_at": ("When it was written, in seconds since 1970. Not more than a minute ahead of now.", 1777000000),
        "answers": ("Your ID of the message that this one replies to.", models.SAMPLE_SENT),
        "edits": ("For a new version of a message: your ID of the original.", _LETTER_ID),
        "informational": ("true for a message that only informs, such as a sticker written as text.", False),
        "menu": ("The menu command that the user chose.", "status"),
        "manifest": ("The text and the list of files.", {"text": "Hello", "parts": []}),
    },
    "Manifest": {
        "text": ("Text of the message. May be empty when there are files.", "Hello"),
        "parts": ("The files that follow in the same form.", [{"part_id": models.SAMPLE_PART, "display_name": "page.png", "size": 4, "digest": _DIGEST}]),
    },
    "Part": {
        "part_id": ("Your name for the file. The form field that carries its bytes has the same name.", models.SAMPLE_PART),
        "display_name": ("File name to show.", "page.png"),
        "size": ("Size in bytes.", 4),
        "type": ("Media type.", "image/png"),
        "voice": ("true for a recorded voice message.", False),
        "digest": ("SHA-256 of the bytes, in lower-case hex.", _DIGEST),
    },
    "OwnerEmoji": {
        "message": ("Your ID of the delivered message.", models.SAMPLE_SENT),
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
        "message_ids": ("Your IDs of the messages you sent for it. Only for a message that arrived, may have arrived or failed.", [models.SAMPLE_SENT]),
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
    "unauthorized": ("The dashboard token is missing, unknown, expired or withdrawn. Use a current one.", "Use a dashboard token that is still valid."),
    "forbidden": (
        "This key may not do this, or the Host or Origin header is not accepted. Check the address, the headers and what the key may do.",
        "This call is not accepted from here or with this key.",
    ),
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


def _errors(statuses: dict[int, tuple[str, ...]], causes: dict[int, str] | None = None, details: dict[str, str] | None = None) -> dict[int | str, Spec]:
    answers: dict[int | str, Spec] = {}
    for status, codes in sorted(statuses.items()):
        cause = (causes or {}).get(status) or " ".join(f"`{code}`: {_FAILURES[code][0]}" for code in codes)
        examples = {code: {"value": {"code": code, "detail": (details or {}).get(code, _FAILURES[code][1])}} for code in codes}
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


def _program(
    summary: str,
    description: str,
    responses: dict[int | str, Any],
    *,
    codes: dict[int, tuple[str, ...]] | None = None,
    causes: dict[int, str] | None = None,
    details: dict[str, str] | None = None,
    **extra: Any,
) -> Spec:
    statuses = {401: ("unauthorized",), 403: ("forbidden",), 503: ("unavailable",)} | (codes or {})
    causes = {401: "`unauthorized`: The program key is missing, unknown or replaced. Use the current key of the channel."} | (causes or {})
    responses = responses | _errors(statuses, causes, {"unauthorized": "Use the current program key"} | (details or {}))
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
    (
        "Everything the page shows for one place. Call it again every few seconds to stay current; the header `Dashboard-Read-Ms` says how long the reading took. "
        "Without `place` it gives the overview: `data.projects` with their `id`, `data.needs` and `data.letters`. "
        "The `id` of a letter gives its whole text at `/dashboard/letter`. "
        "With `place=<project id>/artifacts` it adds `display.artifacts`, with `place=<project id>/documents` it adds `display.documents`. "
        "Each file in their rows has an `address`: give it to `/dashboard/file`."
    ),
    {
        200: _json("What Legion knows now.", {"ok": True, "data": models.SAMPLE_DATA, "display": models.SAMPLE_DISPLAY}, models.View),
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
    "One file of a document page, artifact or letter by its listed address. Text comes in parts, media comes as it is, and HTML and SVG come as a ticket for the closed box. "
    "With download=true the bytes come as an attachment.",
    {
        200: {
            "description": "Text: the parts. HTML or SVG: a ticket for /dashboard/box. Media: the file with its media type. Download: the original bytes as an attachment.",
            "content": {
                "application/json": {
                    "schema": {"anyOf": [_ref("FileText"), _ref("Ticket")]},
                    "examples": {"text": {"value": {"parts": models.SAMPLE_PARTS}}, "page": {"value": _TICKET}},
                },
                **_bytes("", "image/*", "audio/*", "video/*", "application/octet-stream")["content"],
            },
        },
        **_errors(
            _TOKEN_ERRORS | {400: ("invalid",), 404: ("missing",), 413: ("too_large",), 415: ("not_text",)}, {503: "`unavailable`: The file, or the saved tokens, could not be read. Try again."}
        ),
    },
)
LETTER_FAILED = "Could not read this letter. Try again."
LETTER = _dashboard(
    "Read one letter whole",
    "The whole text and the file list of a retained letter. Reading takes, finishes and changes nothing.",
    {
        200: _json("The text and its files.", {"text": models.SAMPLE_LETTER_TEXT, "files": []}, models.LetterText),
        **_errors(
            _TOKEN_ERRORS | {400: ("invalid",), 404: ("missing",)},
            {404: "`missing`: The letter is gone. Read the view again.", 503: "`unavailable`: The letter, or the saved tokens, could not be read. Try again."},
            {"unavailable": LETTER_FAILED},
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
_TOO_LONG = {413: "`too_large`: The body is over 64 KiB. Send only the fields that this address describes."}
PIN = _dashboard(
    "Put a star on an artifact",
    "Sets or removes the star. The token needs the right to read and answer." + _NEEDS_ORIGIN,
    {
        204: _empty("Saved. Repeating it is fine."),
        **_errors(_TOKEN_ERRORS | {400: ("invalid",), 404: ("missing",), 409: ("conflict",), 413: ("too_large",)}, _TOO_LONG, {"too_large": "The body is too long."}),
    },
    requestBody={"description": "Which artifact, and whether it has the star, as JSON."},
)
ANSWER = _dashboard(
    "Answer a question",
    "Sends one of the prepared answers of a question, in the owner's name. The first answer counts. The token needs the right to read and answer." + _NEEDS_ORIGIN,
    {
        204: _empty("Sent, or the same answer was already sent."),
        **_errors(
            _TOKEN_ERRORS | {400: ("invalid",), 404: ("missing",), 409: ("conflict",), 413: ("too_large",)},
            _TOO_LONG
            | {
                404: "`missing`: The question is gone or changed. Read the view again.",
                409: "`conflict`: Another answer was sent first. `detail` names it. Nothing more was sent.",
                503: "`unavailable`: Letters are stopped, the answer could not be saved or the saved tokens cannot be read. Check Legion's status.",
            },
            {"conflict": "Another answer was sent first. Nothing more was sent. ✓ Done", "too_large": "The body is too long."},
        ),
    },
    requestBody={"description": "Which question, which button and what you saw, as JSON."},
)


def _sent(example: dict[str, object]) -> Spec:
    # The example of a body that FastAPI reads itself.
    return {"openapi_examples": {"one": {"value": example}}}


KEEP = _dashboard(
    "Save a letter as an artifact",
    "Copies a retained letter's text and files to the address shown by the letter read. If an artifact exists there, it stays as it is. The token needs the right to read and answer." + _NEEDS_ORIGIN,
    {
        204: _empty("The letter is saved."),
        **_errors(_TOKEN_ERRORS | {400: ("invalid",), 404: ("missing",), 409: ("conflict",), 413: ("too_large",), 507: ("full",)}, _TOO_LONG),
    },
    requestBody={"description": "The ID of the letter to save, as JSON."},
)
KEEP_BODY = _sent({"id": models.SAMPLE_LETTER["id"]})
LETTER_CHANGE = _dashboard(
    "Give, put back or delete a letter",
    "Changes one letter in the owner's name. Get its ID and revision from display.letters.rows in the Letters view. "
    "Give needs a Guardian ID, Put back needs a letter in work, and Delete removes the letter and its files. "
    "Give, Put back and conflicts return the revision of the resulting or reported state in Legion-Letter-Revision. "
    "The token needs the right to read and answer." + _NEEDS_ORIGIN,
    {
        200: _json("What was done.", {"detail": "Deleted"}, models.LetterChangeResult),
        **_errors(
            _TOKEN_ERRORS | {400: ("invalid",), 404: ("missing",), 409: ("conflict",), 413: ("too_large",)},
            _TOO_LONG | {409: "`conflict`: The revision is stale or the action does not fit the letter's state. Nothing was changed."},
            {"missing": "This letter is already deleted.", "conflict": "This letter is finished. Nothing was changed."},
        ),
    },
    requestBody={"description": "Which letter, what you saw, and what to do, as JSON."},
)
LETTER_CHANGE_BODY = _sent({"id": models.SAMPLE_LETTER["id"], "revision": "0123456789abcdef", "action": "delete"})
PIN_BODY = _sent({"place": models.SAMPLE_ARTIFACT, "pinned": True})
ANSWER_BODY = _sent({"need": models.SAMPLE_NEED["id"], "answer": 0, "confirmed": models.SAMPLE_TIME})

# Your program.

_ENTRY = {"id": models.SAMPLE_ENTRY, "kind": "message", "topic": "t7"}
_FULL_ENTRY = _ENTRY | {"text": "The new page", "files": [models.SAMPLE_ENTRY_FILE]}

STATE = _program(
    "Check the key and see the channel",
    "Your channel: its ID, mode, what may pass, its topics and menu. Call it when your program starts and after a command.",
    {
        200: _json(
            "The channel.",
            {"id": "quill", "mode": "topics", "capabilities": {"toLegion": ["text"], "fromLegion": ["text"], "modes": ["simple", "topics"]}, "topics": [{"id": "t7", "name": "releases"}]},
            models.ChannelState,
        )
    },
    codes={404: ("missing",)},
    causes={404: "`missing`: The channel is gone."},
)
BRING = _program(
    "Bring a letter",
    (
        "Hands one message with all its files to Legion, as one multipart form. Call it for each message that your user writes. It reaches a Guardian. "
        "Read `status` in the answer: only `accepted` means delivered. "
        "Give `written_at` the time now, also when you try the call: a letter written before its topic was last set up is answered with `changed`, as the example's old time is. "
        "After 429, 503, 507 or a lost connection send the same form again, with the same `id` and `written_at`. Other errors stay until you change the letter or the channel."
    ),
    {200: _json("What Legion did with it.", {"status": "accepted", "letter_id": "letter-1"})},
    codes={400: ("invalid",), 404: ("missing",), 409: ("conflict",), 429: ("rate", "backlog"), 507: ("full",)},
    causes={404: "`missing`: The channel is gone.", 409: "`conflict`: This `id` already names a different letter. Give a new letter a new `id`."},
    details={"conflict": "This message ID already names a different letter"},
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
                    "examples": [_LETTER],
                }
            },
            "additionalProperties": {"type": "string", "format": "binary"},
        },
        {"metadata": _LETTER},
        encoding={"metadata": {"contentType": "application/json"}},
    ),
)
EMOJI = _program(
    "Bring the owner's emoji",
    "Your user put an emoji on a message of a Guardian, or took it off. It wakes nobody and approves nothing. The channel needs `emojis` under `toLegion`; a message Legion does not know is ignored.",
    {204: _empty("Noted or ignored.")},
    codes={400: ("invalid",), 404: ("missing",), 507: ("full",)},
    requestBody=_body("The emoji, as JSON.", "application/json", _ref("OwnerEmoji"), {"message": models.SAMPLE_SENT, "emoji": "👍"}),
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
    # No example: Swagger would fill the field with it, and a file shorter than the range answers 416.
    "description": "One byte range, such as `bytes=1024-`, to continue a broken download. Leave it empty for the whole file.",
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
            "examples": {"two": {"value": [models.SAMPLE_PART, "f2"]}},
        }
    ],
)
RESULT = _program(
    "Report what happened",
    "Call it after you tried to deliver an entry. It settles the entry: a Guardian sees a failed or unconfirmed one. Without a result the entry is offered again.",
    {204: _empty("Noted. A repeat is fine.")},
    codes={400: ("invalid",), 507: ("full",)},
    requestBody=_body("The result, as JSON.", "application/json", _ref("Result"), {"status": "arrived", "message_ids": [models.SAMPLE_SENT]}),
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
            "content": {"text/event-stream": {"schema": {"type": "string"}, "example": f'data: "{models.SAMPLE_ENTRY}"\n\n'}},
        }
    },
)


def _plain(schema: Spec) -> None:
    # ReDoc draws "X or null" as a choice and repeats each field's generated title beside its type. Both only hide the type.
    options = schema.get("anyOf", [])
    if len(options) == 2 and {"type": "null"} in options:
        [other] = [option for option in options if option != {"type": "null"}]
        del schema["anyOf"]
        schema.update(other)
        # A named part or a fixed list of words stays as it is: such a field is left out rather than sent as null.
        if "type" in other and "enum" not in other:
            schema["type"] = [other["type"], "null"]
    schema.pop("title", None)
    # Allowed anyway. Written out, ReDoc adds a nameless field of "any" type. The page's drawing keys are named in words.
    if schema.get("additionalProperties") is True:
        del schema["additionalProperties"]
    for child in (*schema.get("properties", {}).values(), *schema.get("anyOf", []), schema.get("items"), schema.get("additionalProperties")):
        if isinstance(child, dict):
            _plain(child)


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
                    _plain(parameter["schema"])
        for name in ("HTTPValidationError", "ValidationError"):
            schemas.pop(name, None)
        for model in schemas.values():
            _plain(model)
        return schema

    app.openapi = openapi
