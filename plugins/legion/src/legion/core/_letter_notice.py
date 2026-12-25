from enum import StrEnum

LETTER_EVENTS = "/post/guardian/events"
LETTER_POINTER = "A letter arrived. Read it with inbox and take it before working."


class LetterEvent(StrEnum):
    READY = "ready"
    WAKE = "wake"
    CLOSE = "close"
