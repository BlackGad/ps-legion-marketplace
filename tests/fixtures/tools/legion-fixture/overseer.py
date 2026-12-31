import json
import sys

from pydantic import BaseModel, Field


class OverseerOptions(BaseModel):
    compact: bool = Field(False, title="Compact", description="Open the sample window in compact mode.")


if __name__ == "__main__":
    request = json.load(sys.stdin)
    options = OverseerOptions.model_validate(request["options"])
    thread = request["thread"]
    chat = ["reopen", thread] if thread else []
    compact = ["--compact"] if options.compact else []
    args = [*chat, *request["arguments"], "studio", *compact, request["prompt"]]
    print(json.dumps({"args": args, "thread": thread}))
