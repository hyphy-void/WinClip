param(
    [string]$Wdk = "$PSScriptRoot/../../build/wdk/c",
    [string]$Sdk = (Get-ItemProperty 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows Kits\Installed Roots').KitsRoot10,
    [string]$Version = '10.0.26100.0',
    [string]$VC = ''
)
$ErrorActionPreference='Stop'
$root = (Resolve-Path "$PSScriptRoot/../..").Path
$out = "$root/build/audio"
$package = "$out/package"
$Wdk = (Resolve-Path $Wdk).Path
if (!$VC) {
    $vs = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    $VC = (Get-ChildItem "$vs/VC/Tools/MSVC" -Directory | Sort-Object { [version]$_.Name } -Descending | Select-Object -First 1).FullName
}
$bin = "$VC/bin/Hostx64/x64"
$repo = "$root/build/audio-src"
$src = "$repo/audio/sysvad"
$commit = 'bc620750290b6bd463a8168ade5e54255ab9cac7'
function Invoke-Checked([string]$tool, [string[]]$arguments) {
    & $tool @arguments
    if ($LASTEXITCODE) { throw "$tool exited with $LASTEXITCODE" }
}
if (!(Test-Path "$repo/.git")) {
    Invoke-Checked git @("init","--quiet",$repo)
    Invoke-Checked git @("-C",$repo,"remote","add","origin","https://github.com/microsoft/Windows-driver-samples.git")
    Invoke-Checked git @("-C",$repo,"sparse-checkout","set","audio/sysvad")
    Invoke-Checked git @("-C",$repo,"fetch","--depth","1","--filter=blob:none","origin",$commit)
    Invoke-Checked git @("-C",$repo,"checkout","--detach","FETCH_HEAD")
}
if ((git -C $repo rev-parse HEAD) -ne $commit -or (git -C $repo status --porcelain)) { throw "Expected clean SysVAD checkout at $commit" }
New-Item -ItemType Directory -Force "$out/obj",$package | Out-Null
# Keep the SysVAD checkout pristine. Both topology translation units must
# see the headphone pin category when Windows first builds the endpoint.
$table = Get-Content -Raw "$src/EndpointsCommon/speakertoptable.h"
if ([regex]::Matches($table,'&KSNODETYPE_SPEAKER\b').Count -ne 1) { throw 'Unexpected render pin table' }
$table.Replace('&KSNODETYPE_SPEAKER','&KSNODETYPE_HEADPHONES') | Set-Content -Encoding ascii "$out/speakertoptable.h"
Copy-Item "$src/EndpointsCommon/speakertopo.cpp" "$out/speakertopo.cpp" -Force
$includes = @($PSScriptRoot,$out,$src,"$src/EndpointsCommon","$Wdk/Include/$Version/km","$Wdk/Include/$Version/km/crt","$Wdk/Include/$Version/shared","$Wdk/Include/wdf/kmdf/1.33","$Sdk/Include/$Version/shared","$Sdk/Include/$Version/um","$VC/include")
$cpp = @('adapter','basetopo','common','hw','kshelper','ToneGenerator')
$cpp += @('AudioModuleHelper','MiniportStreamAudioEngineNode','mintopo','minwavert','minwavertstream','NewDelete','speakertopo') | ForEach-Object {"EndpointsCommon/$_"}
# The sample references optional sideband members unconditionally in eight
# volume/mute methods. Build only the software path in our generated copy.
$engine = Get-Content -Raw "$src/EndpointsCommon/MiniportAudioEngineNode.cpp"
$branch = [regex]'(?ms)^    if \(IsSidebandDevice\(\) && .*?^    \}\s*else\s*(?=\{)'
if ($branch.Matches($engine).Count -ne 8) { throw "Unexpected SysVAD sideband implementation" }
$branch.Replace($engine,'    ') | Set-Content -Encoding ascii "$out/MiniportAudioEngineNode.cpp"
$flags = @('/nologo','/kernel','/c','/Z7','/O2','/MP4','/W3','/Zl','/GR-','/GS','/Gy','/guard:cf','/D_WIN64','/D_AMD64_','/DAMD64','/D_WIN32_WINNT=0x0A00','/DNTDDI_VERSION=0x0A00000C','/D_USE_WAVERT_','/D_NEW_DELETE_OPERATORS_','/DKMDF_VERSION_MAJOR=1','/DKMDF_VERSION_MINOR=33','/DWINVER=0x0A00',"/Fo$out/obj/")
$flags += $includes | ForEach-Object {"/I$_"}
$flags += $cpp | ForEach-Object {if ($_ -eq 'EndpointsCommon/speakertopo') {"$out/speakertopo.cpp"} else {"$src/$_.cpp"}}
$flags += "$out/MiniportAudioEngineNode.cpp"
$flags += "$PSScriptRoot/NoRecording.cpp"
Invoke-Checked "$bin/cl.exe" $flags
$flags = @('/nologo','/driver','/kernel','/subsystem:native,10.00','/machine:x64','/nodefaultlib','/incremental:no','/opt:ref','/opt:icf','/dynamicbase','/nxcompat','/guard:cf','/entry:FxDriverEntry','/release','/debug:full',"/pdb:$out/L2hcAudio.pdb",'/pdbaltpath:L2hcAudio.pdb',"/out:$package/L2hcAudio.sys","/libpath:$Wdk/Lib/$Version/km/x64","/libpath:$Wdk/Lib/wdf/kmdf/x64/1.33",'ntoskrnl.lib','hal.lib','portcls.lib','stdunk.lib','libcntpr.lib','ks.lib','bufferoverflowfastfailk.lib','wmilib.lib','wdfdriverentry.lib','wdfldr.lib')
$flags += $cpp | ForEach-Object {"$out/obj/$(Split-Path $_ -Leaf).obj"}
$flags += "$out/obj/MiniportAudioEngineNode.obj"
$flags += "$out/obj/NoRecording.obj"
Invoke-Checked "$bin/link.exe" $flags
Copy-Item "$PSScriptRoot/L2hcAudio.inf" "$package/L2hcAudio.inf" -Force
Copy-Item "$repo/LICENSE" "$out/SysVAD-LICENSE.txt" -Force
Invoke-Checked "$Wdk/tools/$Version/x64/infverif.exe" @('/w',"$package/L2hcAudio.inf")
Invoke-Checked "$Wdk/bin/$Version/x86/Inf2Cat.exe" @("/driver:$package",'/os:10_NI_X64,10_GE_X64')
Write-Host "Unsigned audio driver package: $package"
