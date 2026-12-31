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
        run = Path(os.environ["LEGION_TASK"]).parent
        assert Path.cwd().samefile(run / "repo")
        assert not sys.stdin.read()
        assert str(run / "brief.md") in args[1]
        assert "Name every refused action in your report." in args[1]
        assert "--add-dir" not in args
        assert args[args.index("--model") + 1] == "gemini-4-neon-low"
        assert args[args.index("--output-format") + 1] == "json"
        assert "--no-server" in args
        assert "--dangerously-skip-permissions" not in args
        settings = json.loads(args[args.index("--settings") + 1])
        assert settings["useG1Credits"] is False
        assert settings["agentMode"] == ""
        assert settings["allowNonWorkspaceAccess"] is False
        assert settings["toolPermission"] == "request-review"
        rules = settings["permissions"]
        assert set(rules["deny"]) == {"command(*)", "mcp(*)", "read_url(*)", "execute_url(*)"}
        assert not rules["ask"]
        grants = {f"read_file({run})", *(f"write_file({run / name})" for name in ("repo", "out", "tmp"))}
        for skill in ("legion-member", "legion-agy"):
            folder = Path(__file__).resolve().parents[3] / "plugins/legion/skills" / skill
            assert str(folder / "SKILL.md") in args[1]
            grants.add(f"read_file({folder})")
        assert set(rules["allow"]) == grants
        reply = os.environ.get("FAKE_AGY_REPLY")
        if reply == "error":
            print(json.dumps({"status": "ERROR", "response": "Unknown model"}))
            sys.exit("Unknown model")
        Path("edit.txt").write_bytes(b"edit")
        if reply in ("missing", "empty"):
            if reply == "empty":
                (run / "out/report.md").touch()
            print(json.dumps({"status": "SUCCESS", "response": "", "denied_actions": [{"action": "write_file", "display_name": "Edit"}]}))
            print("write_file denied", file=sys.stderr)
            sys.exit(0)
        (run / "out/report.md").write_text("Command refused", encoding="utf-8")
        print(json.dumps({"conversation_id": "example", "status": "SUCCESS", "response": "Done", "duration_seconds": 1, "num_turns": 1, "usage": {}}))
    else:
        raise SystemExit("unexpected agy command")
