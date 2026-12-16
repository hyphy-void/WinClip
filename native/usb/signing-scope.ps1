# Audit the exact inputs of setup.nsi. Never select files by product name or glob.
# This report does not authorize signing or distribution.
#requires -Version 7.4
param(
    [Parameter(Mandatory)][string]$Payload,
    [Parameter(Mandatory)][string]$Installer,
    [Parameter(Mandatory)][string]$AuditDirectory
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot/../..").Path
$Payload = (Resolve-Path -LiteralPath $Payload).Path
$session = "$root/build/usb-session/Release"
$version = & "$root/native/version.ps1"
$setup = Split-Path -Leaf $Installer
if ($setup -cnotin 'WinClip-UserMode-Setup.exe','WinClip-UserMode-Candidate-Setup.exe') {
    throw "Unexpected shared installer: $setup"
}
$owned = [ordered]@{
    'WinClip.exe' = "$Payload/WinClip.exe"
    'usb/bridge.exe' = "$Payload/usb/bridge.exe"
    'usb/l2hc-probe.exe' = "$Payload/usb/l2hc-probe.exe"
    'usb/winclip-usb.exe' = "$session/winclip-usb.exe"
    'winclip-prerequisite.exe' = "$session/winclip-prerequisite.exe"
    'Uninstall.exe' = "$AuditDirectory/Uninstall.exe"
    $setup = $Installer
}
$upstream = 'usb/bluecaster-driver.exe'
$driver = "$root/build/bluecaster/target/release/bluecaster-driver.exe"
if ((Get-FileHash -LiteralPath "$Payload/$upstream").Hash -ne (Get-FileHash -LiteralPath $driver).Hash) {
    throw 'BlueCaster helper does not match the separately built upstream binary'
}
$payloadExes = 'WinClip.exe','usb/bridge.exe','usb/l2hc-probe.exe',$upstream
foreach ($item in Get-ChildItem -LiteralPath $Payload -Force -Recurse) {
    $path = [IO.Path]::GetRelativePath($Payload, $item.FullName).Replace('\','/')
    if ($item.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint) -or
        $item.Extension -in '.sys','.cat','.inf','.msi','.msix','.dpapi','.log' -or
        ($item.Extension -ieq '.exe' -and $path -cnotin $payloadExes)) {
        throw "Unexpected shared payload entry: $path"
    }
}
$entries = foreach ($entry in $owned.GetEnumerator()) {
    & "$PSScriptRoot/check-version.ps1" -Path $entry.Value
    $info = (Get-Item -LiteralPath $entry.Value).VersionInfo
    if ($entry.Key -notin 'Uninstall.exe',$setup -and
        $info.OriginalFilename -cne (Split-Path -Leaf $entry.Key)) {
        throw "Wrong original filename for $($entry.Key)"
    }
    [ordered]@{ path = $entry.Key; sha256 = (Get-FileHash -LiteralPath $entry.Value).Hash }
}
[ordered]@{
    product = 'WinClip'
    version = $version
    mode = 'audit-only'
    files = @($entries)
} | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath "$AuditDirectory/signing-scope.json" -Encoding utf8
Write-Host "Verified $($entries.Count) WinClip $version executables. Signing scope: $AuditDirectory/signing-scope.json"
