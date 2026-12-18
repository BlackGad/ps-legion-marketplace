# Path grammar and typed assignment for `legion mcp <tool> -p PATH VALUE`. Every problem is a ValueError.

import json
import re
from typing import Any, NoReturn

Segment = str | int
# Hand-built, reason: a JSON Schema and an argument object have no fixed shape.
JsonObject = dict[str, Any]

_NAME = r"[A-Za-z_][A-Za-z0-9_-]*"
_BARE = re.compile(_NAME)
_DOTTED = re.compile(rf"\.({_NAME})")
_INDEX = re.compile(r"\[(\d+)\]")
_QUOTED = re.compile(r"\['([^']*)'\]")


def parse_path(text: str) -> list[Segment]:
    # Names, `[n]` and `['quoted']` keys, with an optional leading `$`.
    rooted = text.startswith("$")
    rest = text[1:] if rooted else text
    segments: list[Segment] = []
    while rest:
        if match := _INDEX.match(rest):
            segments.append(int(match.group(1)))
        elif (match := _QUOTED.match(rest)) or (match := _DOTTED.match(rest)):
            segments.append(match.group(1))
        elif (match := _BARE.match(rest)) and not rooted and not segments:
            segments.append(match.group(0))
        else:
            _fail(f"unsupported path {text!r}: use names, [n] and ['quoted'] keys")
        rest = rest[match.end() :]
    if not segments:
        _fail("a path cannot be empty")
    return segments


def assign(schema: JsonObject, path: list[Segment], text: str, arguments: JsonObject) -> None:
    # Set one value in `arguments`, creating objects and arrays on the way, typed by the tool's input schema.
    node: Any = arguments
    typed: JsonObject | None = schema
    for position, segment in enumerate(path[:-1]):
        typed = _step(typed, schema, segment)
        node = _child(node, segment, path[position + 1])
    last = path[-1]
    typed = _step(typed, schema, last)
    value = _typed_value(typed, schema, text)
    if isinstance(last, int):
        if not isinstance(node, list):
            _fail(f"{_show(path)}: an index needs an array")
        if last != len(node):
            _fail(f"{_show(path)}: set an array from [{len(node)}] and in order, or send the whole array as JSON")
        node.append(value)
    else:
        if not isinstance(node, dict):
            _fail(f"{_show(path)}: a name needs an object")
        if last in node:
            _fail(f"{_show(path)}: set twice")
        node[last] = value


def _show(path: list[Segment]) -> str:
    return "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in path).lstrip(".")


def _child(node: Any, segment: Segment, following: Segment) -> Any:
    empty: JsonObject | list[Any] = [] if isinstance(following, int) else {}
    if isinstance(segment, int):
        if not isinstance(node, list):
            _fail("an index needs an array")
        if segment > len(node):
            _fail(f"set an array from [{len(node)}] and in order")
        if segment == len(node):
            node.append(empty)
        child = node[segment]
    else:
        if not isinstance(node, dict):
            _fail(f"{segment!r} needs an object")
        child = node.setdefault(segment, empty)
    if not isinstance(child, type(empty)):
        _fail(f"{segment!r} already holds a value of another kind")
    return child


def _resolve(node: JsonObject | None, root: JsonObject) -> JsonObject | None:
    # Follow references and drop null from an optional field.
    while node is not None:
        if "$ref" in node:
            target: Any = root
            for part in node["$ref"].removeprefix("#/").split("/"):
                target = target[part]
            node = target
            continue
        options = [option for option in node.get("anyOf", []) if option.get("type") != "null"]
        if "anyOf" in node and len(options) == 1:
            node = options[0]
            continue
        return node
    return None


def _step(node: JsonObject | None, root: JsonObject, segment: Segment) -> JsonObject | None:
    node = _resolve(node, root)
    if node is None:
        return None
    if isinstance(segment, int):
        items = node.get("items")
        return items if isinstance(items, dict) else None
    properties = node.get("properties", {})
    if segment in properties:
        return properties[segment]
    extra = node.get("additionalProperties")
    return extra if isinstance(extra, dict) else None


def _typed_value(node: JsonObject | None, root: JsonObject, text: str) -> Any:
    node = _resolve(node, root)
    kind = node.get("type") if node is not None else None
    if kind == "integer":
        return _number(text, int, "an integer")
    if kind == "number":
        return _number(text, float, "a number") if "." in text or "e" in text.lower() else _number(text, int, "a number")
    if kind == "boolean":
        if text not in ("true", "false"):
            _fail(f"{text!r} is not true or false")
        return text == "true"
    if kind in ("object", "array"):
        try:
            value = json.loads(text)
        except ValueError as error:
            _fail(f"{text!r} is not JSON: {error}")
        if not isinstance(value, dict if kind == "object" else list):
            _fail(f"{text!r} is not a JSON {kind}")
        return value
    return text


def _number(text: str, convert: type[int] | type[float], name: str) -> Any:
    try:
        return convert(text)
    except ValueError:
        _fail(f"{text!r} is not {name}")


def _fail(message: str) -> NoReturn:
    raise ValueError(message)
