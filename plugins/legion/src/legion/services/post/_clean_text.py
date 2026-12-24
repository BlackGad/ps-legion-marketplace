NAME_LIMIT = 120


def printable(text: str) -> str:
    return "".join(char if char.isprintable() or char == "\u200d" else " " for char in text)


def one_line(text: str) -> str:
    return " ".join(printable(text).split())


def short_name(text: str) -> str:
    return one_line(text)[:NAME_LIMIT]
