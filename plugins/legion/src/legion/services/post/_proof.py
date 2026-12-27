# Proves Post by use: a letter to a mailbox that nothing else reads is sent, read and removed.
from pathlib import Path
from uuid import uuid4

from legion.services.post._error import PostError
from legion.services.post._inbox_models import InboxSelection
from legion.services.post._letters import Letters
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest
from legion.services.post._owner_inbox import OwnerInbox
from legion.services.post._reader import Reader

_SENDER = "legion-proof"
_TEXT = "Legion proves that letters work."


def prove_letters(letters: Letters, inbox: OwnerInbox, home: Path) -> None:
    # The folder never exists, so no session reads this repository mailbox.
    repository = home / ".legion" / "proof-mailbox"
    reader = Reader(_SENDER, _SENDER, _SENDER, frozenset({repository}))
    with letters.upload(reader, Mailbox(repository=repository), uuid4().hex, Manifest(text=_TEXT)) as upload:
        pass
    assert upload.letter_id is not None
    letter = letters.fetch(reader, upload.letter_id)
    removed = inbox.change(InboxSelection(letter_id=upload.letter_id, revision=letter.envelope.revision), "delete")
    if letter.manifest.text != _TEXT or not removed:
        raise PostError("The test letter did not come back as it was sent")
