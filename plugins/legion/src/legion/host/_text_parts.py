from functools import lru_cache
from itertools import groupby, takewhile
from pathlib import PurePosixPath
from time import monotonic

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode
from pydantic import JsonValue
from pygments.lexer import Lexer
from pygments.lexers import find_lexer_class_by_name, find_lexer_class_for_filename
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
_COLOR_SECONDS = 1.0
# A time check between tokens cannot interrupt a slow lexer call.
_CODE_LIMITS = {
    **dict.fromkeys(("Diff", "INI", "JSON", "SQL", "TOML"), 256 * 1024),
    **dict.fromkeys(("YAML", "Bash", "PowerShell", "Python"), 32 * 1024),
    **dict.fromkeys(
        (
            "JavaScript",
            "TypeScript",
            "JSX",
            "TSX",
            "HTML",
            "XML",
            "CSS",
            "SCSS",
            "C",
            "C++",
            "C#",
            "Java",
            "Kotlin",
            "Go",
            "Rust",
            "Ruby",
            "PHP",
            "Swift",
            "Lua",
            "Perl",
            "S",
            "Docker",
            "Makefile",
            "Batchfile",
            "Properties",
            "GraphQL",
            "Protocol Buffer",
            "Terraform",
            "Markdown",
        ),
        4_000,
    ),
}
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


def code_parts(text: str, lexer_class: type[Lexer] | None, deadline: float) -> list[JsonValue]:
    parts: list[JsonValue] = [text]
    limit = _CODE_LIMITS.get(lexer_class.name) if lexer_class is not None else None
    if lexer_class is not None and limit is not None and len(text) <= limit and monotonic() < deadline:
        # Markdown examples must not hand their inner fences to arbitrary lexers.
        lexer = lexer_class(handlecodeblocks=False)
        parts = []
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
    deadline = monotonic() + _COLOR_SECONDS
    if markdown:
        return _markdown_parts(text, deadline)
    if PurePosixPath(name).suffix.lower() in {".mmd", ".mermaid"}:
        return [["pre", "mermaid", ["code", None, text]]]
    # A short sample is enough to choose between lexers with the same suffix.
    return code_parts(text, find_lexer_class_for_filename(name, text[:1000]), deadline)


def _lexer_class(info: str) -> type[Lexer] | None:
    if words := info.split():
        try:
            return find_lexer_class_by_name(words[0])
        except ClassNotFound:
            pass
    return None


def _image_text(node: SyntaxTreeNode) -> str:
    if node.type in ("softbreak", "hardbreak"):
        return " "
    return "".join(_image_text(child) for child in node.children) if node.children else node.content


def _parts(node: SyntaxTreeNode, deadline: float) -> list[JsonValue]:
    match node.type:
        case "text":
            return [node.content] if node.content else []
        case "image":
            return [_image_text(node)]
        case "code_inline":
            return [["code", None, node.content]]
        case "fence" | "code_block":
            if node.info.split(maxsplit=1)[:1] == ["mermaid"]:
                return [["pre", "mermaid", ["code", None, node.content]]]
            lexer_class = _lexer_class(node.info) if monotonic() < deadline else None
            return code_parts(node.content, lexer_class, deadline)
        case "softbreak" | "hardbreak":
            return [["br", None]]
    children = [part for child in node.children for part in _parts(child, deadline)]
    if node.is_root or node.hidden or not node.tag:
        return children
    if node.type == "link":
        href = node.attrGet("href")
        return [["a", href, *children]] if isinstance(href, str) and href.lower().startswith(("http://", "https://")) else children
    tag = f"h{min(int(node.tag[1]) + 3, 6)}" if node.type == "heading" else node.tag
    return [[tag, node.attrGet("start") if tag == "ol" else None, *children]]


def _markdown_parts(text: str, deadline: float) -> list[JsonValue]:
    try:
        return _parts(SyntaxTreeNode(_MARKDOWN.parse(text)), deadline)
    except RecursionError:
        # Inline emphasis can nest more deeply than the parser's block limit.
        return [text]


@lru_cache(maxsize=256)
def markdown_parts(text: str) -> list[JsonValue]:
    return _markdown_parts(text, monotonic() + _COLOR_SECONDS)
