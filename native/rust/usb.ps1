#requires -Version 7.4
param([Parameter(Mandatory)][string]$OutputDirectory, [switch]$Offline)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = (Resolve-Path "$PSScriptRoot/../..").Path
$py = "$root\build\venv\Scripts\python.exe"
$driver = "$root\build\bluecaster\target\release\bluecaster-driver.exe"
$probe = "$root\build\msvc\Release\l2hc-probe.exe"
foreach ($file in $py,$driver,$probe) {
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Run setup.cmd first. Missing $file" }
}
$oldPath = $env:Path
Push-Location $root
try {
    if (!$Offline) { & $py -m pip install pyinstaller==6.22.3 }
    & $py tests/test_player.py
    & $py -m unittest discover -s tests -p 'test_usb*.py'
    & $py tests/test_shared_radio.py
    $prefix = & $py -c 'import sys; print(sys.base_prefix)'
    $env:Path="$prefix\Library\bin;$prefix;$prefix\DLLs;$env:windir\System32;$env:windir;$root\build\venv\Scripts"
    & $py -m PyInstaller -y --clean --console --onedir --name bridge --collect-binaries usb1 `
        --exclude-module audio --exclude-module numpy --exclude-module soundcard --exclude-module libusb_package `
        --specpath build/usb-freeze --workpath build/usb-freeze/work --distpath build/usb-freeze/dist player/bridge.py
    $usb = Join-Path $OutputDirectory 'usb'
    New-Item -ItemType Directory -Force -Path $usb | Out-Null
    Copy-Item -Recurse -Force -Path 'build/usb-freeze/dist/bridge/*' -Destination $usb
    Copy-Item -LiteralPath $driver,$probe -Destination $usb
    Copy-Item -LiteralPath 'player/LICENSE-BlueCaster.txt','LICENSE','THIRD_PARTY_NOTICES.md' -Destination $OutputDirectory
    $packages = Get-ChildItem -LiteralPath $OutputDirectory -Recurse -File |
        Where-Object { $_.Extension -in '.inf','.sys','.cat' -or $_.Name -in 'l2hc-install.exe','winclip-usb.exe' }
    if ($packages) { throw "Unexpected driver package in user-mode output: $packages" }
} finally {
    $env:Path = $oldPath
    Pop-Location
}
