# Validate before invoking any toolchain. This cannot verify ownership. Only use
# IDs the project has been expressly assigned for these two device functions.
param(
    [switch]$SharedUsb,
    [switch]$ForDistribution,
    [string]$BluetoothUsbId,
    [string]$AudioUsbId
)
$ErrorActionPreference = 'Stop'
if (!$ForDistribution) {
    if ($BluetoothUsbId -or $AudioUsbId) { throw 'USB IDs require -SharedUsb -ForDistribution.' }
    return @{ bluetooth = '1209:0001'; audio = '1209:0002' }
}
if (!$SharedUsb) { throw '-ForDistribution requires -SharedUsb.' }
foreach ($id in $BluetoothUsbId,$AudioUsbId) {
    if ($id -cnotmatch '\A[0-9A-Fa-f]{4}:[0-9A-Fa-f]{4}\z') {
        throw 'Provide both assigned -BluetoothUsbId and -AudioUsbId in VID:PID format (four hex digits each).'
    }
    # pid.codes reserves 0xxx and 1xxx (including all sixteen test PIDs).
    if ($id -match '^(0000:|FFFF:|1209:[01]|0489:E110$)') {
        throw "Reserved, private-test or physical adapter USB identity: $id"
    }
}
if ($BluetoothUsbId -eq $AudioUsbId) { throw 'The virtual devices need distinct IDs.' }
return @{ bluetooth = $BluetoothUsbId.ToUpperInvariant(); audio = $AudioUsbId.ToUpperInvariant() }
