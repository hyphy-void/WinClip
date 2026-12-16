#requires -Version 7.4
param(
    [Parameter(Mandatory)][string]$OutputDirectory, [switch]$Offline,
    [Parameter(Mandatory)][hashtable]$UsbIds, [switch]$VerifySources
)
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
    & $py tests/test_shared_resident.py
    $prefix = & $py -c 'import sys; print(sys.base_prefix)'
    $env:Path="$prefix\Library\bin;$prefix;$prefix\DLLs;$env:windir\System32;$env:windir;$root\build\venv\Scripts"
    $freeze = "$root\build\usb-freeze"
    if ($env:WINCLIP_AUDIO_USB_ID) {
        if ($env:WINCLIP_AUDIO_USB_ID -cne $UsbIds.audio) { throw 'Rust and Python USB IDs differ.' }
        $freeze = "$root\build\usb-freeze-candidate"
    }
    $resource = & "$root/native/python-version.ps1" -Name bridge -Directory $freeze
    $ids = Join-Path $freeze 'usb-ids.json'
    $UsbIds | ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath $ids
    & $py -m PyInstaller -y --clean --console --onedir --name bridge --collect-binaries usb1 `
        --version-file $resource --add-data "$($ids);." `
        --exclude-module audio --exclude-module numpy --exclude-module soundcard --exclude-module libusb_package `
        --specpath $freeze --workpath "$freeze/work" --distpath "$freeze/dist" player/bridge.py
    $usb = Join-Path $OutputDirectory 'usb'
    New-Item -ItemType Directory -Force -Path $usb | Out-Null
    Copy-Item -Recurse -Force -Path "$freeze/dist/bridge/*" -Destination $usb
    $packed = Get-Content -Raw -LiteralPath "$usb/_internal/usb-ids.json" | ConvertFrom-Json
    if ($packed.audio -cne $UsbIds.audio -or $packed.bluetooth -cne $UsbIds.bluetooth) {
        throw 'Frozen USB device IDs do not match the build configuration.'
    }
    Copy-Item -LiteralPath $driver,$probe -Destination $usb
    Copy-Item -LiteralPath 'player/LICENSE-BlueCaster.txt','LICENSE','THIRD_PARTY_NOTICES.md','CODE_SIGNING.md','PRIVACY.md' -Destination $OutputDirectory
    $packages = Get-ChildItem -LiteralPath $OutputDirectory -Recurse -File |
        Where-Object {
            $_.Extension -in '.inf','.sys','.cat' -or
            $_.Name -in 'l2hc-install.exe','winclip-usb.exe','bluecaster.exe','bluecaster-core.exe'
        }
    if ($packages) { throw "Unexpected driver or BlueCaster component in user-mode output: $packages" }
    $env:Path = $oldPath
    $noticeArgs = @("$freeze/work/bridge", $OutputDirectory)
    if ($VerifySources) { $noticeArgs += '--strict' }
    & $py "$PSScriptRoot/usb_notices.py" @noticeArgs
    if ($VerifySources) {
        $sourceArgs = @($OutputDirectory, "$freeze/work/bridge/PYZ-00.toc")
        if ($Offline) { $sourceArgs += '--offline' }
        & $py "$PSScriptRoot/usb_sources.py" @sourceArgs
    }
} finally {
    $env:Path = $oldPath
    Pop-Location
}
