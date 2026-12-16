# No packaging. Only exercise the identity validator with synthetic inputs.
$ErrorActionPreference = 'Stop'
$resolve = "$PSScriptRoot/../native/rust/usb-ids.ps1"
$local = & $resolve -SharedUsb
if ($local.audio -cne '1209:0002' -or $local.bluetooth -cne '1209:0001') { throw 'Wrong test IDs' }
$valid = @{ BluetoothUsbId = 'abcd:ef11'; AudioUsbId = 'abcd:EF12' }
$candidate = & $resolve -SharedUsb -ForDistribution @valid
if ($candidate.audio -cne 'ABCD:EF12' -or $candidate.bluetooth -cne 'ABCD:EF11') { throw 'Wrong normalized IDs' }
$reject = @(
    @{ ForDistribution=$true },
    @{ SharedUsb=$true; ForDistribution=$true },
    @{ SharedUsb=$true; BluetoothUsbId='abcd:ef11'; AudioUsbId='abcd:EF12' }
)
foreach ($bad in '1209:0001','1209:0002','1209:0010','1209:1001','0000:ABCD','FFFF:0002','0489:E110','abcd:EF12','abc:0001','xyz0:FFFF',"ab00:abcd`n") {
    $reject += @{ SharedUsb=$true; ForDistribution=$true; BluetoothUsbId=$bad; AudioUsbId='ABCD:EF12' }
    $reject += @{ SharedUsb=$true; ForDistribution=$true; AudioUsbId=$bad; BluetoothUsbId='ABCD:EF12' }
}
foreach ($params in $reject) {
    try { & $resolve @params | Out-Null }
    catch { continue }
    throw "Accepted invalid USB IDs $(ConvertTo-Json $params -Compress)"
}
