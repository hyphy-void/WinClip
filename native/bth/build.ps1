param([string]$SdkRoot=(Get-ItemProperty 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows Kits\Installed Roots').KitsRoot10)
$ErrorActionPreference='Stop'
$root=(Resolve-Path "$PSScriptRoot/../..").Path
$cache="$root/build/wdk"
$version='10.0.26100.0'
$pkg='microsoft.windows.wdk.x64'
$v='10.0.26100.6584'
$hash='C393D03DFB640B5C92F546B32F6770EF68CD3AAF691956E7D66D8E2C28A1B55E'
$zip="$cache/wdk.zip"
New-Item -Force -ItemType Directory $cache | Out-Null
if (!(Test-Path $zip)) {
    Invoke-WebRequest "https://api.nuget.org/v3-flatcontainer/$pkg/$v/$pkg.$v.nupkg" -OutFile $zip
}
if ((Get-FileHash $zip).Hash -ne $hash) {throw 'Unexpected WDK package hash'}
$wdk="$cache/c"
if (!(Test-Path "$wdk/Include/$version/km/bthddi.h")) {
    tar.exe -xf $zip -C $cache
    if ($LASTEXITCODE) {throw 'WDK extraction failed'}
}
$vs=& "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (!$vs -or !(Test-Path "$SdkRoot/Include/$version/shared/bthdef.h")) {throw 'Install VS x64 C++ tools and Windows SDK 26100'}
$out="$root/build/native/bth"
$package="$out/package"
New-Item -Force -ItemType Directory $package | Out-Null
$inc="$wdk/Include/$version"
$sdk="$SdkRoot/Include/$version"
$flags="/nologo /kernel /c /W4 /WX /GS /O2 /Zp8 /Zl /guard:cf /D_AMD64_ /DAMD64 /D_WIN64 /wd4324 /D_WIN32_WINNT=0x0A00 /DNTDDI_VERSION=0x0A00000C /DKMDF_VERSION_MAJOR=1 /DKMDF_VERSION_MINOR=33"
$includes=@("$inc/km","$inc/shared","$sdk/shared","$sdk/ucrt","$wdk/Include/wdf/kmdf/1.33") | ForEach-Object { '/I"'+$_+'"' }
$libs=@("$wdk/Lib/$version/km/x64","$wdk/Lib/wdf/kmdf/x64/1.33") | ForEach-Object { '/LIBPATH:"'+$_+'"' }
$testFlags=$flags.Replace('/kernel','').Replace('/Zl','').Replace('/c ',' ')
Push-Location $out
try {
    @"
@echo off
call "$vs\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
cl $testFlags $includes /Feprofile-tests.exe "$PSScriptRoot\test_requests.c" || exit /b 1
profile-tests.exe || exit /b 1
echo BRB request tests passed
cl $flags $includes /Z7 /FoL2hcBth.obj "$PSScriptRoot\profile.c" || exit /b 1
link /nologo /WX /driver /subsystem:native,10.00 /machine:x64 /nodefaultlib /entry:FxDriverEntry /guard:cf /dynamicbase /nxcompat /debug:full /pdbaltpath:L2hcBth.pdb /out:package\L2hcBth.sys /pdb:L2hcBth.pdb $libs L2hcBth.obj wdfdriverentry.lib wdfldr.lib ntoskrnl.lib hal.lib bufferoverflowfastfailk.lib wmilib.lib || exit /b 1
"@ | Set-Content compile.cmd -Encoding ascii
    & .\compile.cmd
    if ($LASTEXITCODE) {throw 'Driver build failed'}
    Copy-Item "$PSScriptRoot/L2hcBth.inf" $package -Force
    & "$wdk/tools/$version/x64/infverif.exe" /w "$package/L2hcBth.inf"
    if ($LASTEXITCODE) {throw 'INF validation failed'}
    & "$wdk/bin/$version/x86/Inf2Cat.exe" /driver:$package /os:10_NI_X64,10_GE_X64
    if ($LASTEXITCODE) {throw 'Catalog generation failed'}
} finally {Pop-Location}
