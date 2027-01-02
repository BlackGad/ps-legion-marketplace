# The description that app.openapi() gives of the local service.
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import time
from typing import Any

import pytest
from dashboard_home import DashboardHome
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from legion.host import _api_models as models
from legion.host._health import Health
from legion.host._post_refusal import POST_STATUSES
from legion.host._service_state import ServiceState
from legion.reports._channel_view import PURPOSES
from legion.services.artifacts._address import artifact_address
from legion.services.dashboard._models import DashboardLetter, DashboardNeed
from legion.services.dashboard._tokens import TokenStore
from legion.services.post.channels import (
    Message as PostMessage,
)
from legion.services.post.channels import (
    Topic,
)
from legion.services.post.letters import (
    Mailbox,
    Manifest,
    Part,
    PostServices,
    Reader,
)
from legion.services.stores import Stores
from missing_safe import MissingSafe
from post_fixtures import (
    open_test_app,
    open_test_post,
    set_test_topic,
)
from pydantic import SecretStr
from starlette.datastructures import QueryParams
from strategy_fixtures import write_json
from waiting import eventually

DASHBOARD = {("get", "/dashboard"), ("post", "/dashboard/diagram"), ("post", "/dashboard/pin"), ("post", "/dashboard/answer"), ("post", "/dashboard/keep")}
DASHBOARD |= {("get", f"/dashboard/{name}") for name in ("view", "limits", "file", "letter", "box")}
DASHBOARD.add(("post", "/dashboard/letter/change"))
PROGRAM = {("get", "/channel"), ("post", "/channel/letters"), ("post", "/channel/emojis"), ("get", "/channel/events")}
PROGRAM |= {("get", "/channel/entries" + tail) for tail in ("", "/{entry}", "/{entry}/files/{part}", "/{entry}/files")}
PROGRAM |= {("post", "/channel/entries/{entry}/result")}


type Service = tuple[TestClient, FastAPI, PostServices]


@pytest.fixture
def door(tmp_path: Path) -> Iterator[Service]:
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    with (
        open_test_post(tmp_path, session_exists=lambda _: True) as post,
        open_test_app(state, lambda: None, Stores(tmp_path), post, safe=MissingSafe()) as app,
        TestClient(app, base_url=f"http://{state.address}") as owner,
    ):
        yield owner, app, post


@pytest.fixture
def schema(door: Service) -> dict[str, Any]:
    return door[1].openapi()


def test_every_route_is_shown_or_deliberately_hidden(door: Service) -> None:
    _, app, _ = door
    shown = {(method.lower(), route.path) for route in app.routes if isinstance(route, APIRoute) and route.include_in_schema for method in route.methods or ()}
    assert shown == DASHBOARD | PROGRAM


def test_fastapi_publishes_no_pages_of_its_own(door: Service) -> None:
    owner, app, _ = door
    assert (app.openapi_url, app.docs_url, app.redoc_url) == (None, None, None)
    assert owner.get("/docs", headers={"Authorization": f"Bearer {'a' * 64}"}).status_code == 404


def operations(schema: dict[str, Any]) -> Iterator[tuple[str, str, dict[str, Any]]]:
    for path, item in schema["paths"].items():
        for method, operation in item.items():
            yield method, path, operation


def missing_texts(node: object, where: str) -> Iterator[str]:
    # Every named field of every schema has a meaning and an example.
    if isinstance(node, dict):
        for name, value in node.get("properties", {}).items():
            if not value.get("description"):
                yield f"{where}.{name}: no description"
            if "examples" not in value:
                yield f"{where}.{name}: no example"
        for key, value in node.items():
            if key not in {"example", "examples"}:
                yield from missing_texts(value, f"{where}.{key}")
    elif isinstance(node, list):
        for value in node:
            yield from missing_texts(value, where)


