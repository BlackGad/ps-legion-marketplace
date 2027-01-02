import json
import os
import sys
from pathlib import Path


SESSION = "13131313-1313-1313-1313-131313131313"


if __name__ == "__main__":
    profile, *args = sys.argv[2:]
    assert profile.startswith("--gemini_dir=")
    folder = Path(profile.removeprefix("--gemini_dir="))
    assert folder.is_absolute()
    if args != ["--version"]:
        assert folder.parts[-3:] == (".legion", "agents", "agy-a")
        folder.mkdir(parents=True, exist_ok=True)
    assert os.environ["AGY_CLI_DISABLE_AUTO_UPDATE"] == "true"
    if args == ["--version"]:
        print("1.6.7")
    elif args == ["login"]:
        assert "LEGION_LAUNCH_ID" not in os.environ
    elif args == ["login", "--status"]:
        print("Signed in as MEMBER@example.invalid (Google OAuth).")
    elif args == ["logout"]:
        pass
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
        assert args[args.index("--output-format") + 1] == "stream-json"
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
        if reply == "resumed":
            assert args[args.index("--conversation") + 1] == SESSION
        else:
            assert "--conversation" not in args
        print(json.dumps({"event": "init", "conversation_id": SESSION, "init": {"permission_mode": "request-review"}}))
        if reply == "error":
            print(json.dumps({"event": "result", "result": {"status": "ERROR", "response": "Unknown model"}}))
            sys.exit("Unknown model")
        Path("edit.txt").write_bytes(b"edit")
        if reply in ("missing", "empty"):
            if reply == "empty":
                (run / "out/report.md").touch()
            print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "", "denied_actions": [{"action": "write_file"}]}}))
            print("write_file denied", file=sys.stderr)
            sys.exit(0)
        (run / "out/report.md").write_text("Command refused", encoding="utf-8")
        step = {"state": "ERROR", "step_type": "tool", "tool_name": "run_command", "tool_info": {"error": {"message": "permission check failed"}}}
        print(json.dumps({"event": "step_update", "step_update": step}))
        print(json.dumps({"event": "result", "result": {"conversation_id": SESSION, "status": "SUCCESS", "response": "Done"}}))
    else:
        raise SystemExit("unexpected agy command")
