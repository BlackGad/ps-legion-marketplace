import base64
import subprocess
import tempfile
from pathlib import Path


# Breakpoint actions run before the statement and send no debugging text to the
# child's stdout. WinPS sends Set-PSDebug's line trace there even with 5> applied.
TRACE_SETUP = r"""
function Add-LegionTestTraceLine($Text) {
    [IO.File]::AppendAllText($legionTraceLines, $Text + [Environment]::NewLine)
}
Add-LegionTestTraceLine 'Configure PowerShell engine trace'
[Diagnostics.Trace]::AutoFlush = $true
Set-TraceSource -Name CommandDiscovery,Modules,FileSystemProvider,PathResolution -Option All -FilePath $legionTraceEngine
Add-LegionTestTraceLine 'Register PowerShell statement breakpoints'
foreach ($legionTraceScript in $legionTraceScripts) {
    $legionTraceCount = [IO.File]::ReadAllLines($legionTraceScript).Length
    if ($legionTraceCount) {
        $null = Set-PSBreakpoint -Script $legionTraceScript -Line (1..$legionTraceCount) -Action {
            $frame = (Get-PSCallStack)[1]
            $name = [IO.Path]::GetFileName($frame.ScriptName)
            Add-LegionTestTraceLine ('{0}:{1} {2}' -f $name, $frame.ScriptLineNumber, $frame.Position.Text)
        }
    }
}
Add-LegionTestTraceLine 'Invoke PowerShell test script'
"""


def ps_literal(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


class PowerShellTrace:
    def __init__(self, runtime: str, scratch: Path) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="ps-trace-", dir=scratch)) if Path(runtime).name.lower() == "powershell.exe" else None

    def command(self, args: list[str], *sources: Path, file_exit: bool = False) -> list[str]:
        if self.root is None:
            return args
        option_index = next(index for index, arg in enumerate(args) if arg in ("-File", "-Command", "-EncodedCommand"))
        option, target, *arguments = args[option_index:]
        if option == "-File":
            script = Path(target)
            parameters = " ".join(arg if arg.startswith("-") else ps_literal(arg) for arg in arguments)
        else:
            script = self.root / "command.ps1"
            source = base64.b64decode(target).decode("utf-16-le") if option == "-EncodedCommand" else target
            script.write_text(source, encoding="utf-8-sig")
            parameters = ""
        scripts = ", ".join(ps_literal(path) for path in dict.fromkeys((script, *sources)))
        wrapper = (
            f"$legionTraceLines = {ps_literal(self.root / 'statements.txt')}\n"
            f"$legionTraceEngine = {ps_literal(self.root / 'engine.txt')}\n"
            f"$legionTraceScripts = @({scripts})\n"
            f"{TRACE_SETUP}\n"
            f"& {ps_literal(script)} {parameters}\n"
        )
        wrapper += "$legionTraceSucceeded = $?\n"
        if option == "-EncodedCommand" or file_exit:
            wrapper += "if ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE }\n"
        wrapper += "if (-not $legionTraceSucceeded) { exit 1 }\n"
        if option == "-EncodedCommand":
            encoded = base64.b64encode(wrapper.encode("utf-16-le")).decode("ascii")
            return [*args[:option_index], option, encoded]
        launcher = self.root / "launch.ps1"
        launcher.write_text(wrapper, encoding="utf-8-sig")
        return [*args[:option_index], "-File", str(launcher)]

    def tails(self) -> str:
        if self.root is None:
            return ""
        blocks = []
        for label, filename in (("PowerShell statement trace", "statements.txt"), ("PowerShell engine trace", "engine.txt")):
            try:
                with (self.root / filename).open("rb") as stream:
                    end = stream.seek(0, 2)
                    size = min(end, 64 * 1024)
                    stream.seek(end - size)
                    tail = "\n".join(stream.read(size).decode("utf-8", errors="replace").splitlines()[-40:])
            except OSError as error:
                tail = f"(unavailable: {error.strerror})"
            blocks.append(f"{label} (last 40 lines)\n{tail or '(empty)'}")
        return "\n" + "\n".join(blocks)

    def run(
        self, args: list[str], *sources: Path, env: dict[str, str], timeout: float, cwd: Path | None = None, input: bytes | None = None, file_exit: bool = False
    ) -> subprocess.CompletedProcess[bytes]:
        command = self.command(args, *sources, file_exit=file_exit)
        if self.root is None:
            return subprocess.run(command, env=env, cwd=cwd, timeout=timeout, input=input, capture_output=True, check=False)
        with subprocess.Popen(command, env=env, cwd=cwd, stdin=subprocess.PIPE if input is not None else None, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            try:
                stdout, stderr = child.communicate(input, timeout=timeout)
            except subprocess.TimeoutExpired:
                status = child.poll()
                details = self.tails()
                child.kill()
                raise AssertionError(f"PowerShell timed out after {timeout:g}s (exit {status}){details}") from None
        return subprocess.CompletedProcess(args, child.returncode, stdout, stderr)