def missing(schema: dict[str, Any]) -> list[str]:
    found = list(missing_texts(schema["components"]["schemas"], "schemas"))
    for method, path, operation in operations(schema):
        where = f"{method.upper()} {path}"
        found += [f"{where}: no {key}" for key in ("summary", "description", "tags") if not operation.get(key)]
        if "security" not in operation:
            found.append(f"{where}: no security")
        for parameter in operation.get("parameters", []):
            if not parameter.get("description"):
                found.append(f"{where} {parameter['name']}: no description")
            # Swagger fills a field with its example. A filled Range refuses small files, so its text holds the example.
            if parameter["name"] != "Range" and not parameter.get("examples") and "examples" not in parameter.get("schema", {}):
                found.append(f"{where} {parameter['name']}: no example")
        answers = dict(operation["responses"])
        if "requestBody" in operation:
            answers["request"] = operation["requestBody"]
        for status, answer in answers.items():
            if not answer.get("description"):
                found.append(f"{where} {status}: no description")
            found += list(missing_texts(answer, f"{where} {status}"))
            for media, content in answer.get("content", {}).items():
                if "example" not in content and "examples" not in content:
                    found.append(f"{where} {status} {media}: no example")
            if status not in {"202", "204", "416", "request"} and not answer.get("content"):
                found.append(f"{where} {status}: no content")
    return found


def test_everything_shown_has_a_text_and_an_example(schema: dict[str, Any]) -> None:
    assert missing(schema) == []


def test_groups_and_keys(schema: dict[str, Any]) -> None:
    assert [tag["name"] for tag in schema["tags"]] == ["Dashboard", "Your program"]
    assert set(schema["components"]["securitySchemes"]) == {"Dashboard", "Your program"}
    for method, path, operation in operations(schema):
        program = (method, path) in PROGRAM
        assert operation["tags"] == ["Your program" if program else "Dashboard"], path
        assert "422" not in operation["responses"], path
        assert operation["security"] in ([[{"Your program": []}]] if program else [[], [{"Dashboard": []}]]), path
    assert "/channel/events" in schema["info"]["description"]


