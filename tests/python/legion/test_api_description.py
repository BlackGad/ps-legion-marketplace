# The description that app.openapi() gives of the local service.
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from legion.host import _api_models as models
from legion.host._health import Health
from legion.host._service_state import ServiceState
from legion.services.post.channels import (
    Capabilities,
    Topic,
)
from legion.services.post.letters import PostServices
from legion.services.stores import Stores
from missing_safe import MissingSafe
from post_fixtures import (
    open_test_app,
    open_test_post,
    set_test_topic,
)
from pydantic import SecretStr

DASHBOARD = {("get", "/dashboard"), ("post", "/dashboard/diagram"), ("post", "/dashboard/pin"), ("post", "/dashboard/answer")}
DASHBOARD |= {("get", f"/dashboard/{name}") for name in ("view", "limits", "file", "box")}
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


def test_the_service_publishes_nothing(door: Service) -> None:
    owner, app, _ = door
    assert (app.openapi_url, app.docs_url, app.redoc_url) == (None, None, None)
    for address in ("/openapi.json", "/docs", "/redoc"):
        assert owner.get(address, headers={"Authorization": f"Bearer {'a' * 64}"}).status_code == 404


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
            if not parameter.get("examples") and "examples" not in parameter.get("schema", {}):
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
    assert set(schema["components"]["securitySchemes"]) == {"dashboardToken", "programKey"}
    for method, path, operation in operations(schema):
        program = (method, path) in PROGRAM
        assert operation["tags"] == ["Your program" if program else "Dashboard"], path
        assert "422" not in operation["responses"], path
        assert operation["security"] in ([[{"programKey": []}]] if program else [[], [{"dashboardToken": []}]]), path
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


def test_program_answers_match_their_description(door: Service) -> None:
    owner, _, store = door
    key = store.keys.create("Quill", "simple", Capabilities(incoming=frozenset({"text"}), outgoing=frozenset({"text"}), modes=frozenset({"simple"}))).value
    program = {"Authorization": f"Bearer {key}"}
    state = owner.get("/channel", headers=program)
    models.ChannelState.model_validate_json(state.content, strict=False)
    for response, status, code in (
        (owner.get("/channel", headers={"Authorization": "Bearer ps-fixture"}), 401, "unauthorized"),
        (owner.get("/channel", headers=program | {"Origin": "https://foreign.example"}), 403, "forbidden"),
        (owner.get("/channel/entries/e1", headers=program), 403, "forbidden"),
    ):
        assert (response.status_code, response.json()["code"]) == (status, code)
        assert set(response.json()) == {"code", "detail"}
    # The first letter of the guide, then a waiting entry as the list and the single answer give it.
    letter = {"id": "hello-1", "written_at": time(), "manifest": {"text": "Hello"}}
    brought = owner.post("/channel/letters", headers=program, files={"metadata": (None, json.dumps(letter), "application/json")})
    assert brought.status_code == 200, brought.text
    set_test_topic(store, "quill", Topic(name="General", purpose="talk", guardians=frozenset({"river"})))
    store.queue.send_test("quill", None, "simple")
    [listed] = owner.get("/channel/entries", headers=program).json()
    models.Entry.model_validate(listed)
    fetched = models.Entry.model_validate(owner.get(f"/channel/entries/{listed['id']}", headers=program).json())
    assert fetched.text
    result = owner.post(f"/channel/entries/{fetched.id}/result", headers=program, json={"status": "arrived", "message_ids": ["m812"]})
    assert result.status_code == 204, result.text


def test_the_written_description_is_json(schema: dict[str, Any]) -> None:
    assert json.loads(json.dumps(schema, allow_nan=False))["openapi"].startswith("3.1")
