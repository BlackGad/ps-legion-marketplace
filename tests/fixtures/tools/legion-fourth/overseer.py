import json
import sys

from pydantic import BaseModel


class OverseerOptions(BaseModel):
    pass


if __name__ == "__main__":
    request = json.load(sys.stdin)
    OverseerOptions.model_validate(request["options"])
    args = [*request["arguments"], "--interactive", "space value", request["prompt"]]
    print(json.dumps({"args": args, "thread": None}))
