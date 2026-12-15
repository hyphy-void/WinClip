# Cargo.toml is the single source of the application version.
$manifest = Get-Content -Raw "$PSScriptRoot/rust/Cargo.toml"
if ($manifest -notmatch '(?m)^version = "(\d+\.\d+\.\d+)"\r?$') { throw 'Missing application version' }
$versionText = $Matches[1]
foreach ($part in $versionText.Split('.')) {
    if ($part -cnotmatch '^(0|[1-9][0-9]{0,4})$' -or [int]$part -gt 65535) { throw 'Invalid Windows version' }
}
$versionText
