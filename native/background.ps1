# User-session worker. The default action only reads status.
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateSet('Status','Start','Stop','EnableLogin','DisableLogin')][string]$Action='Status',
    [ValidateSet('endpoint','system')][string]$Source='endpoint'
)
$ErrorActionPreference='Stop'
$root=(Resolve-Path "$PSScriptRoot/..").Path
$python="$root\build\venv\Scripts\pythonw.exe"
$worker="$PSScriptRoot\agent.pyw"
$argsLine="`"$worker`" --source $Source"
$key='HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$name='L2HCNative'
$cmd="$root\Native-L2HC.cmd"
switch ($Action) {
    Status {
        & $cmd status
        $setting=(Get-ItemProperty -Path $key -ErrorAction SilentlyContinue).$name
        Write-Host "Login enabled: $([bool]$setting)"
    }
    Start {
        if ($PSCmdlet.ShouldProcess($name, 'Start native player')) {
            Start-Process -FilePath $python -ArgumentList $argsLine -WorkingDirectory $root -WindowStyle Hidden
        }
    }
    Stop {
        if ($PSCmdlet.ShouldProcess($name,'Stop native player')) { & $cmd stop }
    }
    EnableLogin {
        if (!(Test-Path $python)) {throw 'Build the player first'}
        $command="`"$python`" $argsLine"
        if ($command.Length -gt 260) {throw 'Path exceeds Run value length limit'}
        if ($PSCmdlet.ShouldProcess($name, 'Start native player at user login')) {
            New-ItemProperty -Path $key -Name $name -Value $command -PropertyType String -Force | Out-Null
        }
    }
    DisableLogin {
        if ($PSCmdlet.ShouldProcess($name, 'Remove native login entry')) {
            if ((Get-ItemProperty -Path $key -ErrorAction SilentlyContinue).$name) {
                Remove-ItemProperty -Path $key -Name $name
            }
        }
    }
}
