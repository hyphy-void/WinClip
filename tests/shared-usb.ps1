#requires -Version 7.4
# Explicit hardware test. Temporarily interrupts all devices on the target radio.
# No microphone access. Use -Cycles for PnP endurance and -Seconds for soak runs.
[CmdletBinding()]
param(
    [string]$Player = "$PSScriptRoot\..\build\shared-usb\WinClip.exe",
    [ValidateRange(1,86400)][int]$Seconds = 18,
    [ValidateRange(1,100)][int]$Cycles = 1,
    [switch]$CheckCalls
)
$ErrorActionPreference = 'Stop'
$Player = (Resolve-Path -LiteralPath $Player).Path
$directory = Split-Path $Player
$usbip = "$env:ProgramW6432\USBip\usbip.exe"
$log = "$env:LOCALAPPDATA\L2HC\rust.log"
$marker = "$env:LOCALAPPDATA\L2HC\restore.json"
$ids = Get-Content -LiteralPath "$directory\usb\_internal\usb-ids.json" -Raw | ConvertFrom-Json
$ids = @($ids.bluetooth, $ids.audio)
if (($ids | Where-Object { $_ -notmatch '^[A-F0-9]{4}:[A-F0-9]{4}$' })) {
    throw 'Invalid USB identity configuration'
}
function Invoke-PlayerCheck([string]$Argument) {
    $p = Start-Process -FilePath $Player -ArgumentList $Argument -WindowStyle Hidden -PassThru -Wait
    if ($p.ExitCode) { throw "WinClip $Argument failed ($($p.ExitCode)). See $log" }
}
function Assert-NoSession {
    if (Test-Path -LiteralPath $marker) { throw 'Pending recovery. Exit the app and run WinClip.exe --restore.' }
    $ports = & $usbip port
    if ($LASTEXITCODE -ne 0) { throw 'USBip client unavailable' }
    foreach ($id in $ids) {
        if ($ports -match [regex]::Escape("($id)")) { throw "USBip device $id is still present" }
    }
}
Assert-NoSession
Invoke-PlayerCheck '--check'
for ($cycle = 1; $cycle -le $Cycles; $cycle++) {
    $p = Start-Process -WindowStyle Hidden -FilePath $Player -ArgumentList "--test-stream $Seconds" -PassThru
    if (!$p.WaitForExit(($Seconds+180)*1000)) {
        throw "Session timed out. Inspect PID $($p.Id) and $log before stopping the process."
    }
    Assert-NoSession
    if ($p.ExitCode) { throw "Stream failed ($($p.ExitCode)). See $log" }
    # Rotation can even split the footer between two files.
    $old = [IO.Path]::ChangeExtension($log, 'old')
    $lines = @(
        if (Test-Path -LiteralPath $old) { Get-Content -LiteralPath $old -Tail 50 }
        Get-Content -LiteralPath $log -Tail 50
    )
    $footer = $lines -match 'Encoder us n=' | Select-Object -Last 1
    if (!$footer -or $footer -notmatch " pid=$($p.Id)$") { throw 'Missing encoder report for this process' }
    $result = $lines[[array]::LastIndexOf($lines, $footer)..($lines.Length-1)] -join "`n"
    $stats = [regex]::Match($result,'frames=(\d+) high=\d+ nonzero=(\d+) peak=(\d+) late=(\d+) drops=(\d+)')
    $send = [regex]::Match($result,'Sent (\d+) packets, peak ACL pending (\d+), remaining (\d+)')
    $timing = [regex]::Match($result,'Encoder us n=(\d+) mean=(\d+) p50=\d+ p99=(\d+) max=(\d+) over_10ms=(\d+) writer_peak=(\d+)')
    if (!$stats.Success -or !$send.Success -or !$timing.Success -or $result -notmatch 'Restored:') {
        throw 'Incomplete stream or driver recovery report'
    }
    $summary = [pscustomobject]@{
        Cycle = $cycle
        Frames = [long]$stats.Groups[1].Value
        NonSilent = [long]$stats.Groups[2].Value
        Late = [long]$stats.Groups[4].Value
        Drops = [long]$stats.Groups[5].Value
        AclPeak = [int]$send.Groups[2].Value
        AclRemaining = [int]$send.Groups[3].Value
        EncoderP99Us = [int]$timing.Groups[3].Value
        EncoderMaxUs = [long]$timing.Groups[4].Value
        WriterPeak = [int]$timing.Groups[6].Value
    }
    $summary
    if ($summary.Frames -ne 100*$Seconds -or $summary.Frames -ne [long]$timing.Groups[1].Value -or
        [long]$send.Groups[1].Value -lt $summary.Frames -or $summary.Drops -or $summary.AclRemaining) {
        throw 'Short stream, capture drop or incomplete ACL drain'
    }
    Invoke-PlayerCheck '--check'
    if ($CheckCalls) { Invoke-PlayerCheck '--check-calls' }
}
