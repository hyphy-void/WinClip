# NSIS calls this on its temporary uninstaller before embedding it.
param([Parameter(Mandatory)][string]$Path, [string]$ExportTo)
$ErrorActionPreference = 'Stop'
$version = & "$PSScriptRoot/../version.ps1"
$info = (Get-Item -LiteralPath $Path).VersionInfo
if ($info.ProductName -cne 'WinClip' -or !$info.FileDescription -or
    $info.ProductVersion -cne $version -or $info.FileVersion -cne $version -or
    $info.ProductVersionRaw.ToString() -cne "$version.0" -or $info.FileVersionRaw.ToString() -cne "$version.0") {
    throw "Expected WinClip $version file and product metadata in $Path"
}
if ($ExportTo) { Copy-Item -LiteralPath $Path -Destination $ExportTo }
