import logging
from collections.abc import Callable
from threading import Thread

from legion.services.post import Post, PostError, ReportAction


class MenuReplies:
    # Answers a choice from the menu after the program's call has ended, because reading takes a moment.

    def __init__(self, post: Callable[[], Post], answer: Callable[[ReportAction], str]) -> None:
        self.post = post
        self.answer = answer

    def start(self, channel: str, topic: str | None, action: ReportAction) -> None:
        Thread(target=self.reply, args=(channel, topic, action), daemon=True).start()

    def reply(self, channel: str, topic: str | None, action: ReportAction) -> None:
        logger = logging.getLogger("legion.post")
        try:
            text = self.answer(action)
        except Exception:
            logger.warning("A menu choice could not be read", exc_info=True)
            text = f"Legion could not read {action.title()}. Try again."
        try:
            self.post().outgoing.send_answer(channel, topic, text)
        except PostError:
            logger.warning("A menu answer could not be saved")
