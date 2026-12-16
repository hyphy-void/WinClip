#requires -Version 7.4
param(
    [switch]$Offline, [switch]$PlayerOnly, [switch]$ExperimentalFft,
    [Alias('SharedUsb')][switch]$UserMode, [switch]$LegacyDrivers, [switch]$LegacyMirror,
    [switch]$ForDistribution, [switch]$VerifySources,
    [string]$BluetoothUsbId, [string]$AudioUsbId
)
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$true
if ($ExperimentalFft) { $LegacyDrivers = $true }
if (($LegacyDrivers -and $LegacyMirror) -or ($UserMode -and ($LegacyDrivers -or $LegacyMirror))) {
    throw 'Choose only one build target.'
}
$SharedUsb = !$LegacyDrivers -and !$LegacyMirror
$UserMode = !$LegacyDrivers
if (($VerifySources -or $ForDistribution) -and (!$SharedUsb -or $PlayerOnly)) {
    throw 'Source verification and distribution require the full default user-mode build.'
}
$usbIds = & "$PSScriptRoot/usb-ids.ps1" -SharedUsb:$SharedUsb -ForDistribution:$ForDistribution `
    -BluetoothUsbId $BluetoothUsbId -AudioUsbId $AudioUsbId
$root=(Resolve-Path "$PSScriptRoot/../..").Path
$version = & "$root/native/version.ps1"
$out="$root\build\rust"
$helper="$root\build\native\install\l2hc-install.exe"
$previous=$env:L2HC_RC
$oldPath=$env:Path
$oldPlugins=$env:QT_PLUGIN_PATH
$oldAudioId=$env:WINCLIP_AUDIO_USB_ID
$qt="$root\build\qt\6.10.2\msvc2022_64"
Push-Location $PSScriptRoot
try {
    # option_env! tracks changes for Cargo. Ordinary builds must not inherit
    # a caller's setting from the shell or a previous candidate build.
    $env:WINCLIP_AUDIO_USB_ID=$null
    if ($ForDistribution) {
        $env:WINCLIP_AUDIO_USB_ID=$usbIds.audio
        Write-Host "WinClip user-mode candidate: Bluetooth $($usbIds.bluetooth), audio $($usbIds.audio)"
    } elseif ($SharedUsb) {
        Write-Warning 'Local use only. The two USB test IDs are not unique. Do not redistribute.'
    }
    if (!(Test-Path "$qt\include\QtWidgets")) {
        if ($Offline) {throw 'Qt 6.10.2 missing. Run without -Offline first.'}
        if (!(Get-Command aqt -ErrorAction SilentlyContinue)) {scoop install aqtinstall}
        Push-Location "$root\build"
        try { aqt install-qt windows desktop 6.10.2 win64_msvc2022_64 -O qt --archives qtbase }
        finally {Pop-Location}
    }
    $env:Path="$qt\bin;$oldPath"
    $env:QT_PLUGIN_PATH="$qt\plugins"
    $sdk=(Get-ItemProperty 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows Kits\Installed Roots').KitsRoot10
    $env:L2HC_RC=(Get-Item "$sdk\bin\10.0.26100.0\x64\rc.exe").FullName
    $flags=@('--locked','--release')
    if ($Offline) {$flags+='--offline'}
    if (!$SharedUsb) { $flags+='--no-default-features' }
    if ($UserMode) {
        $feature=if ($SharedUsb) {'shared-usb'} else {'user-mode'}
        if ($LegacyMirror) { $flags+=@('--features',$feature) }
        $out="$root\build\$feature"
        if ($ForDistribution) {
            # Never merge PyInstaller output with an earlier test package.
            $out="$root\build\shared-usb-candidate\$([guid]::NewGuid())"
        }
    }
    if ($ExperimentalFft) {
        $flags+=@('--features','fft-mdct')
        $out=Join-Path $out 'experimental-fft'
        $PlayerOnly=$true
        Write-Warning 'FFT can change encoded bits. Building a separate test player only.'
    }
    cargo test @flags
    cargo build @flags --target-dir "$PSScriptRoot\target"
    if ($LegacyDrivers -and !$PlayerOnly) {
        & "$root\native\install\build.ps1"
    }
    New-Item -ItemType Directory -Force -Path $out | Out-Null
    Copy-Item -LiteralPath "$PSScriptRoot\target\release\l2hc.exe" -Destination "$out\WinClip.exe"
    foreach ($name in 'Core','Gui','Widgets') {
        Copy-Item -LiteralPath "$qt\bin\Qt6$name.dll" -Destination $out
    }
    Copy-Item -LiteralPath "$root\native\desktop\winclip.ico" -Destination $out
    foreach ($plugin in 'platforms\qwindows.dll','imageformats\qico.dll','styles\qmodernwindowsstyle.dll') {
        New-Item -ItemType Directory -Force -Path (Split-Path "$out\$plugin") | Out-Null
        Copy-Item -LiteralPath "$qt\plugins\$plugin" -Destination "$out\$plugin"
    }
    New-Item -ItemType Directory -Force -Path "$out\qt-notices" | Out-Null
    Copy-Item "$PSScriptRoot\qt-notices\*.txt" -Destination "$out\qt-notices"
    Copy-Item "$qt\sbom\qtbase-6.10.2.cdx.json" -Destination "$out\qt-notices"
    if ($UserMode -and !$PlayerOnly) {
        & "$PSScriptRoot/notices.ps1" -Offline:$Offline -OutputDirectory $out
        & "$PSScriptRoot/usb.ps1" -OutputDirectory $out -Offline:$Offline -UsbIds $usbIds `
            -VerifySources:($ForDistribution -or $VerifySources)
        $hciId = if ($SharedUsb) { $usbIds.bluetooth } else { '' }
        cmake -S "$root/native/usb" -B "$root/build/usb-session" -A x64 "-DWINCLIP_HCI_ID=$hciId"
        cmake --build "$root/build/usb-session" --config Release
        ctest --test-dir "$root/build/usb-session" -C Release --output-on-failure
        $defines=@()
        $installer="$root\build\WinClip-Mirror-Setup.exe"
        if ($SharedUsb) {
            if (Get-ChildItem -LiteralPath $out -Recurse -File -Filter 'usbip.exe') {
                throw 'Install usbip-win2 separately. Do not include usbip.exe in the WinClip payload.'
            }
            $defines+='/DSHARED_USB'
            $audit = "$root\build\shared-audit\$(Split-Path -Leaf $out)"
            New-Item -ItemType Directory -Force -Path $audit | Out-Null
            $defines+="/DAUDIT_UNINSTALLER=$audit\Uninstall.exe"
            $installer="$root\build\WinClip-UserMode-Setup.exe"
            if ($ForDistribution) {
                $defines+="/DSHARED_CANDIDATE=$out"
                $installer="$root\build\WinClip-UserMode-Candidate-Setup.exe"
            }
        }
        makensis /V2 "/DVERSION=$version" "/DROOT=$root" "/DOUTFILE=$installer" @defines "$root\native\usb\setup.nsi"
        if ($SharedUsb) {
            & "$root/native/usb/signing-scope.ps1" -Payload $out -Installer $installer -AuditDirectory $audit
        }
        Get-Item $installer | Select-Object FullName,Length
    } elseif (!$PlayerOnly) {
        & "$PSScriptRoot/notices.ps1" -Offline:$Offline
        & $helper check
        Set-Location "$root\native\desktop"
        makensis /V2 "/DVERSION=$version" "/DROOT=$root" "/DOUTFILE=$out\WinClip-Setup.exe" "/DHELPER=$helper" "/DRUST_TRAY=$out\WinClip.exe" setup.nsi
    }
    Get-ChildItem "$out\*.exe" | Select-Object FullName,Length
} finally {
    $env:WINCLIP_AUDIO_USB_ID=$oldAudioId
    $env:L2HC_RC=$previous
    $env:Path=$oldPath
    $env:QT_PLUGIN_PATH=$oldPlugins
    Pop-Location
}
