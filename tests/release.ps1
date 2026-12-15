# Download the public release, verify the published hash and install a clean copy.
param(
    [Parameter(Mandatory)][ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version,
    [ValidatePattern('^\d+\.\d+\.\d+$')][string]$UpgradeTo
)
$ErrorActionPreference='Stop'
$repo='hyphy-void/WinClip'
$release=Invoke-RestMethod "https://api.github.com/repos/$repo/releases/tags/v$Version"
if ($release.draft -or $release.prerelease -or $release.tag_name -cne "v$Version") {throw 'Not a public stable release'}
$base="https://github.com/$repo/releases/download/v$Version"
$dir=New-Item -ItemType Directory -Path "$PSScriptRoot/../build/public-$Version" -Force
foreach ($name in 'WinClip-Setup.exe','SHA256SUMS.txt') {
    $asset=@($release.assets | Where-Object name -CEQ $name)
    if ($asset.Count -ne 1 -or $asset[0].browser_download_url -cne "$base/$name") {throw "Missing $name"}
    $path=Join-Path $dir.FullName $name
    curl.exe -fsSL --proto '=https' --retry 3 --max-time 180 "$base/$name" -o $path
    if ($LASTEXITCODE) {throw "Download failed for $name"}
    $hash=(Get-FileHash -LiteralPath $path).Hash.ToLowerInvariant()
    if ($asset[0].digest -cne "sha256:$hash") {throw "Invalid $name digest"}
    if ($name -eq 'WinClip-Setup.exe') {$setupHash=$hash}
}
if ((Get-Content "$dir/SHA256SUMS.txt") -cnotcontains "$setupHash  WinClip-Setup.exe") {throw 'Invalid SHA256SUMS.txt'}
Write-Host "Verified v$Version SHA-256 $setupHash"
& "$PSScriptRoot/install.ps1" -Installer "$dir/WinClip-Setup.exe" -Expected $Version -UpgradeTo $UpgradeTo
