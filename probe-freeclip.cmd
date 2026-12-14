@echo off
setlocal
set "L2HC_ROOT=%~dp0"
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $root=$env:L2HC_ROOT; $p=Join-Path $root 'build\msvc\Release\l2hc-probe.exe'; if (!(Test-Path -LiteralPath $p)) {throw 'Build l2hc-probe (MSVC Release) first'}; $devices=@(& $p --list | Where-Object {$_ -match 'HUAWEI FreeClip 2$'}); if ($devices.Count -ne 1) {throw 'Expected one paired FreeClip 2. Use --list and --watch instead.'}; $addr=$devices[0].Substring(0,12); if ($addr -notmatch '^[A-F0-9]{12}$') {exit 1}; $q=[char]39; $cmd='& '+$q+$p.Replace($q.ToString(),$q.ToString()+$q)+$q+' --watch '+$addr+' | Tee-Object -FilePath '+$q+($root+'build\probe-report.txt').Replace($q.ToString(),$q.ToString()+$q)+$q+'; Read-Host ''Press Enter to close'''; Start-Process powershell.exe -Verb RunAs -ArgumentList @('-NoProfile','-Command',$cmd)"
if errorlevel 1 pause
