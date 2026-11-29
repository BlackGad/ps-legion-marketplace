"""Set the three Legion manifest versions in a disposable playground checkout."""

import argparse
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    args = parser.parse_args()
    root = Path("plugins/legion")
    paths = [root / name for name in ("plugin.json", ".claude-plugin/plugin.json", ".codex-plugin/plugin.json")]
    manifests = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    for path, manifest in zip(paths, manifests, strict=True):
        manifest["version"] = args.version
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Set all three Legion manifests to {args.version}.")


if __name__ == "__main__":
    main()
