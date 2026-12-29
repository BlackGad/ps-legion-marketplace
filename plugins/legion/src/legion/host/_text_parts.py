from functools import lru_cache
from itertools import groupby

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode
from pydantic import JsonValue
from pygments.lexer import Lexer
from pygments.lexers import get_lexer_by_name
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
    if lexer is None:
        parts.append(text)
    else:
        tokens = ((next((color for family, color in _COLORS.items() if token in family), None), word) for _, token, word in lexer.get_tokens_unprocessed(text) if word)
        for color, group in groupby(tokens, key=lambda item: item[0]):
            words = "".join(word for _, word in group)
            parts.append(["span", color, words] if color else words)
    return [["pre", None, ["code", None, *parts]]]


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
    return [[tag, None, *children]]


@lru_cache(maxsize=256)
def markdown_parts(text: str) -> list[JsonValue]:
    try:
        return _parts(SyntaxTreeNode(_MARKDOWN.parse(text)))
    except RecursionError:
        # Inline emphasis can nest more deeply than the parser's block limit.
        return [text]
