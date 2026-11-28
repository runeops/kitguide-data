# Waypoint T-011 source-health collector for Nathan's PC (Windows PowerShell 5.1 or 7).
# Read-only: opens only $env:LOCALAPPDATA\io.addonwell.desktop\changes\<job>.json (never *.brief.json)
# and <ACCOUNT>\<realm>\<Name-Surname>\SavedVariables\Wayscribe.lua for TRACKED characters only
# (the $Characters list; other character folders are never listed or opened). Prints ONE line of
# ASCII-only JSON (format waypoint-source-health-pc v1) to stdout and writes nothing. No paths in
# the output: Addonwell job ids, timestamps, addon names and versions, tracked character names and
# Wayscribe meta fields only. Release notes, URLs and *.brief.json are never read into the output.
#
# Get this script with $Characters filled from config/tracked_characters.json by running, on the box:
#     python3 -m waypoint.source_health --print-collector
# then set $WowAccount on the PC (placeholders here; never commit the real path):
$WowAccount = '<WOW>\_forever_\WTF\Account\<ACCOUNT>'
$Characters = @('<Name>-<Surname>')
#
# Saving the output: capture stdout as text and save it ON THE BOX as UTF-8, e.g.
#     /workspace/waypoint/cache/pc/source-health-<date>.json
# Never redirect to a file on the PC (no PC writes). The output is pure ASCII (non-ASCII is \uXXXX),
# so any capture encoding round-trips; a Windows PowerShell 5.1 `>` copy is UTF-16 with a BOM, which
# waypoint.source_health also accepts.
Set-StrictMode -Off
$ErrorActionPreference = 'Stop'
function Fail([string]$Message) { [Console]::Error.WriteLine("source-health-collect: $Message"); exit 2 }
function Has($Object, [string]$Key) { ($null -ne $Object) -and (@($Object.PSObject.Properties.Name) -contains $Key) }

$Refused = @('config.wtf', 'config-cache.wtf', 'auth.json', 'cap_sid', '.sandbox-secrets', '.codex', 'token', 'secret', 'credential')
if ($WowAccount.Contains('<') -or @($Characters | Where-Object { $_ -match '[<>]' }).Count -gt 0) { Fail 'set $WowAccount and $Characters first' }
foreach ($b in $Refused) { if ($WowAccount.ToLowerInvariant().Contains($b)) { Fail 'refused: credential/config path' } }
foreach ($c in $Characters) { if ($c -notmatch '^[^\\/.\s-]+-[^\\/.\s-]+$') { Fail 'refused: bad character name' } }
$MaxBytes = 2MB
$Reparse = [IO.FileAttributes]::ReparsePoint
$MetaField = @{ clientBuild = '"(\d{1,9})"'; interface = '(\d{1,6})'; addonVersion = '"([^"\\]{1,40})"' }

