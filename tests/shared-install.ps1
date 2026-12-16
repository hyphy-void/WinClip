#requires -Version 7.4
# Read-only audit of a real installation. Never switch the Bluetooth driver.
[CmdletBinding()]
param(
    [string]$Payload = "$PSScriptRoot\..\build\shared-usb",
    [string]$Helper = "$PSScriptRoot\..\build\usb-session\Release\winclip-usb.exe"
)
$ErrorActionPreference = 'Stop'
$root = "$env:ProgramW6432\WinClipUSB"
$Payload = (Resolve-Path -LiteralPath $Payload).Path
$entry = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\WinClipUSB'
if ($entry.DisplayName -cne 'WinClip' -or
    $entry.InstallLocation -ne $root -or $entry.UninstallString -ne ('"' + $root + '\Uninstall.exe"')) {
    throw 'Unexpected shared USB registration'
}
$shortcut = Join-Path ([Environment]::GetFolderPath('CommonPrograms')) 'WinClip.lnk'
foreach ($path in @(
    $shortcut
    "$root\Uninstall.exe"
    "$root\WinClip.exe"
    "$root\usb\bridge.exe"
    "$root\usb\adapter.txt"
    "$root\usb\_internal\usb-ids.json"
    "$root\usb-notices\Review.md"
    "$env:ProgramW6432\USBip\usbip.exe"
    "$env:ProgramW6432\USBip\unins000.exe"
)) {
    if (!(Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing $path" }
}
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut)
if ($link.TargetPath -ne "$root\WinClip.exe" -or $link.Arguments) {
    throw 'Unexpected WinClip Start menu shortcut target or arguments'
}
$task = Get-ScheduledTask -TaskName 'WinClip-UsbSession-v1' -TaskPath '\'
if ($task.Actions.Count -ne 1 -or $task.Actions[0].Execute -ne "$root\usb\winclip-usb.exe" -or
    $task.Actions[0].Arguments -ne 'session' -or $task.Triggers.Count -or $task.State -eq 'Disabled') {
    throw 'Unexpected USB session task configuration'
}
$expected = @{ 'usb\winclip-usb.exe' = (Get-FileHash -LiteralPath $Helper).Hash }
foreach ($file in Get-ChildItem -LiteralPath $Payload -File -Recurse -Force) {
    $relative = [IO.Path]::GetRelativePath($Payload, $file.FullName)
    $expected.Add($relative, (Get-FileHash -LiteralPath $file.FullName).Hash)
}
foreach ($file in Get-ChildItem -LiteralPath $root -File -Recurse -Force) {
    $relative = [IO.Path]::GetRelativePath($root, $file.FullName)
    # Generated locally by NSIS and the installed helper. Recovery state is
    # only expected while a driver switch is in progress.
    if ($relative -in 'Uninstall.exe','usb\adapter.txt') { continue }
    if ($task.State -eq 'Running' -and $relative -in 'usb\assignment.json','usb\previous.json') { continue }
    if ($file.Extension -in '.sys','.inf','.cat' -or $file.Name -eq 'usbip.exe') {
        throw "Unexpected bundled driver or USBip component $relative"
    }
    if ($expected[$relative] -ne (Get-FileHash -LiteralPath $file.FullName).Hash) {
        throw "Unexpected file or checksum mismatch for $relative"
    }
    $expected.Remove($relative)
}
if ($expected.Count) { throw "Missing installed files $($expected.Keys -join ', ')" }
"Verified $($entry.DisplayName) $($entry.DisplayVersion), payload hashes, session task and uninstall entries."
