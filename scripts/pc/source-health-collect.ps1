# Waypoint T-011 source-health collector for Nathan's PC (Windows PowerShell 5.1 or 7).
# Read-only: opens only $env:LOCALAPPDATA\io.addonwell.desktop\changes\<job>.json (never *.brief.json)
# and <ACCOUNT>\<realm>\<Name-Surname>\SavedVariables\Wayscribe.lua. Prints ONE JSON document
# (format waypoint-source-health-pc v1) to stdout and writes nothing. No paths in the output:
# Addonwell job ids, timestamps, addon names and versions, character folder names and Wayscribe
# meta fields only. Addonwell release notes, URLs and *.brief.json are never read into the output.
#
# Set $WowAccount on the PC before running (placeholders here; never commit the real path):
$WowAccount = '<WOW>\_forever_\WTF\Account\<ACCOUNT>'
#
# Back on the box:  python3 -m waypoint.source_health --date <date> --pc-json <saved output> ...
$ErrorActionPreference = 'Stop'
$Refused = @('config.wtf', 'config-cache.wtf', 'auth.json', 'cap_sid', '.sandbox-secrets', '.codex', 'token', 'secret', 'credential')
foreach ($b in $Refused) {
    if ($WowAccount.ToLowerInvariant().Contains($b)) { [Console]::Error.WriteLine('refused: credential/config path'); exit 2 }
}
$MaxBytes = 2MB
$Reparse = [IO.FileAttributes]::ReparsePoint

$aw = [ordered]@{ status = 'missing'; files = @() }
$changesDir = Join-Path $env:LOCALAPPDATA 'io.addonwell.desktop\changes'
if (Test-Path -LiteralPath $changesDir -PathType Container) {
    $aw.status = 'ok'
    $list = @(Get-ChildItem -LiteralPath $changesDir -File -Filter '*.json' |
        Where-Object { $_.Name -notlike '*.brief.json' -and -not ($_.Attributes -band $Reparse) } |
        Sort-Object Name)
    $files = New-Object System.Collections.ArrayList
    foreach ($f in $list) {
        $rec = [ordered]@{ job = $f.BaseName; created = $null; unreadable = $false; entries = @() }
        try {
            if ($f.Length -gt $MaxBytes) { throw 'too large' }
            $raw = [IO.File]::ReadAllText($f.FullName, [Text.Encoding]::UTF8)
            $j = $raw | ConvertFrom-Json
            $c = $j.created
            if ($c -isnot [string]) {  # PowerShell 7 turns ISO strings into DateTime; keep the original text
                $m = [regex]::Match($raw, '"created"\s*:\s*"([^"\\]*)"')
                $c = if ($m.Success) { $m.Groups[1].Value } else { $null }
            }
            if ($null -eq $j.entries -or $j.entries -isnot [array]) { throw 'no entries list' }
            $entries = New-Object System.Collections.ArrayList
            foreach ($e in $j.entries) {
                [void]$entries.Add([ordered]@{ id = $e.id; name = $e.name; from_version = $e.from_version; to_version = $e.to_version })
            }
            $rec.created = $c
            $rec.entries = $entries.ToArray()
        } catch {
            $rec.unreadable = $true
            $rec.created = $null
            $rec.entries = @()
        }
        [void]$files.Add($rec)
    }
    $aw.files = $files.ToArray()
}

$ws = [ordered]@{ status = 'missing'; saves = @() }
if (Test-Path -LiteralPath $WowAccount -PathType Container) {
    $ws.status = 'ok'
    $saves = New-Object System.Collections.ArrayList
    foreach ($realm in @(Get-ChildItem -LiteralPath $WowAccount -Directory | Sort-Object Name)) {
        if ($realm.Name -ieq 'SavedVariables' -or ($realm.Attributes -band $Reparse)) { continue }
        foreach ($char in @(Get-ChildItem -LiteralPath $realm.FullName -Directory | Sort-Object Name)) {
            if ($char.Attributes -band $Reparse) { continue }
            $path = Join-Path $char.FullName 'SavedVariables\Wayscribe.lua'
            if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
            $item = Get-Item -LiteralPath $path
            $rec = [ordered]@{ character = $char.Name; clientBuild = $null; interface = $null; addonVersion = $null; unreadable = $false }
            try {
                if (($item.Attributes -band $Reparse) -or $item.Length -gt 16MB) { throw 'skip' }
                $text = [IO.File]::ReadAllText($path, [Text.Encoding]::UTF8)
                $meta = [regex]::Match($text, '\["meta"\]\s*=\s*\{([^{}]*)\}')
                if (-not $meta.Success) { throw 'no meta' }
                $body = $meta.Groups[1].Value
                $m = [regex]::Match($body, '\["clientBuild"\]\s*=\s*"([^"\\]*)"'); if ($m.Success) { $rec.clientBuild = $m.Groups[1].Value }
                $m = [regex]::Match($body, '\["interface"\]\s*=\s*(\d+)'); if ($m.Success) { $rec.interface = [int]$m.Groups[1].Value }
                $m = [regex]::Match($body, '\["addonVersion"\]\s*=\s*"([^"\\]*)"'); if ($m.Success) { $rec.addonVersion = $m.Groups[1].Value }
            } catch {
                $rec.unreadable = $true
            }
            [void]$saves.Add($rec)
        }
    }
    $ws.saves = $saves.ToArray()
}

[ordered]@{ format = 'waypoint-source-health-pc'; schema_version = 1; addonwell = $aw; wayscribe = $ws } |
    ConvertTo-Json -Depth 6 -Compress
