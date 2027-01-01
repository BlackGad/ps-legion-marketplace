# PowerShell cases for remote.ps1, written to a scratch folder by test_remote_script.py.

from powershell_test import POWERSHELL_STARTUP

HARNESS = (
    r"""
param([string]$Scenario)
"""
    + POWERSHELL_STARTUP
    + r"""

class InvalidPasswordException : System.Exception {}

$ErrorActionPreference = 'Stop'
. $env:REMOTE_SCRIPT -NoRun

function Assert-Decision {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) { throw $Message }
}

function Assert-Refusal {
    param([scriptblock]$Action, [string]$Message)
    try { & $Action } catch {
        Assert-Decision ($_.Exception.Message -like "*$Message*") $_.Exception.Message
        return
    }
    throw "Expected refusal: $Message"
}

switch ($Scenario) {
    'menu' {
        function Test-RemoteAdministrator { return $true }
        function Read-Host {
            param($Prompt)
            Write-Host $Prompt
            if ($Prompt -eq 'Choose 1 or 2.') { return $script:choice }
            if ($Prompt -eq 'Install OpenSSH Server on REMOTE? [y/N]') { return 'n' }
            return ''
        }
        function Get-Service {}
        function Remove-RemoteWorker { param($Name) return "Remove $Name" }
        $script:choice = '1'
        $output = @(Invoke-RemoteSetup 6>&1 | ForEach-Object { [string]$_ })
        $expected = @(
            '1. Set up this computer as a Legion worker'
            '2. Remove the worker user'
            'Choose 1 or 2.'
            'Setup creates a separate user on this computer.'
            'Legion signs in as that user to work away from your own files.'
            'Worker user name (press Enter for legion)'
        )
        Assert-Decision (($output[0..5] -join "`n") -ceq ($expected -join "`n")) 'Explain setup, the separate user and the default name.'
        $script:choice = '2'
        $output = @(Invoke-RemoteSetup 6>&1 | ForEach-Object { [string]$_ })
        Assert-Decision ($output[3] -ceq 'Which worker user do you want to remove? [legion]' -and $output[-1] -ceq 'Remove legion') 'Ask which user to remove and default to legion.'
        Assert-Refusal { Invoke-RemoteSetup -PublicKey '' } 'A HOST public key applies only to setup.'
    }
    'key' {
        $bytes = [byte[]](@(0, 0, 0, 11) + [Text.Encoding]::ASCII.GetBytes('ssh-ed25519') + @(0, 0, 0, 32) + @(1..32))
        $body = [Convert]::ToBase64String($bytes)
        Assert-Decision (Test-RemoteKey "ssh-ed25519 $body host key") 'A public key with a comment should pass.'
        Assert-Decision (Test-RemoteKey 'ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAAABAESNFY=') 'An RSA public key should pass.'
        Assert-Decision (-not (Test-RemoteKey "ssh-ed25519 $body`nssh-ed25519 $body")) 'Reject more than one line.'
        Assert-Decision (-not (Test-RemoteKey "ssh-rsa $body")) 'Reject a mismatched key type.'
        Assert-Decision (-not (Test-RemoteKey 'ssh-ed25519 not_a_key')) 'Reject malformed base64.'
        Assert-Decision (-not (Test-RemoteKey '-----BEGIN OPENSSH PRIVATE KEY-----')) 'Reject private keys.'
    }
    'authorized_keys' {
        $key = 'ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAAABAESNFY='
        function Read-Host { return "$key new comment$lineEnding" }
        function Set-RemoteKeyPermissions {
            param($Path, $UserSid)
            Assert-Decision ((Test-Path -LiteralPath $Path -PathType Leaf) -and $UserSid -eq 'worker-sid') 'Lock the regular authorized_keys file.'
        }
        $profilePath = Join-Path (Get-Location) 'profile'
        $ssh = Join-Path $profilePath '.ssh'
        New-Item -Path $ssh -ItemType Directory | Out-Null
        $file = Join-Path $ssh 'authorized_keys'
        $other = 'ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAAABAECAwQ='
        $comment = '# Caf' + [char]0xE9 + " $key"
        $restricted = 'command="echo ' + $key + ' inside \"a command\"",restrict'
        $otherLine = "$restricted $other $key"
        $previous = "$comment`n$otherLine`n$otherLine"
        foreach ($lineEnding in @('', "`r`n")) {
            [IO.File]::WriteAllText($file, $previous)
            $output = @(Add-RemoteAuthorizedKey $profilePath 'worker-sid' 6>&1 | ForEach-Object { [string]$_ })
            foreach ($hint in @(
                'HOST is the computer that will connect to this worker.',
                'No SSH key on HOST yet? Run ssh-keygen -t ed25519 there first.',
                '  Windows (PowerShell)  Get-Content $HOME\.ssh\id_ed25519.pub | Set-Clipboard',
                '  macOS                 pbcopy < ~/.ssh/id_ed25519.pub',
                '  Linux                 cat ~/.ssh/id_ed25519.pub'
            )) {
                Assert-Decision ($output -contains $hint) "Show the HOST public key instructions. Missing $hint"
            }
            $expected = $previous + [Environment]::NewLine + "$key new comment" + [Environment]::NewLine
            $bytes = [Convert]::ToBase64String([IO.File]::ReadAllBytes($file))
            Assert-Decision ($bytes -ceq [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($expected))) 'Append the key without changing the existing bytes.'
        }

        [IO.File]::WriteAllText($file, "$previous`n`t$restricted`t$key old comment")
        $before = [Convert]::ToBase64String([IO.File]::ReadAllBytes($file))
        [IO.File]::SetLastWriteTimeUtc($file, [DateTime]::UtcNow.AddDays(-1))
        $lastWrite = [IO.File]::GetLastWriteTimeUtc($file)
        $output = @(Add-RemoteAuthorizedKey $profilePath 'worker-sid' 6>&1 | ForEach-Object { [string]$_ })
        Assert-Decision ($output -contains 'skip: authorized_keys (already done)') 'Recognize the existing key with options and a different comment.'
        Assert-Decision ([Convert]::ToBase64String([IO.File]::ReadAllBytes($file)) -ceq $before) 'Leave the restricted entry and unrelated bytes untouched.'
        Assert-Decision ([IO.File]::GetLastWriteTimeUtc($file) -eq $lastWrite) 'Skip rewriting the file when its key is already present.'
        Assert-Decision (@(Get-ChildItem -LiteralPath $ssh -Force).Count -eq 1) 'No temporary key file remains.'
    }
    'public_key' {
        $profilePath = Join-Path (Get-Location) 'profile'
        $keys = Join-Path $profilePath '.ssh/authorized_keys'
        New-Item -Path $profilePath -ItemType Directory | Out-Null
        $key = 'ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAAABAESNFY= host key'
        $badKey = 'ssh-rsa invalid'
        $prompt = 'Paste one HOST public key line'
        $badKeyMessage = 'Use one public key line starting with ssh-ed25519 or ssh-rsa.'
        $script:paste = @($badKey, $key)
        $script:pasteCount = 0
        function Read-Host {
            param($Prompt)
            Assert-Decision ($Prompt -eq $prompt -and $script:pasteCount -lt $script:paste.Count) 'Unexpected prompt.'
            Write-Host $Prompt
            return $script:paste[$script:pasteCount++]
        }
        function Test-RemoteAdministrator { return $true }
        function Get-Service { return 'sshd' }
        function Initialize-RemoteUser { return @{ Path = $profilePath; User = @{ SID = 'worker-sid' } } }
        function Enable-RemoteSsh {}
        function Set-RemoteKeyPermissions {}
        function Get-NetAdapter { return [pscustomobject]@{ Status = 'Up'; ifIndex = 7 } }
        function Get-NetIPAddress { return [pscustomobject]@{ InterfaceIndex = 7; InterfaceAlias = 'Ethernet'; IPAddress = '192.0.2.10' } }
        function Get-CimInstance { return [pscustomobject]@{ PathName = (Join-Path (Get-Location) 'sshd.exe') } }
        function Join-Path {
            param($Path, $ChildPath)
            if ($ChildPath -eq 'ssh-keygen.exe') { return 'Get-FakeHostFingerprint' }
            Microsoft.PowerShell.Management\Join-Path $Path $ChildPath
        }
        function Get-FakeHostFingerprint { $global:LASTEXITCODE = 0 }
        $env:ProgramData = (Get-Location).Path

        $manual = @(Invoke-RemoteSetup -Install -Name 'legion' 6>&1 | ForEach-Object { [string]$_ })
        Assert-Decision ($script:pasteCount -eq 2 -and $manual -contains $badKeyMessage) 'Prompt again after a bad paste.'
        Assert-Decision ($manual -contains 'Host build-box') 'Show the manual SSH configuration after a paste.'
        Remove-Item -LiteralPath $keys

        foreach ($invalid in @($badKey, '', "$key`n$key", "command=whoami $key", " $key`r")) {
            Assert-Refusal { Invoke-RemoteSetup -Install -Name 'legion' -PublicKey $invalid } $badKeyMessage
            Assert-Decision (-not (Test-Path -LiteralPath $keys)) 'A bad argument should not save a key.'
        }
        $literalKey = $key + ' a''b"$(touch pwned)`x`;y'
        $output = @(Invoke-RemoteSetup -Install -Name 'legion' -PublicKey $literalKey 6>&1 | ForEach-Object { [string]$_ })
        Assert-Decision ($script:pasteCount -eq 2 -and $output -notcontains $prompt) 'Skip the paste prompt when the key is supplied.'
        Assert-Decision ([IO.File]::ReadAllText($keys) -ceq ($literalKey + [Environment]::NewLine)) 'Save the supplied public key literally.'
        Assert-Decision (-not (Test-Path -LiteralPath 'pwned')) 'Leave shell syntax in the key comment inert.'
        Assert-Decision (($output -match '192\.0\.2\.10') -and ($output -match 'legion remote setup.*enter.*address')) 'Show the address and return to HOST setup.'
        Assert-Decision ($output -notcontains 'Host build-box') 'Skip the manual SSH configuration with a supplied key.'
        Assert-Decision ($output[-1] -eq 'REMOTE setup complete.') 'Finish REMOTE setup.'
        function Remove-RemoteWorker { throw 'Uninstall must not run when a key was supplied.' }
        Assert-Refusal { Invoke-RemoteSetup -Uninstall -PublicKey $key } 'A HOST public key applies only to setup.'
    }
    'profile' {
        $expected = Join-Path (Get-Location) 'legion'
        Assert-RemoteProfileFolder -Path $expected -WorkerProfile $null
        New-Item -Path $expected -ItemType Directory | Out-Null
        Assert-Refusal { Assert-RemoteProfileFolder -Path $expected -WorkerProfile $null } 'Remove the folder'
        Assert-RemoteProfileFolder -Path $expected -WorkerProfile ([pscustomobject]@{ LocalPath = $expected })
    }
    'user' {
        $script:account = $null
        $script:attempts = 0
        $script:prompts = 0
        $script:started = $false
        $homePath = Join-Path (Get-Location) 'legion'
        if (-not $env:SystemRoot) { $env:SystemRoot = (Get-Location).Path }
        function Get-LocalUser { return $script:account }
        function Get-LocalGroupMember {
            param($SID)
            if ($SID -eq 'S-1-5-32-545' -or $script:isAdmin) { return [pscustomobject]@{ SID = $script:account.SID } }
        }
        function Get-ItemProperty { return [pscustomobject]@{ ProfilesDirectory = (Get-Location).Path } }
        function Read-Host {
            param($Prompt, [switch]$AsSecureString)
            Assert-Decision ($Prompt -eq 'Type the password for legion' -and $AsSecureString) 'Prompt for a secure worker password.'
            $script:prompts++
            return [Security.SecureString]::new()
        }
        function New-LocalUser {
            param($Name, $Password, $Description, [switch]$PasswordNeverExpires)
            $script:attempts++
            Assert-Decision ($Name -eq 'legion' -and $Password -is [Security.SecureString] -and $PasswordNeverExpires) 'Create a standard worker with a secure password.'
            if ($script:attempts -eq 1) { throw [InvalidPasswordException]::new() }
            Assert-Decision ($Description -ceq 'Legion worker') 'Mark a newly created user.'
            $script:account = [pscustomobject]@{ Name = $Name; SID = 'S-1-5-21-1-2-3-1001'; Description = $Description; Enabled = $true }
            return $script:account
        }
        function Set-LocalUser { throw 'Unexpected change to an existing account.' }
        function Add-LocalGroupMember { throw 'Unexpected group membership change.' }
        function Start-Process {
            param($FilePath, $ArgumentList, $Credential, [switch]$LoadUserProfile, $WorkingDirectory, [switch]$Wait)
            Assert-Decision ($LoadUserProfile -and $Wait -and $ArgumentList -eq '/c exit' -and $Credential -is [pscredential]) 'Register the profile using the worker credentials.'
            $script:started = $true
            New-Item -ItemType Directory -Path $homePath | Out-Null
        }
        function Get-CimInstance {
            if ($script:started) { return [pscustomobject]@{ LocalPath = $homePath } }
        }
        $created = @(Initialize-RemoteUser 'legion' 6>&1)
        Assert-Decision ($script:prompts -eq 2 -and $script:attempts -eq 2 -and ($created -match 'net accounts')) 'Explain the policy and ask again after Windows rejects the password.'
        Assert-Decision ($created[-1].Path -eq $homePath -and $script:started) 'Use the profile Windows registered.'
        $existing = Initialize-RemoteUser 'legion'
        Assert-Decision ($existing.User -eq $script:account -and $script:prompts -eq 2) 'Reuse the marked user without a new password.'
        $script:isAdmin = $true
        Assert-Refusal { Initialize-RemoteUser 'legion' } 'belongs to Administrators'
        $script:isAdmin = $false
        $script:account.Description = 'Ordinary user'
        Assert-Refusal { Initialize-RemoteUser 'legion' } 'Choose a different user name'
    }
    'key_permissions' {
        $path = Join-Path (Get-Location) 'acl-test-key'
        New-Item -ItemType File -Path $path | Out-Null
        $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        Set-RemoteKeyPermissions $path $sid
        $acl = Get-Acl -LiteralPath $path
        $rules = $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
        Assert-Decision ($acl.AreAccessRulesProtected -and $rules.Count -eq 3) 'Protect the ACL and keep exactly three entries.'
        Assert-Decision ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -eq $sid) 'The worker owns the file.'
        foreach ($principal in @($sid, 'S-1-5-18', 'S-1-5-32-544')) {
            $rule = $rules | Where-Object { $_.IdentityReference.Value -eq $principal }
            Assert-Decision ($rule.FileSystemRights -eq 'FullControl' -and $rule.AccessControlType -eq 'Allow' -and -not $rule.IsInherited) 'Grant explicit FullControl to each expected SID.'
        }
        $repeat = @(Set-RemoteKeyPermissions $path $sid 6>&1)
        Assert-Decision ($repeat.Count -eq 1 -and [string]$repeat[0] -eq 'skip: authorized_keys permissions (already done)') 'Skip permissions that already match.'
    }
    'firewall' {
        function Get-Service { return [pscustomobject]@{ Status = 'Running'; StartType = 'Automatic' } }
        function Get-NetConnectionProfile { return $script:connections }
        function Get-NetFirewallPortFilter {
            param($PolicyStore)
            Assert-Decision ($PolicyStore -eq 'ActiveStore') 'Query active firewall policy.'
            return $script:ports
        }
        function Get-NetFirewallRule {
            param([Parameter(ValueFromPipeline)]$PortFilter)
            process {
                Assert-Decision ($PortFilter.Protocol -in @('TCP', '6') -and $PortFilter.LocalPort -contains '22') 'Only check inbound rules for TCP port 22.'
                return $PortFilter.Rule
            }
        }
        function New-NetFirewallRule {
            param($DisplayName, $Enabled, $Direction, $Protocol, $LocalPort, $Action, $Profile)
            $rule = $Enabled -and $Direction -eq 'Inbound' -and $Protocol -eq 'TCP' -and $LocalPort -eq 22 -and $Action -eq 'Allow'
            Assert-Decision ($rule -and $Profile -eq 'Private') 'Only create a Private inbound TCP 22 allow rule.'
            $script:added++
            $script:ports += [pscustomobject]@{ Protocol = 'TCP'; LocalPort = '22'; Rule = [pscustomobject]@{ Enabled = 'True'; Direction = 'Inbound'; Action = 'Allow'; Profile = 'Private' } }
        }
        $script:added = 0
        $rules = @(
            [pscustomobject]@{ Enabled = 'True'; Direction = 'Outbound'; Action = 'Allow'; Profile = 'Any' }
            [pscustomobject]@{ Enabled = 'True'; Direction = 'Inbound'; Action = 'Block'; Profile = 'Any' }
            [pscustomobject]@{ Enabled = 'False'; Direction = 'Inbound'; Action = 'Allow'; Profile = 'Any' }
            [pscustomobject]@{ Enabled = 'True'; Direction = 'Inbound'; Action = 'Allow'; Profile = 'Domain' }
        )
        $script:ports = @([pscustomobject]@{ Protocol = 'UDP'; LocalPort = '22' }, [pscustomobject]@{ Protocol = 'TCP'; LocalPort = '2200' })
        $script:ports += @($rules | ForEach-Object { [pscustomobject]@{ Protocol = '6'; LocalPort = @('21', '22'); Rule = $_ } })
        $script:connections = @([pscustomobject]@{ InterfaceAlias = 'Wi-Fi'; InterfaceIndex = 42; NetworkCategory = 'Public' })
        $output = @(Enable-RemoteSsh 6>&1 | ForEach-Object { [string]$_ })
        $switch = 'Set-NetConnectionProfile -InterfaceIndex 42 -NetworkCategory Private'
        Assert-Decision ($script:added -eq 1 -and ($output -match 'Wi-Fi.*Public') -and ($output -match $switch)) 'Show the Public connection and how to switch it to Private.'
        $repeat = @(Enable-RemoteSsh 6>&1 | ForEach-Object { [string]$_ })
        Assert-Decision ($script:added -eq 1 -and -not ($repeat -match '^skip: inbound firewall rule')) 'An inactive Private rule should avoid a duplicate without counting as active.'
        foreach ($category in @('Private', 'DomainAuthenticated')) {
            $script:connections[0].NetworkCategory = $category
            $output = @(Enable-RemoteSsh 6>&1 | ForEach-Object { [string]$_ })
            Assert-Decision ($script:added -eq 1 -and ($output -match '^skip: inbound firewall rule')) "An enabled TCP 22 rule should count on $category."
        }
        $rules[-1].Profile = 'Public, Domain'
        $script:connections[0].NetworkCategory = 'Public'
        $output = @(Enable-RemoteSsh 6>&1 | ForEach-Object { [string]$_ })
        Assert-Decision ($script:added -eq 1 -and ($output -match '^skip: inbound firewall rule')) 'A rule covering several profiles should count on Public.'
    }
    'openssh' {
        function Test-RemoteAdministrator { return $true }
        function Initialize-RemoteUser {
            $script:workerCalls++
            return @{ Path = 'worker-profile'; User = @{ SID = 'worker-sid' } }
        }
        function Enable-RemoteSsh {}
        function Add-RemoteAuthorizedKey {}
        function Show-RemoteHostSteps {}
        function Read-Host {
            param($Prompt)
            $script:prompts++
            Assert-Decision ($script:addCalls -eq 0 -and $script:wingetCalls -eq 0) 'Ask before running either installer.'
            Write-Host $Prompt
            return $script:confirm
        }
        function Get-Service {
            param($Name)
            if ($Name -eq 'sshd' -and $script:service) { return 'sshd' }
        }
        function Get-WindowsCapability {
            param([switch]$Online, $Name)
            Assert-Decision ($Online -and $Name -eq 'OpenSSH.Server~~~~0.0.1.0') 'Check the online OpenSSH Server capability.'
            if ($script:mode -eq 'unavailable') { return [pscustomobject]@{ State = 'NotPresent'; DownloadSize = 0 } }
            return [pscustomobject]@{ State = 'NotPresent'; DownloadSize = 10 }
        }
        function Add-WindowsCapability {
            param([switch]$Online, $Name)
            Assert-Decision ($Online -and $Name -eq 'OpenSSH.Server~~~~0.0.1.0') 'Install the OpenSSH Server capability.'
            $script:addCalls++
            if ($script:mode -eq 'error') { throw 'Download failed' }
            if ($script:mode -eq 'zero') { return [pscustomobject]@{ DownloadSize = 0 } }
            if ($script:mode -eq 'restart') { return [pscustomobject]@{ RestartNeeded = $true } }
            $script:service = $true
        }
        function winget.exe {
            Assert-Decision (($args -join ' ') -eq 'install --id Microsoft.OpenSSH.Preview -e --source winget') 'Use the exact winget package from the winget source.'
            $script:wingetCalls++
            $script:service = $true
            $global:LASTEXITCODE = 0
        }
        function Get-Command {
            param($Name)
            Assert-Decision ($Name -eq 'winget.exe') 'Look up winget.'
            return [pscustomobject]@{ Source = 'winget.exe' }
        }
        foreach ($mode in @('declined', 'present', 'works', 'error', 'zero', 'unavailable')) {
            $script:mode = $mode
            $script:service = $mode -eq 'present'
            $script:addCalls = 0
            $script:wingetCalls = 0
            $script:workerCalls = 0
            $script:prompts = 0
            $script:confirm = if ($mode -eq 'declined') { 'n' } else { 'y' }
            $output = @(Invoke-RemoteSetup -Install -Name 'legion' 6>&1 | ForEach-Object { [string]$_ })
            Assert-Decision ($script:prompts -eq [int]($mode -ne 'present')) "Approval prompts for $mode."
            if ($mode -eq 'present') {
                Assert-Decision ($output -contains 'skip: OpenSSH Server (already done)') 'Skip an installed OpenSSH Server.'
            } else {
                $preview = $output[0..1] -join ' '
                Assert-Decision ($preview -like '*OpenSSH.Server~~~~0.0.1.0*' -and $preview -like '*winget*Microsoft.OpenSSH.Preview*') 'Show both installer choices before approval.'
                Assert-Decision ($output[2].EndsWith(' [y/N]')) 'Ask for approval after the install plan.'
            }
            $result = if ($mode -eq 'declined') { 'REMOTE setup cancelled.' } else { 'REMOTE setup complete.' }
            Assert-Decision ($output[-1] -eq $result -and $script:workerCalls -eq [int]($mode -ne 'declined')) "Setup result for $mode."
            Assert-Decision ($script:addCalls -eq [int]($mode -notin @('declined', 'present', 'unavailable'))) "Capability calls for $mode."
            Assert-Decision ($script:wingetCalls -eq [int]($mode -in @('error', 'zero', 'unavailable'))) "Winget calls for $mode."
        }
        $script:mode = 'restart'
        $script:service = $false
        $script:addCalls = 0
        $script:wingetCalls = 0
        Assert-Refusal { Invoke-RemoteSetup -Install -Name 'legion' } 'Restart REMOTE'
        Assert-Decision ($script:wingetCalls -eq 0) 'Wait for the required restart before trying the winget installer.'
    }
    'uninstall' {
        function Get-LocalUser {
            param($Name)
            if ($Name -eq 'legion' -and $script:account) { return $script:account }
        }
        function Get-CimInstance {
            param($ClassName, $Filter)
            Assert-Decision ($ClassName -eq 'Win32_UserProfile' -and $Filter -eq "SID = '$($script:account.SID)'") 'Look up the profile by the local user SID.'
            return $script:workerProfile
        }
        function Get-LocalGroupMember {
            param($SID)
            Assert-Decision ($SID -eq 'S-1-5-32-544') 'Check the Administrators group by SID.'
            if ($script:isAdmin) { return [pscustomobject]@{ SID = $script:account.SID } }
        }
        $script:account = $null
        Assert-Decision (-not (Get-RemoteUninstallPlan 'legion')) 'Skip an absent user.'
        $script:account = [pscustomobject]@{ Name = 'legion'; SID = 'S-1-5-21-1-2-3-1001'; Description = 'Legion worker' }
        $script:workerProfile = $null
        $plan = Get-RemoteUninstallPlan 'legion'
        Assert-Decision ($plan.User -eq $script:account -and -not $plan.Profile) 'Remove only the user when its profile is absent.'
        $script:workerProfile = [pscustomobject]@{ LocalPath = 'C:\Users\legion'; Loaded = $false; Special = $false }
        $plan = Get-RemoteUninstallPlan 'legion'
        Assert-Decision ($plan.User -eq $script:account -and $plan.Profile -eq $script:workerProfile) 'Remove the matching profile and local user.'
        function Read-Host {
            param($Prompt)
            Write-Host $Prompt
            return $script:confirm
        }
        function Remove-CimInstance {
            param($InputObject)
            Assert-Decision ($InputObject -eq $script:workerProfile) 'Remove only the planned profile.'
            $script:removed += 'profile'
        }
        function Remove-LocalUser {
            param($SID)
            Assert-Decision ($SID -eq $script:account.SID) 'Remove only the planned local user.'
            $script:removed += 'user'
        }
        $script:removed = @()
        $script:confirm = 'y'
        $script:isAdmin = $true
        Assert-Refusal { Remove-RemoteWorker 'legion' } 'belongs to Administrators'
        $script:isAdmin = $false
        $script:account.Description = 'Ordinary user'
        Assert-Refusal { Remove-RemoteWorker 'legion' } 'Legion worker description'
        Assert-Decision (-not $script:removed) 'Leave administrators and unmarked users alone even if removal would be confirmed.'
        $script:account.Description = 'Legion worker'
        $script:confirm = 'n'
        $output = @(Remove-RemoteWorker 'legion' 6>&1 | ForEach-Object { [string]$_ })
        $removeAccount = [Array]::IndexOf($output, '  legion account remove <id>')
        $forgetWorker = [Array]::IndexOf($output, '  legion remote remove <alias>')
        $prompt = [Array]::IndexOf($output, 'Remove the worker user and its profile? [y/N]')
        Assert-Decision ($removeAccount -ge 0 -and $removeAccount -lt $forgetWorker -and $forgetWorker -lt $prompt) 'Show both HOST commands in order before prompting for removal.'
        Assert-Decision ($output[-1] -eq 'REMOTE uninstall cancelled.' -and -not $script:removed) 'Declining confirmation keeps the profile and user.'
        $script:confirm = 'y'
        Assert-Decision ((Remove-RemoteWorker 'legion') -eq 'REMOTE uninstall complete.' -and ($script:removed -join ',') -eq 'profile,user') 'Remove the profile before the user.'
        $script:workerProfile.Loaded = $true
        Assert-Refusal { Get-RemoteUninstallPlan 'legion' } 'Sign out'
        $script:account.SID = 'S-1-5-21-1-2-3-500'
        Assert-Refusal { Get-RemoteUninstallPlan 'legion' } 'built-in'
    }
}

'decisions passed'
"""
)
