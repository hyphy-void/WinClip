$ErrorActionPreference='Stop'
$root=(Resolve-Path "$PSScriptRoot/../..").Path
$out="$root/build/native/install"
$version = & "$root/native/version.ps1"
cmake -S $PSScriptRoot -B "$out/obj" -A x64 "-DWINCLIP_VERSION=$version"
if ($LASTEXITCODE) {throw 'Could not configure setup utility'}
cmake --build "$out/obj" --config Release
if ($LASTEXITCODE) {throw 'Could not build setup utility'}
ctest --test-dir "$out/obj" -C Release --output-on-failure
if ($LASTEXITCODE) {throw 'Setup utility tests failed'}
