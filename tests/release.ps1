#requires -Version 7.4
# Stage a clean tag build or check the public assets without running an installer.
param(
    [Parameter(Mandatory)][ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version,
    [switch]$Stage,
    [string]$BluetoothUsbId = $env:RELEASE_BLUETOOTH_USB_ID,
    [string]$AudioUsbId = $env:RELEASE_AUDIO_USB_ID
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = (Resolve-Path "$PSScriptRoot/..").Path
$ids = & "$root/native/rust/usb-ids.ps1" -SharedUsb -ForDistribution `
    -BluetoothUsbId $BluetoothUsbId -AudioUsbId $AudioUsbId
$installer = 'WinClip-x64-Setup.exe'
$sources = 'qtbase-everywhere-src-6.10.2.tar.xz','libusb-1.0.29.tar.bz2','libusb1-3.4.0.tar.gz'
$notices = 'Rust-LICENSES.txt','THIRD_PARTY_NOTICES.md','CODE_SIGNING.md','PRIVACY.md'
$files = @($installer,'SECURITY.md') + $notices + $sources
$assets = $files + 'SHA256SUMS.txt'

if ($Stage) {
    if ($Version -cne (& "$root/native/version.ps1")) { throw 'Wrong release version' }
    # Only a fresh runner with a single candidate can stage release assets.
    $builds = @(Get-ChildItem -LiteralPath "$root/build/shared-usb-candidate" -Directory)
    if ($builds.Count -ne 1) { throw 'Expected exactly one WinClip distribution build' }
    $payload = $builds[0].FullName
    & "$PSScriptRoot/shared-signing.ps1" -DistributionPayload $payload `
        -BluetoothUsbId $ids.bluetooth -AudioUsbId $ids.audio
    $sourceDir = "$root/build/usb-sources/$($builds[0].Name)"
    $sourceHashes = Get-Content -LiteralPath "$sourceDir/SHA256SUMS.txt"
    $dir = (New-Item -ItemType Directory -Path "$root/build/release-assets").FullName
    Copy-Item -LiteralPath "$root/build/WinClip-x64-Candidate-Setup.exe" -Destination "$dir/$installer"
    Copy-Item -LiteralPath "$root/SECURITY.md" -Destination $dir
    foreach ($name in $notices) { Copy-Item -LiteralPath "$payload/$name" -Destination $dir }
    foreach ($name in $sources) {
        Copy-Item -LiteralPath "$sourceDir/$name" -Destination $dir
        $hash = (Get-FileHash -LiteralPath "$dir/$name").Hash.ToLowerInvariant()
        if ($sourceHashes -cnotcontains "$hash  $name") { throw "Wrong source archive: $name" }
    }
    $lines = $files | ForEach-Object {
        "$((Get-FileHash -LiteralPath "$dir/$_").Hash.ToLowerInvariant())  $_"
    }
    # The publishing job verifies this Windows-generated file on Linux.
    [IO.File]::WriteAllText("$dir/SHA256SUMS.txt", ($lines -join "`n") + "`n")
} else {
    $repo = 'hyphy-void/WinClip'
    $release = Invoke-RestMethod "https://api.github.com/repos/$repo/releases/tags/v$Version"
    if ($release.draft -or $release.prerelease -or $release.name -cne "WinClip v$Version" -or $release.tag_name -cne "v$Version" -or
        $release.assets.Count -ne $assets.Count) { throw 'Unexpected public release or asset count' }
    $base = "https://github.com/$repo/releases/download/v$Version"
    $dir = (New-Item -ItemType Directory -Path "$root/build/public-$Version" -Force).FullName
    foreach ($name in $assets) {
        $asset = @($release.assets | Where-Object name -CEQ $name)
        if ($asset.Count -ne 1 -or $asset[0].browser_download_url -cne "$base/$name") { throw "Missing $name" }
        curl.exe -fsSL --proto '=https' --retry 3 --max-time 180 "$base/$name" -o "$dir/$name"
        $hash = (Get-FileHash -LiteralPath "$dir/$name").Hash.ToLowerInvariant()
        if ($asset[0].digest -cne "sha256:$hash") { throw "Invalid $name digest" }
    }
}

$manifest = Get-Content -LiteralPath "$dir/SHA256SUMS.txt"
if ($manifest.Count -ne $files.Count) { throw 'Unexpected release manifest' }
foreach ($name in $files) {
    $hash = (Get-FileHash -LiteralPath "$dir/$name").Hash.ToLowerInvariant()
    if ($manifest -cnotcontains "$hash  $name") { throw "Invalid checksum: $name" }
}

$info = (Get-Item -LiteralPath "$dir/$installer").VersionInfo
if ($info.FileDescription -cne 'WinClip 安装程序' -or $info.ProductVersion -cne $Version -or
    $info.FileVersion -cne $Version) { throw 'Unexpected WinClip installer version or product' }
$packed = & 7z.exe e -so "$dir/$installer" 'usb/_internal/usb-ids.json' | ConvertFrom-Json
if ($packed.bluetooth -cne $ids.bluetooth -or $packed.audio -cne $ids.audio) { throw 'Wrong release USB IDs' }
Write-Host "Verified WinClip v$Version and all $($assets.Count) assets."
