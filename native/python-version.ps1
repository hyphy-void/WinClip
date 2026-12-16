param(
    [Parameter(Mandatory)][ValidateSet('bridge','WinClip')][string]$Name,
    [Parameter(Mandatory)][string]$Directory
)
$ErrorActionPreference = 'Stop'
$version = & "$PSScriptRoot/version.ps1"
$fields = $version.Replace('.', ',') + ',0'
$description = if ($Name -eq 'bridge') { 'WinClip Bluetooth bridge' } else { 'WinClip desktop' }
New-Item -ItemType Directory -Force -Path $Directory | Out-Null
$path = Join-Path $Directory "$Name.version.txt"
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($fields), prodvers=($fields), fileType=1, OS=0x40004),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('ProductName', 'WinClip'),
      StringStruct('OriginalFilename', '$Name.exe'),
      StringStruct('FileDescription', '$description'),
      StringStruct('ProductVersion', '$version'),
      StringStruct('FileVersion', '$version')
    ])]),
    VarFileInfo([VarStruct('Translation', [0x0409, 1200])])
  ])
"@ | Set-Content -Encoding ascii -LiteralPath $path
$path
