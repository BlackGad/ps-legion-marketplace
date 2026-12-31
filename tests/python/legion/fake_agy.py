import json
import os
import sys
from pathlib import Path


if __name__ == "__main__":
    args = sys.argv[2:]
    assert (Path.home() / "fixed-login").is_file()
    assert os.environ["AGY_CLI_DISABLE_AUTO_UPDATE"] == "true"
    if args == ["--version"]:
        print("1.6.7")
    elif args == ["login"]:
        assert "LEGION_LAUNCH_ID" not in os.environ
    elif args == ["usage", "--json"]:
        if not (fixture := os.environ.get("FAKE_AGY_USAGE")):
            sys.exit("Error: Please sign in to view account usage. Launch the CLI without arguments to sign in.")
        print("Warning: check for updates later.", file=sys.stderr)
        sys.stdout.buffer.write(Path(fixture).read_bytes())
    elif args[:1] == ["-p"]:
        (Path.home() / "agy-started").touch()
        run = Path(os.environ["LEGION_TASK"]).parent
        assert Path.cwd().samefile(run / "repo")
        assert not sys.stdin.read()
        assert str(run / "brief.md") in args[1]
        assert "Name every refused action in your report." in args[1]
        assert args[args.index("--add-dir") + 1] == str(run)
        assert args[args.index("--model") + 1] == "gemini-4-neon-low"
        assert args[args.index("--output-format") + 1] == "json"
        assert "--no-server" in args
        assert "--dangerously-skip-permissions" in args
        assert json.loads(args[args.index("--settings") + 1]) == {"useG1Credits": False}
        for skill in ("legion-member", "legion-agy"):
            folder = Path(__file__).resolve().parents[3] / "plugins/legion/skills" / skill
            assert str(folder / "SKILL.md") in args[1]
        (run / "out/report.md").write_text("Task complete", encoding="utf-8")
        print(json.dumps({"conversation_id": "example", "status": "SUCCESS", "response": "Done", "duration_seconds": 1, "num_turns": 1, "usage": {}}))
    else:
        raise SystemExit("unexpected agy command")