try {
    $aw = [ordered]@{ status = 'missing'; files = @() }
    $changesDir = Join-Path $env:LOCALAPPDATA 'io.addonwell.desktop\changes'
    if (Test-Path -LiteralPath $changesDir -PathType Container) {
        if ((Get-Item -LiteralPath $changesDir).Attributes -band $Reparse) { Fail 'refused: changes folder is a junction/symlink' }
        $aw.status = 'ok'
        $list = @(Get-ChildItem -LiteralPath $changesDir -File -Filter '*.json' |
            Where-Object { $_.Name -notlike '*.brief.json' } | Sort-Object Name)
        $files = New-Object System.Collections.ArrayList
        foreach ($f in $list) {
            $rec = [ordered]@{ job = $f.BaseName; created = $null; unreadable = $false; entries = @() }
            try {
                # A symlinked or oversized changes file is reported as unreadable, so the box fails closed.
                if (($f.Attributes -band $Reparse) -or $f.Length -gt $MaxBytes) { throw 'skip' }
                $raw = [IO.File]::ReadAllText($f.FullName, [Text.Encoding]::UTF8)
                $j = $raw | ConvertFrom-Json
                if (-not (Has $j 'created') -or -not (Has $j 'entries')) { throw 'missing key' }
                $c = $j.created
                if ($c -isnot [string]) {  # PowerShell 7 turns ISO strings into DateTime; keep the original text
                    $m = [regex]::Match($raw, '"created"\s*:\s*"([^"\\]*)"')
                    $c = if ($m.Success) { $m.Groups[1].Value } else { $null }
                }
                if ($j.entries -isnot [array]) { throw 'no entries list' }
                $entries = New-Object System.Collections.ArrayList
                foreach ($e in $j.entries) {
                    foreach ($k in @('name', 'from_version', 'to_version')) { if (-not (Has $e $k)) { throw 'missing key' } }
                    $id = if (Has $e 'id') { $e.id } else { $null }
                    [void]$entries.Add([ordered]@{ id = $id; name = $e.name; from_version = $e.from_version; to_version = $e.to_version })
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
        if ((Get-Item -LiteralPath $WowAccount).Attributes -band $Reparse) { Fail 'refused: account folder is a junction/symlink' }
        $ws.status = 'ok'
        $saves = New-Object System.Collections.ArrayList
        foreach ($realm in @(Get-ChildItem -LiteralPath $WowAccount -Directory | Sort-Object Name)) {
            if ($realm.Name -ieq 'SavedVariables' -or ($realm.Attributes -band $Reparse)) { continue }
            foreach ($name in $Characters) {
                $charDir = Join-Path $realm.FullName $name
                $svDir = Join-Path $charDir 'SavedVariables'
                $path = Join-Path $svDir 'Wayscribe.lua'
                if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
                $rec = [ordered]@{ character = $name; clientBuild = $null; interface = $null; addonVersion = $null; unreadable = $false }
                try {
                    foreach ($p in @($charDir, $svDir, $path)) { if ((Get-Item -LiteralPath $p).Attributes -band $Reparse) { throw 'skip' } }
                    if ((Get-Item -LiteralPath $path).Length -gt 16MB) { throw 'skip' }
                    $text = [IO.File]::ReadAllText($path, [Text.Encoding]::UTF8)
                    # Exactly one ["meta"] table, flat (no nested table), each field at most once.
                    if ([regex]::Matches($text, '\["meta"\]\s*=').Count -ne 1) { throw 'meta count' }
                    $meta = [regex]::Match($text, '\["meta"\]\s*=\s*\{([^{}]*)\}')
                    if (-not $meta.Success) { throw 'meta not flat' }
                    $body = $meta.Groups[1].Value
                    foreach ($k in @('clientBuild', 'interface', 'addonVersion')) {
                        $hits = [regex]::Matches($body, '\["' + $k + '"\]\s*=\s*' + $MetaField[$k] + '\s*,')
                        if ($hits.Count -gt 1) { throw 'duplicate field' }
                        if ($hits.Count -eq 1) {
                            $v = $hits[0].Groups[1].Value
                            if ($k -eq 'interface') { $rec[$k] = [int]$v } else { $rec[$k] = $v }
                        }
                    }
                    if ($null -eq $rec.clientBuild -or $null -eq $rec.addonVersion) { throw 'missing field' }
                } catch {
                    $rec.clientBuild = $null; $rec.interface = $null; $rec.addonVersion = $null
                    $rec.unreadable = $true
                }
                [void]$saves.Add($rec)
            }
        }
        $ws.saves = $saves.ToArray()
    }

    $json = [ordered]@{ format = 'waypoint-source-health-pc'; schema_version = 1; addonwell = $aw; wayscribe = $ws } |
        ConvertTo-Json -Depth 6 -Compress
} catch {
    Fail 'read error (details withheld: they can name PC paths)'
}
# ASCII only: escape anything outside 0x00-0x7F as \uXXXX (valid JSON, encoding-proof).
[regex]::Replace($json, '[^\x00-\x7F]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
