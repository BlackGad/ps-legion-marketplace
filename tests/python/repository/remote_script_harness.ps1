param([string]$Scenario)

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
        function Read-Host { return 'ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAAABAESNFY= host' }
        function Set-RemoteKeyPermissions {
            param($Path, $UserSid)
            Assert-Decision ((Test-Path -LiteralPath $Path -PathType Leaf) -and $UserSid -eq 'worker-sid') 'Lock the regular authorized_keys file.'
        }
        $profile = Join-Path (Get-Location) 'profile'
        $ssh = Join-Path $profile '.ssh'
        New-Item -Path $ssh -ItemType Directory | Out-Null
        $file = Join-Path $ssh 'authorized_keys'
        $previous = 'ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAAABAECAwQ= other'
        Set-Content -LiteralPath $file -Value @($previous, $previous) -Encoding Ascii
        Add-RemoteAuthorizedKey $profile 'worker-sid'
        Add-RemoteAuthorizedKey $profile 'worker-sid'
        $lines = @(Get-Content -LiteralPath $file)
        Assert-Decision ($lines.Count -eq 2 -and $lines[0] -ceq $previous -and $lines[1] -ceq (Read-Host)) 'Keep the existing key and add the new key once.'
        Assert-Decision ([IO.File]::ReadAllBytes($file)[0] -eq 115) 'Write ASCII with no byte order mark.'
        Assert-Decision (@(Get-ChildItem -LiteralPath $ssh -Force).Count -eq 1) 'No temporary key file remains.'
    }
    'profile' {
        $expected = Join-Path (Get-Location) 'legion'
        Assert-RemoteProfileFolder -Path $expected -Profile $null
        New-Item -Path $expected -ItemType Directory | Out-Null
        Assert-Refusal { Assert-RemoteProfileFolder -Path $expected -Profile $null } 'Remove the folder'
        Assert-RemoteProfileFolder -Path $expected -Profile ([pscustomobject]@{ LocalPath = $expected })
    }
    'firewall' {
        function Get-NetFirewallRule {
            param($PolicyStore)
            Assert-Decision ($PolicyStore -eq 'ActiveStore') 'Query active firewall rules.'
            [pscustomobject]@{ Enabled = 'True'; Direction = 'Outbound'; Action = 'Allow' }
            [pscustomobject]@{ Enabled = 'True'; Direction = 'Inbound'; Action = 'Block' }
            [pscustomobject]@{ Enabled = 'False'; Direction = 'Inbound'; Action = 'Allow' }
            if ($script:allow) { [pscustomobject]@{ Enabled = 'True'; Direction = 'Inbound'; Action = 'Allow' } }
        }
        function Get-NetFirewallPortFilter {
            param([Parameter(ValueFromPipeline)]$Rule)
            process {
                Assert-Decision ($Rule.Enabled -eq 'True' -and $Rule.Direction -eq 'Inbound' -and $Rule.Action -eq 'Allow') 'Check ports for enabled inbound allow rules only.'
                return $script:ports
            }
        }
        Assert-Decision (-not (Test-RemoteSshFirewall)) 'Rules with the wrong direction, action or state should not count.'
        $script:allow = $true
        $script:ports = @([pscustomobject]@{ Protocol = 'UDP'; LocalPort = '22' }, [pscustomobject]@{ Protocol = 'TCP'; LocalPort = '2200' })
        Assert-Decision (-not (Test-RemoteSshFirewall)) 'UDP 22 and TCP 2200 should not count.'
        $script:ports += [pscustomobject]@{ Protocol = '6'; LocalPort = @('21', '22') }
        Assert-Decision (Test-RemoteSshFirewall) 'An enabled TCP 22 allow rule should count.'
    }
    'openssh' {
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
            $script:service = $true
        }
        function winget.exe {
            Assert-Decision (($args -join ' ') -eq 'install --id Microsoft.OpenSSH.Preview -e') 'Use the exact winget package.'
            $script:wingetCalls++
            $script:service = $true
            $global:LASTEXITCODE = 0
        }
        function Get-Command {
            param($Name)
            Assert-Decision ($Name -eq 'winget.exe') 'Look up winget.'
            return [pscustomobject]@{ Source = 'winget.exe' }
        }
        foreach ($mode in @('present', 'works', 'error', 'zero', 'unavailable')) {
            $script:mode = $mode
            $script:service = $mode -eq 'present'
            $script:addCalls = 0
            $script:wingetCalls = 0
            Install-RemoteOpenSsh
            Assert-Decision ($script:addCalls -eq [int]($mode -notin @('present', 'unavailable'))) "Capability calls for $mode."
            Assert-Decision ($script:wingetCalls -eq [int]($mode -in @('error', 'zero', 'unavailable'))) "Winget calls for $mode."
        }
    }
    'uninstall' {
        function Get-LocalUser {
            param($Name)
            if ($Name -eq 'legion' -and $script:account) { return $script:account }
        }
        function Get-CimInstance {
            param($ClassName, $Filter)
            Assert-Decision ($ClassName -eq 'Win32_UserProfile' -and $Filter -eq "SID = '$($script:account.SID)'") 'Look up the profile by the local user SID.'
            return $script:profile
        }
        $script:account = $null
        Assert-Decision (-not (Get-RemoteUninstallPlan 'legion')) 'Skip an absent user.'
        $script:account = [pscustomobject]@{ Name = 'legion'; SID = 'S-1-5-21-1-2-3-1001' }
        $script:profile = $null
        $plan = Get-RemoteUninstallPlan 'legion'
        Assert-Decision ($plan.User -eq $script:account -and -not $plan.Profile) 'Remove only the user when its profile is absent.'
        $script:profile = [pscustomobject]@{ LocalPath = 'C:\Users\legion'; Loaded = $false; Special = $false }
        $plan = Get-RemoteUninstallPlan 'legion'
        Assert-Decision ($plan.User -eq $script:account -and $plan.Profile -eq $script:profile) 'Remove the matching profile and local user.'
        function Read-Host { return $script:confirm }
        function Remove-CimInstance {
            param($InputObject)
            Assert-Decision ($InputObject -eq $script:profile) 'Remove only the planned profile.'
            $script:removed += 'profile'
        }
        function Remove-LocalUser {
            param($SID)
            Assert-Decision ($SID -eq $script:account.SID) 'Remove only the planned local user.'
            $script:removed += 'user'
        }
        $script:removed = @()
        $script:confirm = 'n'
        Assert-Decision ((Remove-RemoteWorker 'legion') -eq 'REMOTE uninstall cancelled.' -and -not $script:removed) 'Declining confirmation keeps the profile and user.'
        $script:confirm = 'y'
        Assert-Decision ((Remove-RemoteWorker 'legion') -eq 'REMOTE uninstall complete.' -and ($script:removed -join ',') -eq 'profile,user') 'Remove the profile before the user.'
        $script:profile.Loaded = $true
        Assert-Refusal { Get-RemoteUninstallPlan 'legion' } 'Sign out'
        $script:account.SID = 'S-1-5-21-1-2-3-500'
        Assert-Refusal { Get-RemoteUninstallPlan 'legion' } 'built-in'
    }
}

'decisions passed'
