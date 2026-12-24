# What a terminal shows after the output of the pages: enough of VT100 for what they write.

import re

_TOKEN = re.compile(r"\x1b\[([?0-9;]*)([A-Za-z])|\x1b.|\r|\n|\x08|[^\x1b\r\n\x08]+", re.DOTALL)


class _Terminal:
    def __init__(self, columns: int, rows: int) -> None:
        self.columns = columns
        self.rows = rows
        self.lines = [[" "] * columns for _ in range(rows)]
        self.row = self.column = 0

    def control(self, code: str, number: int) -> None:
        # A cursor move or an erase; colors and modes change nothing here.
        if code == "A":
            self.row = max(0, self.row - number)
        elif code == "B":
            self.row = min(self.rows - 1, self.row + number)
        elif code == "C":
            self.column = min(self.columns - 1, self.column + number)
        elif code == "D":
            self.column = max(0, self.column - number)
        elif code == "H":
            self.row = self.column = 0
        elif code in ("J", "K"):
            self.lines[self.row][self.column :] = [" "] * (self.columns - self.column)
            if code == "J":
                self.lines[self.row + 1 :] = [[" "] * self.columns for _ in range(self.rows - self.row - 1)]

    def write(self, text: str) -> None:
        if text == "\r":
            self.column = 0
        elif text == "\n" and self.row == self.rows - 1:
            self.lines = [*self.lines[1:], [" "] * self.columns]
        elif text == "\n":
            self.row += 1
        elif text == "\x08":
            self.column = max(0, self.column - 1)
        else:
            for char in text[: self.columns - self.column]:
                self.lines[self.row][self.column] = char
                self.column += 1


def shown(output: str, columns: int, rows: int) -> list[str]:
    terminal = _Terminal(columns, rows)
    for match in _TOKEN.finditer(output):
        if match[2]:
            terminal.control(match[2], int(match[1]) if match[1].isdigit() else 1)
        elif not match[0].startswith("\x1b"):
            terminal.write(match[0])
    return ["".join(line).rstrip() for line in terminal.lines]
