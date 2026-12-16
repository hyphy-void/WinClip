param([switch]$Offline,[string]$OutputDirectory)
$ErrorActionPreference='Stop'
$root=(Resolve-Path "$PSScriptRoot/../..").Path
$out=if ($OutputDirectory) {$OutputDirectory} else {"$root/build/rust"}
$source="qtbase-everywhere-src-6.10.2.tar.xz"
$archive="$root/build/$source"
if (!(Test-Path $archive)) {
    if ($Offline) { throw "Missing $source. Run online once." }
    curl.exe -fsSL --retry 3 "https://download.qt.io/archive/qt/6.10/6.10.2/submodules/$source" -o $archive
    if ($LASTEXITCODE) {throw 'Qt source download failed'}
}
if ((Get-FileHash $archive).Hash -ne 'aeb78d29291a2b5fd53cb55950f8f5065b4978c25fb1d77f627d695ab9adf21e') {
    throw 'Qt source checksum mismatch'
}
python "$PSScriptRoot/qt_notices.py" $archive "$out/qt-notices/ThirdParty.txt"
if ($LASTEXITCODE) {throw 'Qt notices generation failed'}

$metadata = cargo metadata --manifest-path "$PSScriptRoot/Cargo.toml" --locked --offline --format-version 1 | ConvertFrom-Json
if ($LASTEXITCODE) {throw 'Cannot enumerate dependencies'}
$notices = foreach ($pkg in $metadata.packages) {
    if ($pkg.id -eq $metadata.resolve.root) {continue}
    $dir=Split-Path $pkg.manifest_path
    $texts = switch ($pkg.license) {
        'MIT OR Apache-2.0' { 'LICENSE-MIT' }
        '(MIT OR Apache-2.0) AND Unicode-3.0' { 'LICENSE-MIT'; 'LICENSE-UNICODE' }
        default { throw "Review license for $($pkg.name) $($pkg.version): $($pkg.license)" }
    }
    "=== $($pkg.name) $($pkg.version) | https://crates.io/crates/$($pkg.name)/$($pkg.version) ==="
    foreach ($file in $texts) {
        Get-Content -Raw -LiteralPath "$dir/$file"
    }
}
$notices | Set-Content -Encoding utf8 "$out/Rust-LICENSES.txt"
