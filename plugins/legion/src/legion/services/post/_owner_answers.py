import json
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, envelope, insert_letter
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._staged_pack import PackManifest, stage_pack

if TYPE_CHECKING:
    from legion.services.dashboard._models import DashboardNeed


@dataclass(frozen=True)
class SentAnswer:
    answer: str
    state: str
    done_at: float | None = None

    def current(self, confirmed: float) -> bool:
        return self.done_at is None or self.done_at >= confirmed


@dataclass(eq=False)
class OwnerAnswers:
    index: MailIndex
    files: PackFiles
    clock: Callable[[], float]
    notice: Callable[[Mailbox, str], bool]

    def send(self, question: "DashboardNeed", answer: str, *, shown: float | None = None) -> SentAnswer:
        offered = " | ".join(question.answers)
        lines = [question.text, question.details, question.link, f"Answers: {offered}"]
        body = "\n".join(line for line in lines if line)
        prepared = PackManifest.prepare(Manifest(text=f"{answer}\n\n{body}"))
        destination = Mailbox(guardian=question.guardian)
        with stage_pack(self.files, prepared) as pack:
            self.files.publish(pack.folder, pack.id)
            with self.index.transaction() as db:
                earlier = self._latest(db, [question.id]).get(question.id)
                if earlier is None or not earlier.current(question.confirmed.timestamp()):
                    if earlier is not None and earlier.done_at is not None and shown is not None and shown < earlier.done_at:
                        self.files.release([pack.id])
                        raise PostError("The question has changed. Nothing was sent.", code="missing")
                    insert_letter(
                        db,
                        letter_id=pack.id,
                        source="",
                        source_session="",
                        destination=destination,
                        message_id=question.id,
                        first_line=answer,
                        digest=pack.digest,
                        size=prepared.manifest.size,
                        at=self.clock(),
                        reply_session=question.session,
                        source_name="Dashboard",
                        authority="order",
                    )
                    earlier = None
            if earlier is not None:
                self.files.release([pack.id])
        result = earlier or SentAnswer(answer, "new")
        if result.state == "new":
            self.notice(destination, question.session)
        return result

    def sent(self, ids: Iterable[str]) -> dict[str, SentAnswer]:
        with self.index.connection() as db:
            return self._latest(db, list(ids))

    @staticmethod
    def _latest(db: sqlite3.Connection, ids: list[str]) -> dict[str, SentAnswer]:
        rows = db.execute("SELECT * FROM letters WHERE message_id IN (SELECT value FROM json_each(?)) ORDER BY sequence", [json.dumps(ids)])
        letters = [envelope(row) for row in rows]
        return {letter.message_id: SentAnswer(letter.first_line, letter.state, letter.done_at) for letter in letters if letter.dashboard_order}
