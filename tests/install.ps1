# Non-destructive test of the actual NSIS payload, even when a tray is running.
param(
    [Parameter(Mandatory)][string]$Installer,
    [string]$Expected = (& "$PSScriptRoot/../native/version.ps1"),
    [string]$UpgradeTo
)
$ErrorActionPreference='Stop'
$Installer=(Resolve-Path -LiteralPath $Installer).Path
$dir=Join-Path ([IO.Path]::GetTempPath()) "WinClip test $([guid]::NewGuid())"
$player="$dir\WinClip.exe"
$helper="$dir\build\native\install\l2hc-install.exe"
function Confirm-Version([string]$path,[string]$version) {
    $info=(Get-Item -LiteralPath $path).VersionInfo
    if ($info.ProductVersion -ne $version -or $info.FileVersion -ne $version) {throw "Unexpected version $path $($info.ProductVersion)"}
}
function Invoke-TestProcess([string]$file,[string]$arguments) {
    $p=Start-Process -FilePath $file -ArgumentList $arguments -WindowStyle Hidden -PassThru
    if (!$p.WaitForExit(180000) -or $p.ExitCode -ne 0) {throw "$file $arguments failed ($($p.ExitCode))"}
}
function Confirm-Payload([string]$version) {
    Confirm-Version $player $version
    Confirm-Version $helper $version
    foreach ($name in 'LICENSE','Rust-LICENSES.txt','THIRD_PARTY_NOTICES.md','SECURITY.md','SysVAD-LICENSE.txt',
        'LICENSE-BlueCaster.txt','qt-notices\ThirdParty.txt','qt-notices\LGPL-3.0-only.txt','platforms\qwindows.dll'){
        if (!(Get-Item -LiteralPath "$dir\$name").Length) {throw "Empty $name"}
    }
    Invoke-TestProcess $helper 'check'
    Invoke-TestProcess $player '--self-test'
    Write-Host "WinClip $version verified in $dir"
}
Confirm-Version $Installer $Expected
if (Test-Path -LiteralPath $dir) {throw 'Expected a new installation directory'}
Invoke-TestProcess $Installer "/S /PORTABLE /D=$dir"
if ((Get-Content -Raw "$dir\WinClip.portable") -ne $Expected) {throw 'Missing portable installation'}
Confirm-Payload $Expected
if ($UpgradeTo) {
    Set-Content -LiteralPath "$dir\keep.txt" -Value 'preserve'
    Invoke-TestProcess $player '--update-portable'
    $deadline=[datetime]::UtcNow.AddSeconds(90)
    while ((Get-Content -Raw "$dir\WinClip.portable") -ne $UpgradeTo) {
        if ([datetime]::UtcNow -ge $deadline) {throw 'Upgrade timed out'}
        Start-Sleep -Milliseconds 500
    }
    Confirm-Payload $UpgradeTo
    if ((Get-Content "$dir\keep.txt") -ne 'preserve') {throw 'Lost user file'}
    Invoke-TestProcess $player '--update-portable'
    Confirm-Payload $UpgradeTo
}
