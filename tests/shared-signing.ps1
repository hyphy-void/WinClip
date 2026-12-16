#requires -Version 7.4
# Run after -SharedUsb -VerifySources. No installation, signing, or device access.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = (Resolve-Path "$PSScriptRoot/..").Path
$payload = "$root/build/shared-usb"
$audit = "$root/build/shared-audit/shared-usb"
$setup = "$root/build/WinClip-Shared-Setup.exe"
$report = Get-Content -Raw -LiteralPath "$audit/signing-scope.json" | ConvertFrom-Json
$expected = [ordered]@{
    'WinClip.exe' = "$payload/WinClip.exe"
    'usb/bridge.exe' = "$payload/usb/bridge.exe"
    'usb/l2hc-probe.exe' = "$payload/usb/l2hc-probe.exe"
    'usb/winclip-usb.exe' = "$root/build/usb-session/Release/winclip-usb.exe"
    'winclip-prerequisite.exe' = "$root/build/usb-session/Release/winclip-prerequisite.exe"
    'Uninstall.exe' = "$audit/Uninstall.exe"
    'WinClip-Shared-Setup.exe' = $setup
}
if ($report.product -cne 'WinClip' -or $report.mode -cne 'audit-only' -or
    $report.version -cne (& "$root/native/version.ps1") -or
    ($report.files.path -join '|') -cne ($expected.Keys -join '|')) {
    throw 'Wrong shared signing scope'
}
foreach ($file in $report.files) {
    if ((Get-FileHash -LiteralPath $expected[$file.path]).Hash -cne $file.sha256) {
        throw "Stale audit digest: $($file.path)"
    }
}
$ids = Get-Content -Raw -LiteralPath "$payload/usb/_internal/usb-ids.json" | ConvertFrom-Json
if ($ids.bluetooth -cne '1209:0001' -or $ids.audio -cne '1209:0002') { throw 'Expected private test IDs' }

# Inspect the archive without invoking the elevated installer.
$temp = [IO.Directory]::CreateTempSubdirectory('winclip-signing-')
try {
    $dir = $temp.FullName
    $extracted = "$dir/unpacked"
    & 7z.exe x -y "-o$extracted" $setup | Out-Null
    $executables = Get-ChildItem -LiteralPath $extracted -Recurse -File -Filter '*.exe'
    if ($executables.Count -ne $expected.Count) { throw 'Unexpected installer executable count' }
    foreach ($file in $report.files) {
        if ($file.path -eq 'WinClip-Shared-Setup.exe') { continue }
        if ((Get-FileHash -LiteralPath "$extracted/$($file.path)").Hash -cne $file.sha256) {
            throw "Wrong embedded executable: $($file.path)"
        }
    }
    foreach ($name in 'CODE_SIGNING.md','PRIVACY.md','THIRD_PARTY_NOTICES.md','usb-notices/Runtime.txt',
        'usb-notices/libusb-COPYING.txt','usb-notices/libusb-AUTHORS.txt','usb-notices/Python.txt',
        'usb-notices/BlueCaster.txt','qt-notices/ThirdParty.txt','Rust-LICENSES.txt','usb/bluecaster-driver.exe') {
        if (!(Get-Item -LiteralPath "$extracted/$name").Length -or
            (Get-FileHash -LiteralPath "$extracted/$name").Hash -ne (Get-FileHash -LiteralPath "$payload/$name").Hash) {
            throw "Wrong embedded file: $name"
        }
    }

    # Exercise rejection without changing the actual payload or its report.
    $dir = "$dir/fixture"
    New-Item -ItemType Directory -Path "$dir/usb" | Out-Null
    Copy-Item -LiteralPath "$payload/WinClip.exe","$audit/Uninstall.exe" -Destination $dir
    Copy-Item -Path "$payload/usb/*.exe" -Destination "$dir/usb"
    $params = @{ Payload = $dir; Installer = $setup; AuditDirectory = $dir }
    # The uninstaller belongs to the audit output, never in the input payload.
    try {
        & "$root/native/usb/signing-scope.ps1" @params
        throw 'Accepted an extra executable'
    } catch {
        if ($_.Exception.Message -ne 'Unexpected shared payload entry: Uninstall.exe') { throw }
    }
    Remove-Item -LiteralPath "$dir/Uninstall.exe"
    Copy-Item -LiteralPath "$dir/usb/bluecaster-driver.exe" -Destination "$dir/usb/bridge.exe" -Force
    try {
        & "$root/native/usb/signing-scope.ps1" @params
        throw 'Accepted a renamed third-party executable'
    } catch {
        if ($_.Exception.Message -notlike 'Expected WinClip * metadata in *bridge.exe') { throw }
    }
} finally {
    if ($temp.Parent.FullName -eq [IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetTempPath()) -and
        $temp.Name -like 'winclip-signing-*') {
        Remove-Item -LiteralPath $temp.FullName -Recurse -Force
    }
}
Write-Host 'Private IDs, signing scope, hashes, notices and rejection cases passed.'
