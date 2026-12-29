from functools import lru_cache
from itertools import groupby, takewhile
from time import monotonic

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode
from pydantic import JsonValue
from pygments.lexer import Lexer
from pygments.lexers import get_lexer_by_name, get_lexer_for_filename
from pygments.token import (
    Comment,
    Generic,
    Keyword,
    Name,
    Number,
    String,
)
from pygments.util import ClassNotFound

_MARKDOWN = MarkdownIt("commonmark", {"html": False, "breaks": True}).enable(["table", "strikethrough"])
_COLOR_SECONDS = 0.3
# A time check between tokens cannot interrupt a slow lexer call.
_SHORT_CODE_LIMIT = 4_000
_LONG_CODE_LIMIT = 256 * 1024
_LONG_CODE_LEXERS = frozenset({"Diff", "INI", "JSON", "SQL", "TOML"})
_COLORS = {
    Name.Tag: "key",
    Name.Attribute: "key",
    String: "text",
    Number: "number",
    Keyword: "word",
    Comment: "comment",
    Generic.Inserted: "added",
    Generic.Deleted: "removed",
}


def code_parts(text: str, lexer: Lexer | None) -> list[JsonValue]:
    parts: list[JsonValue] = []
    limit = _LONG_CODE_LIMIT if lexer and lexer.name in _LONG_CODE_LEXERS else _SHORT_CODE_LIMIT
    if lexer is None or len(text) > limit:
        parts.append(text)
    else:
        deadline = monotonic() + _COLOR_SECONDS
        source = text.replace("\r\n", "\n")
        if source and not source.endswith("\n"):
            source += "\n"
        bounded = takewhile(lambda _: monotonic() < deadline, lexer.get_tokens_unprocessed(source))
        tokens = ((next((color for family, color in _COLORS.items() if token in family), None), word) for _, token, word in bounded if word)
        for color, group in groupby(tokens, key=lambda item: item[0]):
            words = "".join(word for _, word in group)
            parts.append(["span", color, words] if color else words)
        if monotonic() >= deadline:
            parts = [text]
    return [["pre", None, ["code", None, *parts]]]


def file_parts(name: str, text: str, *, markdown: bool) -> list[JsonValue]:
    if markdown:
        return _markdown_parts(text)
    try:
        # A short sample is enough to choose between lexers with the same suffix.
        lexer = get_lexer_for_filename(name, text[:1000])
    except ClassNotFound:
        lexer = None
    return code_parts(text, lexer)


def _lexer(info: str) -> Lexer | None:
    if words := info.split():
        try:
            return get_lexer_by_name(words[0])
        except ClassNotFound:
            pass
    return None


def _image_text(node: SyntaxTreeNode) -> str:
    if node.type in ("softbreak", "hardbreak"):
        return " "
    return "".join(_image_text(child) for child in node.children) if node.children else node.content


def _parts(node: SyntaxTreeNode) -> list[JsonValue]:
    match node.type:
        case "text":
            return [node.content] if node.content else []
        case "image":
            return [_image_text(node)]
        case "code_inline":
            return [["code", None, node.content]]
        case "fence" | "code_block":
            return code_parts(node.content, _lexer(node.info))
        case "softbreak" | "hardbreak":
            return [["br", None]]
    children = [part for child in node.children for part in _parts(child)]
    if node.is_root or node.hidden or not node.tag:
        return children
    if node.type == "link":
        href = node.attrGet("href")
        return [["a", href, *children]] if isinstance(href, str) and href.lower().startswith(("http://", "https://")) else children
    tag = f"h{min(int(node.tag[1]) + 3, 6)}" if node.type == "heading" else node.tag
    return [[tag, node.attrGet("start") if tag == "ol" else None, *children]]


def _markdown_parts(text: str) -> list[JsonValue]:
    try:
        return _parts(SyntaxTreeNode(_MARKDOWN.parse(text)))
    except RecursionError:
        # Inline emphasis can nest more deeply than the parser's block limit.
        return [text]


@lru_cache(maxsize=256)
def markdown_parts(text: str) -> list[JsonValue]:
    return _markdown_parts(text)
