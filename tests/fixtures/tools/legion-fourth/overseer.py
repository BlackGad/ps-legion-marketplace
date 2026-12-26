import json
import sys

from pydantic import BaseModel


class OverseerOptions(BaseModel):
    pass


if __name__ == "__main__":
    request = json.load(sys.stdin)
    OverseerOptions.model_validate(request["options"])
    channel = request["channel"]
    separator = [channel["separator"]] if channel["separator"] else []
    args = [*request["arguments"], *channel["arguments"], "--interactive", "space value", *separator, request["prompt"]]
    print(json.dumps({"args": args, "thread": None}))
