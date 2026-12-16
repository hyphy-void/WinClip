#requires -Version 7.4
param([switch]$SkipFreeze)
$ErrorActionPreference='Stop'
$root=(Resolve-Path "$PSScriptRoot/../..").Path
$out="$root\build\desktop"
$py="$root\build\venv\Scripts\python.exe"
$helper="$root\build\native\install\l2hc-install.exe"
$oldPath=$env:Path
Push-Location $root
try {
    if (!$SkipFreeze) {
        $prefix=& $py -c 'import sys; print(sys.base_prefix)'
        if ($LASTEXITCODE) {throw 'Build native components first'}
        # Prefer the interpreter's runtime DLLs, without other SDKs on PATH.
        $env:Path="$prefix\Library\bin;$prefix;$prefix\DLLs;$env:windir\System32;$env:windir;$root\build\venv\Scripts"
        $resource = & "$root/native/python-version.ps1" -Name WinClip -Directory $out
        & $py -m PyInstaller -y --clean --windowed --onefile --name WinClip --version-file $resource `
            --icon "$root/native/desktop/winclip.ico" --add-data "$root/native/desktop/winclip.ico:." `
            --add-binary "$root/build/dll/Release/l2hc_native.dll:build/dll/Release" `
            --collect-data soundcard --paths . --paths player --distpath build/desktop/dist `
            --specpath build/desktop --workpath build/desktop/work native/desktop/tray.py
        if ($LASTEXITCODE) {throw 'Tray build failed'}
        $env:Path=$oldPath
    }
    & $helper check
    if ($LASTEXITCODE) {throw 'Driver files do not match this build. Run native/build.ps1 first.'}
    $version = & "$root/native/version.ps1"
    & makensis /V2 "/DVERSION=$version" "/DROOT=$root" "/DOUTFILE=$out\WinClip-Python-Setup.exe" "/DHELPER=$helper" `
        native/desktop/setup.nsi
    if ($LASTEXITCODE) {throw 'NSIS packaging failed'}
    Write-Host "$out\WinClip-Python-Setup.exe"
} finally {
    $env:Path=$oldPath
    Pop-Location
}
