import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from legion.services.post._mail_index import MailIndex, insert_letter
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._staged_pack import PackManifest, stage_pack

if TYPE_CHECKING:
    from legion.services.dashboard._models import DashboardNeed


_LATEST = """SELECT message_id, first_line, state, done_at FROM letters WHERE sequence IN (
    SELECT max(sequence) FROM letters WHERE source = '' AND source_channel IS NULL AND authority = 'order'
        AND message_id IN (SELECT value FROM json_each(?)) GROUP BY message_id
)"""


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

    def send(self, question: "DashboardNeed", answer: str) -> SentAnswer:
        offered = " | ".join(question.answers)
        lines = [question.text, question.details, question.link, f"Answers: {offered}"]
        body = "\n".join(line for line in lines if line)
        prepared = PackManifest.prepare(Manifest(text=f"{answer}\n\n{body}"))
        destination = Mailbox(guardian=question.guardian)
        with stage_pack(self.files, prepared) as pack:
            self.files.publish(pack.folder, pack.id)
            with self.index.transaction() as db:
                row = db.execute(_LATEST, [json.dumps([question.id])]).fetchone()
                earlier = SentAnswer(row["first_line"], row["state"], row["done_at"]) if row is not None else None
                if earlier is None or not earlier.current(question.confirmed.timestamp()):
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
                        dashboard_answer=True,
                    )
                    earlier = None
            if earlier is not None:
                self.files.release([pack.id])
        result = earlier or SentAnswer(answer, "new")
        if result.state == "new":
            self.notice(destination, question.session)
        return result

    def sent(self, ids: Iterable[str]) -> dict[str, SentAnswer]:
        requested = list(ids)
        if not requested:
            return {}
        with self.index.connection() as db:
            return {row["message_id"]: SentAnswer(row["first_line"], row["state"], row["done_at"]) for row in db.execute(_LATEST, [json.dumps(requested)])}
