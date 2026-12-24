from dataclasses import dataclass

from legion.services.post._topic_data import OutsideReceipt, SendReceipt
from legion.services.post._upload import Upload


@dataclass
class Submission[R: (OutsideReceipt, SendReceipt)]:
    upload: Upload
    receipt: R | None = None
