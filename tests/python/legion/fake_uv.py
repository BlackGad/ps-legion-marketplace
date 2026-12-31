# Record uv tool changes without touching an interpreter or shell profile.

import json
import os
import runpy
import sys
import time
from pathlib import Path

from fake_cli import log_call, stall, write_shim

if sys.platform == "win32":
    from distlib.scripts import ScriptMaker


def main(args: list[str]) -> int:
    if args[0] == "--no-python-downloads":
        return packages(args[1:])
    state_file = Path(os.environ["FAKE_UV_STATE"])
    log_call(state_file.with_suffix(".log"), args)
    group, *operands = args
    if group == "tool":
        verb, *operands = operands
    elif group == "export":
        verb = group
    else:
        raise ValueError(f"unexpected uv arguments: {args}")
    if os.environ.get("FAKE_UV_STALL") == verb:
        stall(Path(os.environ["LEGION_HOME"]) / "uv-stall-pid")
    if verb in ("install", "uninstall") and (module := os.environ.get("FAKE_UV_REMOVE_MODULE")):
        Path(module).unlink()
    if os.environ.get("FAKE_UV_FAIL") == verb:
        print("Preparing uv tool command...", flush=True)
        print(os.environ.get("FAKE_UV_DIAGNOSTIC", f"fake uv: {verb} failed"), file=sys.stderr)
        return 1

    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
    if verb == "list":
        if "version" in state:
            print(f"legion v{state['version']}\n- legion")
    elif verb == "dir":
        print(os.environ["UV_TOOL_BIN_DIR" if operands == ["--bin"] else "UV_TOOL_DIR"])
    elif verb == "export":
        assert (Path.cwd() / "plugin.json").is_file()
        print("fake-dependency==1.0.0")
    elif verb == "install":
        install(state_file, operands)
    elif verb == "uninstall":
        assert operands == ["legion"]
        state_file.unlink()
        bin_dir = Path(os.environ["UV_TOOL_BIN_DIR"])
        (bin_dir / ("legion.exe" if sys.platform == "win32" else "legion")).unlink(missing_ok=True)
    elif verb == "update-shell":
        if sys.platform == "win32":
            Path(os.environ["LEGION_TEST_USER_PATH_FILE"]).write_text(os.environ["UV_TOOL_BIN_DIR"], encoding="utf-8")
        else:
            state_file.with_suffix(".path").write_text(os.environ["PATH"], encoding="utf-8")
    else:
        raise ValueError(f"unexpected uv arguments: {args}")
    return 0


def packages(args: list[str]) -> int:
    operation = args[0]
    if operation == "venv":
        assert args[1:3] == ["--relocatable", "--python"]
        folder = Path(args[4])
        python = folder / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        python.parent.mkdir()
        python.touch()
        return 0
    assert args[:3] == ["pip", "install", "--python"]
    assert args[4] == "--"
    folder = Path(args[3]).parent.parent
    (folder / "installing").write_text(str(os.getpid()))
    if release := os.environ.get("FAKE_UV_PACKAGE_RELEASE"):
        while not Path(release).is_file():
            time.sleep(0.05)  # wait-ok: fake uv stays busy until its test releases or kills it
    if diagnostic := os.environ.get("FAKE_UV_PACKAGE_FAIL"):
        print(f"{diagnostic}: https://example.invalid/private-diagnostic", file=sys.stderr)
        return 1
    (folder / "installed").write_text("\n".join(args[5:]))
    return 0


def install(state_file: Path, operands: list[str]) -> None:
    spec, flag, constraints, reinstall = operands
    location, separator, extra = spec.rpartition("[")
    assert separator
    assert extra in ("mcp]", "mcp,host]")
    assert (flag, reinstall) == ("--constraints", "--reinstall")
    assert "fake-dependency==1.0.0" in Path(constraints).read_text(encoding="utf-8")
    root = Path(location)
    version = json.loads((root / "plugin.json").read_text(encoding="utf-8"))["version"]
    state_file.write_text(json.dumps({"version": version, "source": str(root)}), encoding="utf-8")
    bin_dir = Path(os.environ["UV_TOOL_BIN_DIR"])
    if os.environ.get("FAKE_UV_MISSING_ENTRY"):
        (bin_dir / ("legion.exe" if sys.platform == "win32" else "legion")).unlink(missing_ok=True)
    elif sys.platform == "win32":
        bin_dir.mkdir(parents=True, exist_ok=True)
        maker = ScriptMaker(None, str(bin_dir))
        maker.variants.discard("X.Y")
        maker.clobber = True
        maker.make("legion = legion.cli:main")
    else:
        write_shim(bin_dir, "legion", Path(__file__))


if __name__ == "__main__":
    if sys.argv[1] == "legion":
        del sys.argv[1]
        runpy.run_module("legion.cli", run_name="__main__")
    assert sys.argv[1] == "uv"
    raise SystemExit(main(sys.argv[2:]))