def errors(schema: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    for _, path, operation in operations(schema):
        for status, answer in operation["responses"].items():
            # A used ticket is shown inside a frame, and a range answer is plain HTTP.
            if int(status) >= 400 and status != "416":
                yield f"{path} {status}", answer


def test_every_described_error_has_the_one_form(schema: dict[str, Any]) -> None:
    for where, answer in errors(schema):
        content = answer["content"]["application/json"]
        assert content["schema"] == {"$ref": "#/components/schemas/ErrorBody"}, where
        for example in content["examples"].values():
            assert set(example["value"]) == {"code", "detail"}, where


_OWNER = {"Authorization": f"Bearer {'a' * 64}"}
_CHANNELS = "/post/owner/channels"


def connect(owner: TestClient, **settings: object) -> dict[str, str]:
    created = owner.post(_CHANNELS, headers=_OWNER, json={"name": "Quill", **settings})
    assert created.status_code == 201, created.text
    return {"Authorization": f"Bearer {created.json()['key']}"}


def test_the_guide_works_as_written(door: Service, schema: dict[str, Any]) -> None:
    owner, _, store = door
    guide = schema["info"]["description"]
    # The set-up as the console makes it: its own program keeps simple mode and text both ways, then the owner picks a Guardian.
    program = connect(owner, mode="simple", capabilities={"toLegion": ["text", "files"], "fromLegion": ["text"], "modes": ["simple"]})
    assert owner.get("/channel", headers=program).status_code == 200  # Step 1.
    assert f"`{PURPOSES['talk']}`" in guide
    quoted, filed = (letter.replace('\\"', '"') for letter in re.findall(r'LETTER="(\{.*?\})"\n', guide, re.DOTALL))

    def bring() -> dict[str, Any]:
        letter = quoted.replace("$NOW", str(int(time())))
        answer = owner.post("/channel/letters", headers=program, files={"metadata": (None, letter, "application/json")})
        assert answer.status_code == 200, answer.text
        return answer.json()

    assert bring()["status"] == "unread"
    set_test_topic(store, "quill", Topic(name="General", purpose="talk", guardians=frozenset({"river"})))
    # A new letter has a new ID and time, so the next second gives the next one.
    eventually(lambda: bring()["status"] == "accepted", "a fresh letter", timeout=5)
    # The letter with a file, with the size and digest that its commands compute.
    [content] = re.findall(r"printf '([^']*)\\n' > notes\.txt", guide)
    data = f"{content}\n".encode()
    letter = filed.replace("$NOW", str(int(time()))).replace("$SIZE", str(len(data))).replace("$DIGEST", sha256(data).hexdigest())
    [part] = re.findall(r'-F "(\w+)=@notes\.txt"', guide)
    answer = owner.post("/channel/letters", headers=program, files={"metadata": (None, letter, "application/json"), part: ("notes.txt", data)})
    assert answer.json()["status"] == "accepted", answer.text
    # "Send a test message" on the channel's page.
    assert "`Send a test message`" in guide
    assert owner.post(f"{_CHANNELS}/quill/test", headers=_OWNER, json={"topic": None, "mode": "simple"}).status_code == 204
    [listed] = owner.get("/channel/entries", headers=program).json()
    entry = owner.get(f"/channel/entries/{listed['id']}", headers=program).json()
    assert entry["kind"] == "message"
    [report] = re.findall(r"-d '(\{\"status\":\"arrived\".*?)' \\", guide)
    result = owner.post(f"/channel/entries/{entry['id']}/result", headers=program | {"Content-Type": "application/json"}, content=report.replace("'$SENT'", "provider-7"))
    assert result.status_code == 204, result.text
    assert owner.get("/channel/entries", headers=program).json() == []


def test_the_dashboard_commands_of_the_guide_work_as_written(tmp_path: Path) -> None:
    place = DashboardHome(tmp_path / "fixture")
    place.guardian("River")
    project = place.project("my-project")
    session = place.chat("river", "Merge the form", project)
    place.handoff(session.id, "- my-project: Merge the form\n  The tests pass.\n  Answers: Done | Not now")
    token = TokenStore(place.home).create("Phone", "read and answer").text
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    with (
        open_test_post(place.home, session_exists=lambda _: True) as post,
        open_test_app(state, lambda: None, place.stores, post, safe=MissingSafe()) as app,
        TestClient(app, base_url=f"http://{state.address}") as program,
    ):
        guide = app.openapi()["info"]["description"]
        key = {"Authorization": f"Bearer {token}"}
        assert "http://127.0.0.1:9090/dashboard/view" in guide
        [need] = program.get("/dashboard/view", headers=key).json()["data"]["needs"]
        [body] = re.findall(r"-d '(\{\"need\".*?)' \\", guide)
        [origin] = re.findall(r'-H "Origin: ([^"]*)"', guide)
        content = body.replace("'$NEED'", need["id"]).replace("'$CONFIRMED'", need["confirmed"])
        answer = program.post("/dashboard/answer", headers=key | {"Origin": origin, "Content-Type": "application/json"}, content=content)
        assert answer.status_code == 204, answer.text


def declared(schema: dict[str, Any], path: str) -> set[str]:
    return {parameter["name"] for parameter in schema["paths"][path]["get"].get("parameters", []) if parameter["in"] == "query"}


@pytest.fixture
def read_fields(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    # The names of the query fields that the service asks for.
    asked: set[str] = set()
    for name in ("get", "getlist"):
        original = getattr(QueryParams, name)

        def read(self: QueryParams, key: str, *rest: object, original: Any = original) -> Any:
            asked.add(key)
            return original(self, key, *rest)

        monkeypatch.setattr(QueryParams, name, read)
    return asked


def entries(owner: TestClient, program: dict[str, str]) -> list[dict[str, Any]]:
    found = []
    for listed in owner.get("/channel/entries", headers=program).json():
        models.Entry.model_validate(listed)
        fetched = owner.get(f"/channel/entries/{listed['id']}", headers=program).json()
        models.Entry.model_validate(fetched)
        found.append(fetched)
        assert owner.post(f"/channel/entries/{listed['id']}/result", headers=program, json={"status": "done" if listed["kind"] != "message" else "arrived"}).status_code == 204
    return found


@pytest.mark.parametrize("mode", ["simple", "topics"])
def test_program_answers_match_their_description(door: Service, mode: str) -> None:
    owner, _, store = door
    both = ["text", "files", "emojis"]
    program = connect(owner, mode=mode, capabilities={"toLegion": both, "fromLegion": both, "modes": ["simple", "topics"]})

    def state() -> models.ChannelState:
        return models.ChannelState.model_validate_json(owner.get("/channel", headers=program).content)

    assert state().mode == mode
    for response, status, code in (
        (owner.get("/channel", headers={"Authorization": "Bearer ps-fixture"}), 401, "unauthorized"),
        (owner.get("/channel", headers=program | {"Origin": "https://foreign.example"}), 403, "forbidden"),
        (owner.get("/channel/entries/e1", headers=program), 403, "forbidden"),
    ):
        assert (response.status_code, response.json()["code"]) == (status, code)
        assert set(response.json()) == {"code", "detail"}

    # A message of a Guardian with a file.
    set_test_topic(store, "quill", Topic(name="Updates", purpose="follow", what_to_send="Updates"))
    keeper = Reader("keeper", "session", "conversation")
    filters = store.topic_post.filters(keeper, None)
    data = b"notes"
    manifest = Manifest(text="Updates", parts=[Part(part_id="f1", display_name="notes.txt", size=len(data), digest=sha256(data).hexdigest())])
    with store.topic_post.send(keeper, PostMessage(id="updates", version=filters.version, text_ids=frozenset({filters.texts[0].id})), manifest) as sent:
        sent.upload.start("f1")
        sent.upload.write(data)
        sent.upload.end()
    [message] = entries(owner, program)
    assert [file["id"] for file in message["files"]] == ["f1"]

    # An emoji of a Guardian.
    set_test_topic(store, "quill", Topic(name="General", purpose="talk", guardians=frozenset({"river"})))
    letter = {"id": "hello-1", "written_at": time(), "manifest": {"text": "Hello"}}
    brought = owner.post("/channel/letters", headers=program, files={"metadata": (None, json.dumps(letter), "application/json")}).json()
    assert brought["status"] == "accepted", brought
    river = Reader("river", "river-session", "river-chat")
    store.letters.take(river, brought["letter_id"])
    store.letters.react(river, brought["letter_id"], "👍")
    assert "reaction" in [entry["kind"] for entry in entries(owner, program)]

    if mode == "topics":
        # A change that the owner makes becomes a command.
        assert owner.patch(f"{_CHANNELS}/quill/topics", headers=_OWNER, params={"id": "notes"}, json={"name": "Notes"}).status_code == 204
        assert "command" in [entry["kind"] for entry in entries(owner, program)]
        assert "notes" in [topic.id for topic in state().topics]
    else:
        assert [topic.id for topic in state().topics] == [None]


def test_the_view_and_its_files_match_their_description(tmp_path: Path, schema: dict[str, Any], read_fields: set[str]) -> None:
    place = DashboardHome(tmp_path / "fixture")
    place.guardian("River")
    project = place.project("my-project")
    session = place.chat("river", "Merge the form", project)
    place.handoff(session.id, "- my-project: Merge the form\n  The tests pass.\n  Answers: Done | Not now")
    pack = project / ".legion/docs" / models.SAMPLE_ARTIFACT.rsplit("/", 1)[1]
    write_json(pack / "index.json", {"title": "Release notes"})
    (pack / "notes.md").write_bytes(b"# Release notes\n")
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    origin = f"http://{state.address}"
    with (
        open_test_post(place.home, session_exists=lambda _: True) as post,
        open_test_app(state, lambda: None, place.stores, post, safe=MissingSafe()) as app,
        TestClient(app, base_url=origin) as browser,
    ):
        # A letter to a deleted Guardian needs the owner, so the view lists it.
        with post.letters.upload(Reader("keeper", "session", "conversation"), Mailbox(repository=project, guardian="missing"), "listed", Manifest(text="Which cards?")) as upload:
            pass
        code = browser.post("/dashboard/code", headers=_OWNER).json()["code"]
        exchanged = browser.post("/dashboard/key", headers={"Authorization": f"Bearer {code}", "Origin": origin})
        page = {"Authorization": f"Bearer {exchanged.json()['key']}"}

        def get(path: str, **params: str) -> dict[str, Any]:
            read_fields.clear()
            response = browser.get(path, headers=page, params=params)
            assert response.status_code == 200, response.text
            assert read_fields <= declared(schema, path), path
            return response.json()

        overview = models.View.model_validate_json(json.dumps(get("/dashboard/view")))
        [need] = overview.data.needs
        assert (need.text, need.answers) == (models.SAMPLE_NEED["text"], models.SAMPLE_NEED["answers"])
        assert overview.data.letters is not None
        [letter] = overview.data.letters
        assert (letter.id, letter.first_line) == (upload.letter_id, "Which cards?")
        assert get("/dashboard/letter", id=letter.id) == {"text": "Which cards?", "files": []}
        twice_letter = [("id", letter.id), ("id", letter.id)]
        for params, status, word in ((twice_letter, 400, "invalid"), ({"id": letter.id, "more": "1"}, 400, "invalid"), ({}, 400, "invalid"), ({"id": "0" * 32}, 404, "missing")):
            refused = browser.get("/dashboard/letter", headers=page, params=params)
            assert (refused.status_code, refused.json()["code"]) == (status, word), params
        [listed] = overview.data.projects
        shelf = models.View.model_validate_json(json.dumps(get("/dashboard/view", place=f"{listed.id}/artifacts"))).display.artifacts
        assert shelf is not None
        [row] = shelf.rows
        [file] = row.files
        assert get("/dashboard/file", place=file.address) == {"parts": models.SAMPLE_PARTS}
        twice = [("place", file.address), ("place", file.address)]
        for path, headers, params in (("/dashboard/file", page, twice), ("/dashboard/file", page, {"place": file.address, "more": "1"}), ("/dashboard/box", {}, [("page", "a"), ("page", "b")])):
            refused = browser.get(path, headers=headers, params=params)
            assert (refused.status_code, refused.json()["code"]) == (400, "invalid")
        answered = {"need": need.id, "answer": 0, "confirmed": need.confirmed.isoformat()}
        for wrong in (1777000000, "1777000000", "2026-05-04T10:15:00"):
            refused = browser.post("/dashboard/answer", headers=page | {"Origin": origin}, json=answered | {"confirmed": wrong})
            assert (refused.status_code, refused.json()["code"]) == (400, "invalid"), wrong


def test_described_examples_are_consistent(schema: dict[str, Any]) -> None:
    # Each example fits the routes that take it.
    assert set(models.Need.model_fields) == set(DashboardNeed.model_fields)
    assert set(models.Letter.model_fields) == (set(DashboardLetter.model_fields) - {"start", "more"})
    parts = schema["paths"]["/dashboard/file"]["get"]["responses"]["200"]["content"]["application/json"]["examples"]["text"]["value"]
    assert parts == {"parts": [["h4", None, "Release notes"]]}
    for place in (models.SAMPLE_ARTIFACT, models.SAMPLE_FILE):
        assert artifact_address(place), place
    models.View.model_validate_json(json.dumps(schema["paths"]["/dashboard/view"]["get"]["responses"]["200"]["content"]["application/json"]["example"] | {"ok": True}))
    for _, path, operation in operations(schema):
        for status, answer in operation["responses"].items():
            for code in answer.get("content", {}).get("application/json", {}).get("examples", {}):
                if code in POST_STATUSES:
                    assert POST_STATUSES[code] == int(status), f"{path} {code}"


def test_the_written_description_is_json(schema: dict[str, Any]) -> None:
    assert json.loads(json.dumps(schema, allow_nan=False))["openapi"].startswith("3.1")


def test_types_are_written_so_that_the_page_can_draw_them(schema: dict[str, Any]) -> None:
    # A choice with null, a generated title or "any further field" would show as noise beside the fields.
    written = json.dumps(schema["components"]["schemas"])
    assert '{"type": "null"}' not in written
    assert '"additionalProperties": true' not in written
    assert "title" not in schema["components"]["schemas"]["OwnerEmoji"]["properties"]["topic"]
    assert schema["components"]["schemas"]["OwnerEmoji"]["properties"]["topic"]["type"] == ["string", "null"]
    assert "title" in schema["components"]["schemas"]["ArtifactRow"]["properties"]


def written_texts(node: object) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "description" and isinstance(value, str):
                yield value
            elif key not in {"example", "examples"}:
                yield from written_texts(value)
    elif isinstance(node, list):
        for value in node:
            yield from written_texts(value)


def test_no_text_loses_words_to_the_page(schema: dict[str, Any]) -> None:
    # ReDoc takes <words> outside code for an HTML tag and drops them.
    for text in written_texts(schema):
        prose = re.sub(r"`[^`\n]*`|^ {7}.*$", "", text, flags=re.MULTILINE)
        assert not re.search(r"<[A-Za-z]", prose), text
