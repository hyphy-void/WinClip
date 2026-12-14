# Build and verify only. No PnP, boot, signing or trust changes.
param([switch]$Offline)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path "$PSScriptRoot/..").Path
Push-Location $root
function Invoke-NativeTool([string]$tool, [string[]]$arguments) {
    & $tool @arguments
    if ($LASTEXITCODE) { throw "$tool failed ($LASTEXITCODE)" }
}
try {
    $py = "$root/build/venv/Scripts/python.exe"
    if ($Offline) {
        foreach ($required in @($py, 'build/wdk/wdk.zip','build/audio-src/.git')) {
            if (!(Test-Path -LiteralPath $required)) { throw "Not cached: $required" }
        }
    } else {
        if (!(Test-Path $py)) { Invoke-NativeTool python @('-m','venv','build/venv') }
        Invoke-NativeTool $py @('-m','pip','install','-r','player/requirements.txt')
        Invoke-NativeTool $py @('-m','pip','install','-r','native/desktop/requirements.txt')
    }
    Invoke-NativeTool cmake @('-S','.','-B','build/dll','-A','x64','-DBUILD_SHARED_LIBS=ON')
    Invoke-NativeTool cmake @('--build','build/dll','--config','Release','--target','l2hc_native')
    Invoke-NativeTool cmake @('-S','.','-B','build/msvc','-A','x64','-DBUILD_SHARED_LIBS=OFF')
    Invoke-NativeTool cmake @('--build','build/msvc','--config','Release')
    Invoke-NativeTool ctest @('--test-dir','build/msvc','-C','Release','--output-on-failure')
    & "$PSScriptRoot/bth/build.ps1"
    & "$PSScriptRoot/audio/build.ps1"
    & "$PSScriptRoot/install/build.ps1"
    $wdk = "$root/build/wdk/c"
    $ver = "10.0.26100.0"
    Invoke-NativeTool "$wdk/bin/$ver/x64/apivalidator.exe" @(
        '-DriverPackagePath:build/native/bth/package;build/audio/package',
        "-SupportedApiXmlFiles:$wdk/build/$ver/universalDDIs/x64/UniversalDDIs.xml")
    Invoke-NativeTool $py @('-m','unittest','discover','-s','native','-t','.', '-v')
    Invoke-NativeTool $py @('tests/test_player.py')
    Write-Host 'Offline validation complete. Driver packages are unsigned and have not been installed.'
} finally { Pop-Location }
