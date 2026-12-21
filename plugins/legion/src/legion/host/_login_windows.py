import base64
import subprocess
from contextlib import suppress
from hashlib import sha256
from os import getenv
from pathlib import Path
from time import monotonic, sleep
from xml.sax.saxutils import escape

import psutil

from legion.core._home import same_path
from legion.host._host import ALREADY_STOPPED, STOPPED, Result
from legion.host._login import (
    ALREADY_REGISTERED,
    ALREADY_UNREGISTERED,
    REGISTERED,
    STOP_BEFORE_REGISTER,
    UNREGISTERED,
    LoginSettings,
    SystemTool,
)


class TaskSchedulerLogin:
    def __init__(self, settings: LoginSettings, tool: SystemTool) -> None:
        self.settings = settings
        self.python = settings.python.with_name("pythonw.exe")
        self.tool = tool

    def definition(self) -> str:
        arguments = subprocess.list2cmdline([*self.settings.arguments(), "--supervise"])
        xml = f"""<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Legion service at login (__LEGION_DEFINITION_HASH__)</Description></RegistrationInfo>
  <Triggers><LogonTrigger><UserId>__LEGION_SID__</UserId></LogonTrigger></Triggers>
  <Principals><Principal id="Owner">
    <UserId>__LEGION_SID__</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel>
  </Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT1M</Interval><Count>3</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Owner"><Exec>
    <Command>{escape(str(self.python))}</Command><Arguments>{escape(arguments)}</Arguments>
  </Exec></Actions>
</Task>"""
        digest = sha256(xml.encode("utf-8")).hexdigest()[:12]
        return xml.replace("__LEGION_DEFINITION_HASH__", digest, 1)

    def _call(self, script: str, definition: str = "") -> int:
        # Use the native Task Scheduler API for stable statuses without parsing localized tool messages.
        prefix = rf"""
$ErrorActionPreference = 'Stop'
function Get-HResult($errorRecord) {{
    $exception = $errorRecord.Exception
    while ($null -ne $exception.InnerException) {{ $exception = $exception.InnerException }}
    $exception.HResult
}}
try {{
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$name = '{self.settings.name}.' + $sid
$scheduler = New-Object -ComObject Schedule.Service
$scheduler.Connect()
$folder = $scheduler.GetFolder('\')
$task = $null
try {{ $task = $folder.GetTask($name) }}
catch {{
    if ((Get-HResult $_) -ne -2147024894) {{ throw }}
}}
"""
        suffix = "\n} catch { exit (Get-HResult $_) }"
        encoded = base64.b64encode((prefix + script + suffix).encode("utf-16-le")).decode("ascii")
        xml = base64.b64encode(definition.encode("utf-8")).decode("ascii")
        powershell = Path(getenv("SYSTEMROOT", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        code = self.tool([str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], input_text=xml).returncode
        return code - 2**32 if code >= 2**31 else code

    def status(self) -> str:
        code = self._call("""
if ($null -eq $task -or -not $task.Enabled) { exit 3 }
$program = ([xml]$task.Xml).Task.Actions.Exec.Command
if (-not $program -or -not (Test-Path -LiteralPath $program -PathType Leaf)) { exit 5 }
""")
        return {0: "enabled", 3: "disabled", 5: "broken"}.get(code, f"unavailable (HRESULT {code})")

    def register(self, *, running: bool = False) -> Result:
        if any(marker in str(path) for path in (self.settings.home, self.settings.python) for marker in ("%", "$(")):
            return Result(code=2, message="Legion home or Python path contains % or $(, which Task Scheduler expands")
        if not self.python.is_file():
            return Result(code=2, message="Legion service needs pythonw.exe beside Python to register")
        code = self._call(
            ("$running = $true\n" if running else "$running = $false\n")
            + """
$created = $null -eq $task
$wasEnabled = -not $created -and $task.Enabled
if ($running -and -not $wasEnabled) { exit 4 }

$xml = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadToEnd()))
$xml = $xml.Replace('<UserId>__LEGION_SID__</UserId>', "<UserId>$sid</UserId>")
$description = ([xml]$xml).Task.RegistrationInfo.Description
$sameDefinition = -not $created -and ($task.Definition.RegistrationInfo.Description -ceq $description)
if ($sameDefinition -and $wasEnabled -and $running) { exit 3 }
if (-not $sameDefinition) {
    $task = $folder.RegisterTask($name, $xml, 6, $sid, $null, 3, $null)
} elseif (-not $wasEnabled) { $task.Enabled = $true }
if ($running) { exit 0 }
try { $null = $task.Run($null) }
catch {
    $failureCode = Get-HResult $_
    try {
        if ($created) { $folder.DeleteTask($name, 0) }
        elseif (-not $wasEnabled) { $task.Enabled = $false }
    } catch {}
    exit $failureCode
}
""",
            self.definition(),
        )
        if code == 3:
            return ALREADY_REGISTERED
        if code == 4:
            return STOP_BEFORE_REGISTER
        return REGISTERED if code == 0 else Result(code=2, message=f"Task Scheduler could not register the Legion service (HRESULT {code})")

    def stop(self) -> Result:
        code = self._call("""
if ($null -eq $task) { exit 3 }
try { $task.Stop(0) }
catch {
    if ((Get-HResult $_) -ne 0x8004130B) { throw }
}
$deadline = [DateTime]::UtcNow.AddSeconds(5)
while ($task.GetInstances(0).Count -gt 0) {
    if ([DateTime]::UtcNow -ge $deadline) { exit 1460 }
    Start-Sleep -Milliseconds 50
}
""")
        if code == 3:
            return ALREADY_STOPPED
        if code != 0:
            return Result(code=2, message=f"Task Scheduler could not stop the Legion service (HRESULT {code})")
        try:
            # Task Scheduler can stop the venv launcher while its pythonw process survives.
            parents = _host_processes(self.settings, supervise=True)
            for parent in parents:
                with suppress(psutil.NoSuchProcess):
                    parent.terminate()
            _, alive = psutil.wait_procs(parents, timeout=5)
        except psutil.Error:
            return Result(code=2, message="Legion service parent exit could not be confirmed")
        if alive:
            return Result(code=2, message="Legion service parent did not exit in time")
        return STOPPED

    def unregister(self) -> Result:
        code = self._call("""
if ($null -eq $task) { exit 3 }
$task.Enabled = $false
try { $task.Stop(0) }
catch {
    # The task can already be stopped, including after a clean host exit.
    if ((Get-HResult $_) -ne 0x8004130B) { throw }
}
$folder.DeleteTask($name, 0)
""")
        if code == 3:
            return ALREADY_UNREGISTERED
        return UNREGISTERED if code == 0 else Result(code=2, message=f"Task Scheduler could not remove the Legion service (HRESULT {code})")


def _host_processes(settings: LoginSettings, *, supervise: bool) -> list[psutil.Process]:
    prefix = settings.arguments()[:-1]
    suffix = ["--supervise"] if supervise else []
    owner = psutil.Process().username().casefold()
    name = "pythonw.exe" if supervise else "python.exe"
    matches: list[psutil.Process] = []
    for process in psutil.process_iter():
        try:
            if process.name().casefold() != name or process.username().casefold() != owner:
                continue
            args = process.cmdline()[1:]
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        home_index = len(prefix)
        if len(args) == home_index + 1 + len(suffix) and args[:home_index] == prefix and args[home_index + 1 :] == suffix and same_path(Path(args[home_index]), settings.home):
            matches.append(process)
    return matches


def wait_for_host_exit(settings: LoginSettings) -> bool:
    try:
        _, alive = psutil.wait_procs(_host_processes(settings, supervise=False), timeout=5)
    except psutil.Error:
        return False
    return not alive


def supervise(settings: LoginSettings) -> int:
    # Task Scheduler retries launch failures. A waited-for child lets us observe Python's exit.
    failures = 0
    while failures < 5:
        started = monotonic()
        result = subprocess.run([str(settings.python), *settings.arguments()], check=False)
        if result.returncode == 0:
            return 0
        if monotonic() - started >= 60:
            failures = 0
        failures += 1
        if failures < 5:
            sleep(2)  # wait-ok: delay before relaunching a crashed host
    return 1
