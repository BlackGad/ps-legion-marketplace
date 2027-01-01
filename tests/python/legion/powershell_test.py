import base64

# Windows PowerShell adds machine-wide modules during startup. Limit discovery before the first command.
POWERSHELL_STARTUP = r"""if ($PSVersionTable.PSEdition -eq 'Desktop') { $env:PSModulePath = "$PSHOME\Modules" }"""


def powershell_test_command(command: str) -> str:
    return f"{POWERSHELL_STARTUP}; {command}"


def powershell_test_encoded_command(command: str) -> str:
    script = base64.b64decode(command).decode("utf-16-le")
    return base64.b64encode(powershell_test_command(script).encode("utf-16-le")).decode("ascii")
