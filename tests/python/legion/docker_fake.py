# The fake docker and devcontainer: they log each call and answer from files in FAKE_STATE.

import json
import os
import sys
from pathlib import Path

state = Path(os.environ["FAKE_STATE"])
name, *args = sys.argv[1:]
with (state / "calls.jsonl").open("a", encoding="utf-8") as log:
    log.write(json.dumps([name, *args]) + "\n")
# docker takes its engine as a leading --host option.
if args[:1] == ["--host"]:
    args = args[2:]
image = json.loads((state / "image.json").read_text(encoding="utf-8"))
if name == "devcontainer":
    print("0.0.0")
elif args[:2] == ["context", "inspect"]:
    print((state / "endpoint").read_text(encoding="utf-8") if (state / "endpoint").exists() else "unix:///var/run/docker.sock")
elif args[:2] == ["image", "inspect"]:
    if args[2] != image["Id"]:
        print("Error: No such image", file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps([image]))
elif args[:1] == ["build"]:
    if (state / "fail-build").exists():
        print("build failed", file=sys.stderr)
        raise SystemExit(1)
    Path(args[args.index("--iidfile") + 1]).write_text(image["Id"], encoding="utf-8")
else:
    raise SystemExit(2)
