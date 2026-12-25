import logging
from collections.abc import Callable
from dataclasses import dataclass
from queue import SimpleQueue
from threading import Event, Thread

from legion.services.post.channels import ReportAction
from legion.services.post.letters import PostServices


@dataclass(frozen=True)
class MenuQuestion:
    channel: str
    topic: str | None
    epoch: str | None  # The topic as it was asked. The answer goes there only while it is unchanged.
    action: ReportAction


class MenuReplies:
    # Answers choices from the menu after the program's call has ended, one after another, because reading takes a moment.

    def __init__(self, post: Callable[[], PostServices], answer: Callable[[ReportAction], str]) -> None:
        self.post = post
        self.answer = answer
        self.waiting: SimpleQueue[MenuQuestion | None] = SimpleQueue()
        self.stopping = Event()

    def start(self) -> None:
        self.waiting = SimpleQueue()
        self.stopping = Event()
        Thread(target=self.run, args=(self.waiting, self.stopping), daemon=True).start()

    def stop(self) -> None:
        # Questions that still wait are dropped.
        self.stopping.set()
        self.waiting.put(None)

    def ask(self, question: MenuQuestion) -> None:
        self.waiting.put(question)

    def run(self, waiting: SimpleQueue[MenuQuestion | None], stopping: Event) -> None:
        while (question := waiting.get()) is not None and not stopping.is_set():
            self.reply(question)

    def reply(self, question: MenuQuestion) -> None:
        # The log gets no text of an error, which can name local facts.
        logger = logging.getLogger("legion.post")
        try:
            text = self.answer(question.action)
        except Exception as error:
            logger.warning("A menu choice could not be read (%s)", type(error).__name__)
            text = f"Legion could not read {question.action.title()}. Try again."
        try:
            self.post().queue.send_answer(question.channel, question.topic, question.epoch, text)
        except Exception as error:
            logger.warning("A menu answer could not be saved (%s)", type(error).__name__)
