import base64
import subprocess
from time import monotonic, sleep
from xml.sax.saxutils import escape

from legion.host._host import Result
from legion.host._login import (
    ALREADY_REGISTERED,
    ALREADY_UNREGISTERED,
    REGISTERED,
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
        return f"""<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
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

    def _call(self, script: str, definition: str = "") -> int:
        # Use the native Task Scheduler API for stable statuses without parsing localized tool messages.
        prefix = rf"""
$ErrorActionPreference = 'Stop'
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$name = '{self.settings.name}.' + $sid
$scheduler = New-Object -ComObject Schedule.Service
$scheduler.Connect()
$folder = $scheduler.GetFolder('\')
$task = $null
try {{ $task = $folder.GetTask($name) }}
catch {{
    if ($_.Exception.InnerException.HResult -ne -2147024894) {{ throw }}
}}
"""
        encoded = base64.b64encode((prefix + script).encode("utf-16-le")).decode("ascii")
        xml = base64.b64encode(definition.encode("utf-8")).decode("ascii")
        return self.tool(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], input_text=xml).returncode

    def enabled(self) -> bool:
        code = self._call("if ($null -eq $task -or -not $task.Enabled) { exit 3 }")
        if code not in (0, 3):
            raise OSError("Task Scheduler could not check the Legion login entry")
        return code == 0

    def register(self) -> Result:
        if not self.python.is_file():
            return Result(code=2, message="Legion service needs pythonw.exe beside Python to register")
        code = self._call(
            """
$created = $null -eq $task
if ($created) {
    $xml = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadToEnd()))
    $xml = $xml.Replace('<UserId>__LEGION_SID__</UserId>', "<UserId>$sid</UserId>")
    $task = $folder.RegisterTask($name, $xml, 2, $sid, $null, 3, $null)
} elseif ($task.Enabled) { exit 3 }
else { $task.Enabled = $true }
try { $null = $task.Run($null) }
catch {
    if ($created) { $folder.DeleteTask($name, 0) }
    else { $task.Enabled = $false }
    throw
}
""",
            self.definition(),
        )
        if code == 3:
            return ALREADY_REGISTERED
        return REGISTERED if code == 0 else Result(code=2, message="Task Scheduler could not register the Legion service")

    def unregister(self) -> Result:
        code = self._call("""
if ($null -eq $task) { exit 3 }
$task.Enabled = $false
if ($task.GetInstances(0).Count -gt 0) { $task.Stop(0) }
$folder.DeleteTask($name, 0)
""")
        if code == 3:
            return ALREADY_UNREGISTERED
        return UNREGISTERED if code == 0 else Result(code=2, message="Task Scheduler could not remove the Legion service")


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
